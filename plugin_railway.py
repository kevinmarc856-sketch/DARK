"""
Plugin Railway : projets, déploiements, logs et variables de la personne connectée.

Il n'y a pas de suppression. Les valeurs des variables sont tapées dans une fenêtre du site et ne passent jamais par l'IA.
"""

import re

import httpx

from plugin_github import CHEMIN_OK, SECRET, Refus, _outil

API = "https://backboard.railway.com/graphql/v2"
PROJET, SERVICE = "Nom exact du projet Railway", "Nom exact du service dans ce projet"
OUTILS = [
    _outil("rw_projets", "Liste les projets Railway, avec leurs services et leurs environnements."),
    _outil("rw_deploiements", "Montre les derniers déploiements d'un service Railway.", projet=PROJET, service=SERVICE),
    _outil("rw_logs", "Lit les logs du dernier déploiement d'un service Railway, pour trouver une erreur.", projet=PROJET, service=SERVICE),
    _outil("rw_variables", "Liste les noms des variables d'un service Railway, sans leurs valeurs.", projet=PROJET, service=SERVICE),
    _outil("rw_variable", "Ajoute ou remplace une variable. L'utilisateur tape lui-même la valeur : ne la demande jamais dans la discussion. "
           "Railway redéploie ensuite.", projet=PROJET, service=SERVICE, nom="Nom de la variable, ex. BOT_TOKEN"),
    _outil("rw_deployer", "Déploie un service Railway avec le dernier code.", projet=PROJET, service=SERVICE),
    _outil("rw_creer", "Crée un service dans un projet Railway à partir d'un dépôt GitHub.", projet=PROJET, nom="Nom du service",
           depot="Dépôt GitHub, ex. moi/mon-bot"),
]
NOMS = {o["function"]["name"] for o in OUTILS}


def titre(nom: str, a: dict) -> tuple[str, str, str]:
    ou = str(a.get("service") or a.get("nom") or "")[:60]
    variable = str(a.get("nom", ""))[:60]
    pendant, fini = {
        "rw_projets": ("Lecture de tes projets Railway", "Projets Railway lus"),
        "rw_deploiements": (f"Déploiements de {ou}", f"Déploiements lus : {ou}"),
        "rw_logs": (f"Lecture des logs de {ou}", f"Logs lus : {ou}"),
        "rw_variables": (f"Variables de {ou}", f"Variables listées : {ou}"),
        "rw_variable": (f"Variable {variable} dans {ou}", f"Variable enregistrée : {variable}"),
        "rw_deployer": (f"Déploiement de {ou} sur Railway", f"Déploiement lancé : {ou}"),
        "rw_creer": (f"Création du service {ou} sur Railway", f"Service créé : {ou}"),
    }[nom]
    return ("page" if nom in ("rw_projets", "rw_deploiements", "rw_logs", "rw_variables") else "commande"), pendant, fini


class Railway:
    def __init__(self, jeton: str) -> None:
        self.http = httpx.AsyncClient(timeout=25, headers={"Authorization": f"Bearer {jeton}"})

    async def fermer(self) -> None:
        await self.http.aclose()

    async def api(self, requete: str, **variables) -> dict:
        res = await self.http.post(API, json={"query": requete, "variables": variables})
        try:
            d = res.json()
        except ValueError:
            d = {}
        erreurs = d.get("errors") or []
        if res.status_code in (401, 403) or any("not authorized" in str(e.get("message", "")).lower() for e in erreurs):
            raise Refus("Railway refuse la clé ou cette action. Reconnecte Railway dans Plugins si la clé est ancienne")
        if erreurs or not res.is_success:
            raise Refus(f"Railway a répondu {res.status_code}" + (f" ({str(erreurs[0].get('message', ''))[:150]})" if erreurs else ""))
        return d["data"]

    async def identite(self) -> str:
        """Une clé d'espace de travail ne peut pas lire le nom du compte : on vérifie avec la liste des projets."""
        n = len((await self.api("query { projects { edges { node { id name } } } }"))["projects"]["edges"])
        return f"{n} projet{'s' if n > 1 else ''}"

    async def projets(self) -> list[dict]:
        d = await self.api("query { projects { edges { node { id name services { edges { node { id name } } } environments { edges { node { id name } } } } } } }")
        noeuds = lambda x: [e["node"] for e in x["edges"]]
        return [{**p, "services": noeuds(p["services"]), "environments": noeuds(p["environments"])} for p in noeuds(d["projects"])]

    @staticmethod
    def choisir(liste: list[dict], nom: str, quoi: str) -> dict:
        trouves = [x for x in liste if str(nom).strip().lower() in (x["name"].lower(), x["id"])]
        if len(trouves) != 1:
            raise Refus(f"{quoi} introuvable : utilise rw_projets pour avoir le nom exact")
        return trouves[0]

    async def executer(self, nom: str, a: dict, valeur: str = "") -> tuple[str, str]:
        projets = await self.projets()
        if nom == "rw_projets":
            return "\n".join(f"- {p['name']} : services {', '.join(s['name'] for s in p['services']) or 'aucun'} ; environnements {', '.join(e['name'] for e in p['environments'])}"
                             for p in projets) or "Aucun projet.", f"{len(projets)} projets"
        p = self.choisir(projets, a.get("projet", ""), "projet")
        if nom == "rw_creer":
            depot = re.sub(r"^https://github\.com/", "", str(a.get("depot", "")).strip()).removesuffix(".git")
            if not re.fullmatch(r"[\w.-]+/[\w.-]+", depot):
                raise Refus("dépôt incorrect. Exemple : moi/mon-bot")
            await self.api("mutation serviceCreate($input: ServiceCreateInput!) { serviceCreate(input: $input) { id } }",
                           input={"projectId": p["id"], "name": str(a.get("nom", ""))[:60], "source": {"repo": depot}})
            return "Service créé. Railway le construit : vérifie ensuite avec rw_deploiements et rw_logs.", ""
        s = self.choisir(p["services"], a.get("service", ""), "service")
        # un seul environnement à la fois : « production », sinon le premier
        env = next((e for e in p["environments"] if e["name"].lower() == "production"), p["environments"][0] if p["environments"] else None)
        if not env:
            raise Refus("ce projet n'a pas d'environnement")
        cible = {"projectId": p["id"], "serviceId": s["id"], "environmentId": env["id"]}
        if nom in ("rw_deploiements", "rw_logs"):
            d = await self.api("query deployments($input: DeploymentListInput!) { deployments(input: $input, first: 5) { edges { node { id status createdAt } } } }", input=cible)
            d = [e["node"] for e in d["deployments"]["edges"]]
            if nom == "rw_deploiements":
                return "\n".join(f"- {x['createdAt']} {x['status']}" for x in d) or "Aucun.", d[0]["status"] if d else ""
            if not d:
                return "Aucun déploiement.", "0 ligne"
            l = (await self.api("query deploymentLogs($deploymentId: String!, $limit: Int) { deploymentLogs(deploymentId: $deploymentId, limit: $limit) { timestamp message severity } }",
                                deploymentId=d[0]["id"], limit=100))["deploymentLogs"]
            return SECRET.sub("[clé cachée]", "\n".join(str(x["message"])[:400] for x in l))[-9000:] or "Aucun log.", f"{len(l)} lignes"
        if nom == "rw_variables":
            d = (await self.api("query variables($projectId: String!, $environmentId: String!, $serviceId: String) { variables(projectId: $projectId, environmentId: $environmentId, serviceId: $serviceId) }", **cible))["variables"]
            return ", ".join(d) or "Aucune variable.", f"{len(d)} variables"  # les noms seulement
        if nom == "rw_variable":
            cle = str(a.get("nom", "")).strip()
            if not CHEMIN_OK.fullmatch(cle) or not valeur:
                raise Refus("nom de variable incorrect, ou valeur vide")
            await self.api("mutation variableCollectionUpsert($input: VariableCollectionUpsertInput!) { variableCollectionUpsert(input: $input) }",
                           input={**cible, "variables": {cle: valeur}})
            return "Variable enregistrée. Railway redéploie le service.", ""
        await self.api("mutation serviceInstanceDeploy($serviceId: String!, $environmentId: String!) { serviceInstanceDeploy(serviceId: $serviceId, environmentId: $environmentId) }",
                       serviceId=s["id"], environmentId=env["id"])
        return "Déploiement lancé. Vérifie ensuite avec rw_deploiements et rw_logs.", ""
