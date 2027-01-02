"""
Plugin GitHub : l'IA travaille sur les dépôts de la personne connectée, avec la clé qu'elle a donnée.

Sécurité : l'IA n'écrit jamais sur la branche principale. Elle travaille sur la branche « kevin-agent »
et ouvre une proposition. gh_publier l'applique, après l'autorisation de la personne.
Les programmes sont lancés dans GitHub Actions, jamais sur ce serveur (qui contient les clés).
"""

import asyncio
import base64
import hashlib
import json
import re
import time
from urllib.parse import quote

import httpx

API = "https://api.github.com"
BRANCHE = "kevin-agent"
WORKFLOW = ".github/workflows/kevin-agent.yml"
MAX_LECTURE = 40_000
ATTENTE_TEST = 240  # secondes

SECRET = re.compile(r"gh[pousr]_\w{30,}|github_pat_\w{30,}|gsk_\w{30,}|sk-or-v1-\w{30,}|\b\d{8,10}:AA[\w-]{30,}|AIza[\w-]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY")


IGNORES = re.compile(r"(^|/)(node_modules|\.git|dist|build|__pycache__)/|\.(png|jpe?g|gif|webp|ico|pdf|zip|apk|mp[34]|ogg|woff2?|ttf|lock)$", re.I)
CHEMIN_OK = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,99}")  # nom de variable d'environnement


class Refus(Exception):
    """Erreur claire, montrée à l'IA et à l'utilisateur."""


def _outil(nom: str, description: str, /, **proprietes: str) -> dict:
    return {"type": "function", "function": {"name": nom, "description": description, "parameters": {
        "type": "object", "properties": {k: {"type": "string", "description": v} for k, v in proprietes.items()},
        "required": list(proprietes)}}}


DEPOT = "Nom du dépôt, ex. mon-bot"
CHEMIN = "Chemin du fichier, ex. src/main.py"
OUTILS = [
    _outil("gh_depots", "Liste les dépôts GitHub de l'utilisateur."),
    _outil("gh_fichiers", "Liste les fichiers d'un dépôt.", depot=DEPOT),
    _outil("gh_lire", "Lit un fichier d'un dépôt. Un long fichier est coupé : relis-le à partir de la ligne indiquée.", depot=DEPOT, chemin=CHEMIN,
           ligne="Première ligne à lire : 1 pour le début"),
    _outil("gh_chercher", "Trouve un mot, une erreur ou un nom de fonction, avec les numéros de ligne, dans un fichier ou dans tout le dépôt.",
           depot=DEPOT, chemin="Chemin du fichier, ou * pour chercher dans tout le dépôt", mot="Texte exact à trouver"),
    _outil("gh_ecrire", "Crée un fichier, ou le remplace en entier.", depot=DEPOT, chemin=CHEMIN,
           contenu="Contenu complet du fichier"),
    _outil("gh_modifier", "Remplace un passage exact et unique dans un fichier. À préférer pour une petite correction.",
           depot=DEPOT, chemin=CHEMIN, ancien="Texte exact à remplacer, présent une seule fois", nouveau="Nouveau texte"),
    _outil("gh_supprimer", "Supprime un fichier.", depot=DEPOT, chemin=CHEMIN),
    _outil("gh_creer_depot", "Crée un nouveau dépôt privé.", nom="Nom du dépôt", description="Une phrase"),
    _outil("gh_publier", "Applique les changements préparés à la branche principale. Render redéploie souvent tout seul ensuite.", depot=DEPOT),
    _outil("gh_tester", "Exécute vraiment des commandes Linux sur les fichiers du dépôt, dans une machine jetable de GitHub "
           "(Python et Node installés), et renvoie le résultat. Aucune clé n'y est disponible.",
           depot=DEPOT, commandes="Commandes bash, ex. pip install -r requirements.txt && python -m pytest"),
]
NOMS = {o["function"]["name"] for o in OUTILS}


def titre(nom: str, a: dict) -> tuple[str, str, str]:
    ou = str(a.get("chemin") or a.get("depot") or a.get("nom") or "")[:70]
    pendant, fini = {
        "gh_depots": ("Lecture de tes dépôts GitHub", "Dépôts GitHub lus"),
        "gh_fichiers": (f"Liste des fichiers : {ou}", f"Fichiers listés : {ou}"),
        "gh_lire": (f"Lecture de {ou}", f"Fichier lu : {ou}"),
        "gh_chercher": (f"Recherche dans {ou}", f"Recherche faite : {ou}"),
        "gh_ecrire": (f"Écriture de {ou}", f"Fichier écrit : {ou}"),
        "gh_modifier": (f"Modification de {ou}", f"Fichier modifié : {ou}"),
        "gh_supprimer": (f"Suppression de {ou}", f"Fichier supprimé : {ou}"),
        "gh_creer_depot": (f"Création du dépôt {ou}", f"Dépôt créé : {ou}"),
        "gh_publier": (f"Publication des changements de {ou}", f"Changements publiés : {ou}"),
        "gh_tester": (f"Test réel de {ou} sur GitHub (1 à 4 minutes)", f"Test terminé : {ou}"),
    }[nom]
    return ("page" if nom in ("gh_depots", "gh_fichiers", "gh_lire", "gh_chercher") else "commande"), pendant, fini


class Agent:
    """Une demande de la personne connectée. Retient les dépôts modifiés pour proposer les changements à la fin."""

    def __init__(self, jeton: str) -> None:
        self.http = httpx.AsyncClient(base_url=API, timeout=25, follow_redirects=True, headers={
            "Authorization": f"Bearer {jeton}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
        self.moi = ""
        self.principales: dict[str, str] = {}  # dépôt -> branche principale
        self.modifies: set[str] = set()

    async def fermer(self) -> None:
        await self.http.aclose()

    async def api(self, methode: str, chemin: str, ok: tuple = (), **corps):
        res = await self.http.request(methode, chemin, json=corps or None)
        if res.is_success or res.status_code in ok:
            return res
        try:
            detail = res.json().get("message", "")
        except ValueError:
            detail = ""
        raise Refus({401: "GitHub refuse la clé : elle est fausse, expirée ou supprimée. Reconnecte GitHub dans Plugins",
                     403: "la clé GitHub n'a pas ce droit",
                     404: "introuvable, ou la clé n'a pas accès à ce dépôt",
                     }.get(res.status_code, f"GitHub a répondu {res.status_code}") + (f" ({detail[:150]})" if detail else ""))

    async def base(self, depot: str) -> str:
        """Adresse du dépôt. Seuls les dépôts de l'utilisateur sont acceptés."""
        if not self.moi:
            self.moi = (await self.api("GET", "/user")).json()["login"]
        proprio, _, nom = str(depot).strip().rpartition("/")
        if (proprio and proprio.lower() != self.moi.lower()) or not re.fullmatch(r"[\w.-]{1,100}", nom) or set(nom) == {"."}:
            raise Refus("ce dépôt n'est pas à toi, ou son nom est incorrect")
        chemin = f"/repos/{self.moi}/{nom}"
        if chemin not in self.principales:
            self.principales[chemin] = (await self.api("GET", chemin)).json()["default_branch"]
        return chemin

    @staticmethod
    def chemin(c: str) -> str:
        c = str(c).strip().lstrip("/")
        if not c or any(p in ("", ".", "..", ".git") for p in c.split("/")):
            raise Refus("chemin de fichier incorrect")
        return quote(c)

    async def branche(self, r: str, creer: bool) -> str:
        """Branche où lire ou écrire : celle de l'agent si elle contient un travail en cours."""
        principale = self.principales[r]
        ref = await self.api("GET", f"{r}/git/ref/heads/{BRANCHE}", ok=(404,))
        if ref.status_code == 404:
            if not creer:
                return principale
            tete = (await self.api("GET", f"{r}/git/ref/heads/{quote(principale)}")).json()["object"]["sha"]
            await self.api("POST", f"{r}/git/refs", ref=f"refs/heads/{BRANCHE}", sha=tete)
            return BRANCHE
        if r in self.modifies:
            return BRANCHE
        sha = ref.json()["object"]["sha"]
        avance = (await self.api("GET", f"{r}/compare/{quote(principale)}...{BRANCHE}")).json()["ahead_by"]
        if avance:  # déjà accepté sous une autre forme (« squash ») : ce travail est terminé lui aussi
            vieux = (await self.api("GET", f"{r}/pulls?state=closed&per_page=1&head={self.moi}:{BRANCHE}")).json()
            avance = not (vieux and vieux[0].get("merged_at") and vieux[0]["head"]["sha"] == sha)
        if avance:
            return BRANCHE
        if creer:
            tete = (await self.api("GET", f"{r}/git/ref/heads/{quote(principale)}")).json()["object"]["sha"]
            await self.api("PATCH", f"{r}/git/refs/heads/{BRANCHE}", sha=tete, force=True)
            return BRANCHE
        return principale

    async def contenu(self, r: str, chemin: str, branche: str) -> tuple[str, str] | None:
        """(texte, sha) ou None si le fichier n'existe pas."""
        res = await self.api("GET", f"{r}/contents/{chemin}?ref={quote(branche)}", ok=(404,))
        if res.status_code == 404:
            return None
        d = res.json()
        if not isinstance(d, dict) or d.get("type") != "file":
            raise Refus("ce n'est pas un fichier")
        if d.get("encoding") != "base64":
            raise Refus("fichier trop gros")
        try:
            return base64.b64decode(d["content"]).decode("utf-8"), d["sha"]
        except UnicodeDecodeError:
            raise Refus("ce fichier n'est pas du texte (image ou programme)")

    async def poser(self, r: str, chemin: str, texte: str, sha: str | None, message: str) -> str:
        if SECRET.search(texte):
            raise Refus("ce fichier contient une clé ou un token : mets-le dans une variable d'environnement")
        corps = {"message": message, "branch": BRANCHE, "content": base64.b64encode(texte.encode()).decode()}
        if sha:
            corps["sha"] = sha
        res = (await self.api("PUT", f"{r}/contents/{chemin}", **corps)).json()
        if chemin != WORKFLOW:
            self.modifies.add(r)
        return res["commit"]["sha"]

    async def identite(self) -> str:
        return (await self.api("GET", "/user")).json()["login"]

    # ---------- outils ----------
    async def executer(self, nom: str, a: dict) -> tuple[str, str]:
        """Renvoie (texte pour l'IA, court détail affiché)."""
        if nom == "gh_depots":
            d = (await self.api("GET", "/user/repos?affiliation=owner&sort=pushed&per_page=50")).json()
            return "\n".join(f"- {x['name']} ({'privé' if x['private'] else 'public'}) {x.get('description') or ''}" for x in d) or "Aucun dépôt.", f"{len(d)} dépôts"
        if nom == "gh_creer_depot":
            nouveau = str(a.get("nom", "")).strip()
            if not re.fullmatch(r"[\w.-]{1,100}", nouveau):
                raise Refus("nom de dépôt incorrect")
            d = (await self.api("POST", "/user/repos", name=nouveau, description=str(a.get("description", ""))[:200],
                                private=True, auto_init=True)).json()
            return f"Dépôt privé créé : {d['html_url']}", "Privé"

        r = await self.base(a.get("depot", ""))
        if nom == "gh_fichiers":
            b = await self.branche(r, False)
            d = (await self.api("GET", f"{r}/git/trees/{quote(b)}?recursive=1")).json()
            f = [f"{x['path']} ({x.get('size', 0)} octets)" for x in d["tree"] if x["type"] == "blob"]
            return "\n".join(f[:400]) or "Dépôt vide.", f"{len(f)} fichiers"
        if nom == "gh_publier":
            pr = await self.preparer(r)
            await self.api("PUT", f"{r}/pulls/{pr['number']}/merge", merge_method="squash")
            self.modifies.discard(r)
            return "Changements appliqués à la branche principale.", ""
        if nom == "gh_tester":
            return await self.tester(r, str(a.get("commandes", "")))

        if nom == "gh_chercher" and str(a.get("chemin", "")).strip() in ("", "*"):
            return await self.chercher_partout(r, str(a.get("mot", "")).strip())
        c = self.chemin(a.get("chemin", ""))
        if nom == "gh_lire":
            trouve = await self.contenu(r, c, await self.branche(r, False))
            if not trouve:
                raise Refus("ce fichier n'existe pas")
            texte = SECRET.sub("[clé cachée]", trouve[0])  # une clé oubliée dans un fichier ne part pas vers l'IA
            lignes = texte.splitlines(keepends=True)
            try:
                debut = min(max(int(a.get("ligne") or 1), 1), max(len(lignes), 1))
            except (TypeError, ValueError):
                debut = 1
            morceau, n = "", debut - 1
            while n < len(lignes) and (not morceau or len(morceau) + len(lignes[n]) <= MAX_LECTURE):
                morceau, n = morceau + lignes[n][:MAX_LECTURE], n + 1
            if n < len(lignes):
                morceau += f"\n[… coupé. Lignes {debut} à {n} sur {len(lignes)}. Suite : gh_lire avec ligne={n + 1}]"
            return morceau, f"Lignes {debut} à {n} sur {len(lignes)}"
        if nom == "gh_chercher":
            trouve, mot = await self.contenu(r, c, await self.branche(r, False)), str(a.get("mot", "")).strip()
            if not trouve or not mot:
                raise Refus("ce fichier n'existe pas" if not trouve else "aucun mot à chercher")
            lignes = [f"{i} : {x.strip()[:220]}" for i, x in enumerate(SECRET.sub("[clé cachée]", trouve[0]).splitlines(), 1) if mot.lower() in x.lower()]
            return "\n".join(lignes[:60]) or "Aucun résultat.", f"{len(lignes)} résultats"

        if c.startswith(".github/workflows/"):
            raise Refus("les fichiers de .github/workflows sont protégés")
        b = await self.branche(r, True)
        trouve = await self.contenu(r, c, b)
        if nom == "gh_ecrire":
            texte = str(a.get("contenu", ""))
            await self.poser(r, c, texte, trouve and trouve[1], f"{'Modifie' if trouve else 'Ajoute'} {a['chemin']}"[:100])
            return "Fichier enregistré.", f"{len(texte.splitlines())} lignes"
        if not trouve:
            raise Refus("ce fichier n'existe pas")
        if nom == "gh_modifier":
            ancien, n = str(a.get("ancien", "")), 0
            if ancien:
                n = trouve[0].count(ancien)
            if n != 1:
                raise Refus(f"le passage à remplacer est présent {n} fois : relis le fichier et donne un passage exact et unique")
            await self.poser(r, c, trouve[0].replace(ancien, str(a.get("nouveau", ""))), trouve[1], f"Modifie {a['chemin']}"[:100])
            return "Fichier modifié.", ""
        await self.api("DELETE", f"{r}/contents/{c}", message=f"Supprime {a['chemin']}"[:100], branch=BRANCHE, sha=trouve[1])
        self.modifies.add(r)
        return "Fichier supprimé.", ""

    async def chercher_partout(self, r: str, mot: str) -> tuple[str, str]:
        if not mot:
            raise Refus("aucun mot à chercher")
        b, file = await self.branche(r, False), asyncio.Semaphore(5)
        tout = [x for x in (await self.api("GET", f"{r}/git/trees/{quote(b)}?recursive=1")).json()["tree"] if x["type"] == "blob"]
        lisibles = [x["path"] for x in tout if x.get("size", 0) < 400_000 and not IGNORES.search(x["path"])]

        async def lire(chemin: str) -> list[str]:
            async with file:
                try:
                    trouve = await self.contenu(r, quote(chemin), b)
                except Refus:  # image ou programme
                    return []
            lignes = SECRET.sub("[clé cachée]", trouve[0]).splitlines() if trouve else []
            return [f"{chemin}:{i} : {x.strip()[:200]}" for i, x in enumerate(lignes, 1) if mot.lower() in x.lower()]
        trouves = [x for liste in await asyncio.gather(*(lire(c) for c in lisibles[:60])) for x in liste]
        fin = f"\n[{len(lisibles) - 60} fichiers non lus : précise le chemin]" if len(lisibles) > 60 else ""
        return ("\n".join(trouves[:80]) or "Aucun résultat.") + fin, f"{len(trouves)} résultats"

    # ---------- fichiers envoyés par la personne, sans passer par l'IA ----------
    async def depots(self) -> list[dict]:
        d = (await self.api("GET", "/user/repos?affiliation=owner&sort=pushed&per_page=100")).json()
        return [{"nom": x["name"], "prive": bool(x["private"])} for x in d if not x.get("archived")]

    async def arbre(self, depot: str) -> list[dict]:
        """Les fichiers de la branche principale. Liste vide pour un dépôt neuf."""
        r = await self.base(depot)
        res = await self.api("GET", f"{r}/git/trees/{quote(self.principales[r], safe='')}?recursive=1", ok=(404, 409))
        return [{"chemin": x["path"], "taille": x.get("size", 0), "mode": x["mode"], "sha": x["sha"]} for x in res.json().get("tree", []) if x["type"] == "blob"] if res.is_success else []

    async def televerser(self, depot: str, fichiers: list[tuple[str, bytes]]) -> dict:
        """Met les fichiers tels quels sur la branche principale, en un seul envoi : tout passe, ou rien ne change."""
        r = await self.base(depot)
        principale, empreintes = quote(self.principales[r]), {}
        for chemin, contenu in fichiers:
            self.chemin(chemin)
            if SECRET.search(contenu.decode("utf-8", "ignore")):
                raise Refus(f"« {chemin} » contient une clé ou un token : mets-le dans une variable d'environnement de Render, pas dans GitHub")
            empreintes[chemin] = hashlib.sha1(b"blob %d\0" % len(contenu) + contenu).hexdigest()  # le même calcul que GitHub
        tete = await self.api("GET", f"{r}/git/ref/heads/{principale}", ok=(404, 409))
        if not tete.is_success:  # dépôt neuf et vide : il lui faut un premier fichier
            await self.api("PUT", f"{r}/contents/README.md", message="Premier fichier", content=base64.b64encode(f"# {r.rsplit('/', 1)[1]}\n".encode()).decode())
            tete = await self.api("GET", f"{r}/git/ref/heads/{principale}")
        parent = tete.json()["object"]["sha"]
        arbre = (await self.api("GET", f"{r}/git/commits/{parent}")).json()["tree"]["sha"]
        anciens = {x["chemin"]: x for x in await self.arbre(depot)}
        changes = [(c, t) for c, t in fichiers if anciens.get(c, {}).get("sha") != empreintes[c]]
        page = f"https://github.com{r.removeprefix('/repos')}"
        if not changes:
            return {"identique": True, "changes": 0, "lien": page}
        feuilles, direct = [], len(changes) > 30  # beaucoup de fichiers : les textes partent ensemble, sinon GitHub ralentit l'envoi
        for chemin, contenu in changes:
            feuille = {"path": chemin, "mode": anciens.get(chemin, {}).get("mode", "100644"), "type": "blob"}
            try:
                texte = contenu.decode("utf-8") if direct and b"\0" not in contenu else None
            except UnicodeDecodeError:
                texte = None
            if texte is None:
                feuille["sha"] = (await self.api("POST", f"{r}/git/blobs", content=base64.b64encode(contenu).decode(), encoding="base64")).json()["sha"]
            else:
                feuille["content"] = texte
            feuilles.append(feuille)
        nouveau = (await self.api("POST", f"{r}/git/trees", base_tree=arbre, tree=feuilles)).json()["sha"]
        # Avant de toucher à la branche, on relit ce que GitHub a reçu
        recus = {x["path"]: x["sha"] for x in (await self.api("GET", f"{r}/git/trees/{nouveau}?recursive=1")).json()["tree"]}
        if abimes := [c for c, _ in changes if recus.get(c) != empreintes[c]]:
            raise Refus(f"« {abimes[0]} » est mal arrivé chez GitHub. Rien n'a changé dans ton dépôt, réessaie")
        commit = (await self.api("POST", f"{r}/git/commits", message=f"Téléverse {len(changes)} fichier{'s' if len(changes) > 1 else ''} depuis le site",
                                 tree=nouveau, parents=[parent])).json()
        await self.api("PATCH", f"{r}/git/refs/heads/{principale}", sha=commit["sha"], force=False)
        return {"identique": False, "changes": len(changes), "lien": f"{page}/commit/{commit['sha']}"}

    async def tester(self, r: str, commandes: str) -> tuple[str, str]:
        if not commandes.strip():
            raise Refus("aucune commande")
        # Le JSON est du YAML valable ; « ${{ » serait interprété par GitHub
        etapes = [{"uses": "actions/checkout@v4", "with": {"persist-credentials": False}},
                  {"uses": "actions/setup-python@v5", "with": {"python-version": "3.12"}},
                  {"name": "Test", "shell": "bash", "run": commandes.replace("${{", "$ {{")}]
        fichier = json.dumps({"name": "Test Dark Kevin", "on": {"push": {"branches": [BRANCHE], "paths": [WORKFLOW]}},
                              "permissions": {"contents": "read"},
                              "jobs": {"test": {"runs-on": "ubuntu-latest", "timeout-minutes": 5, "steps": etapes}}},
                             indent=1, ensure_ascii=False)
        fichier = f"# Essai {time.time_ns()}\n" + fichier
        b = await self.branche(r, True)
        trouve = await self.contenu(r, WORKFLOW, b)
        commit = await self.poser(r, WORKFLOW, fichier, trouve and trouve[1], "Lance un test")
        limite, lance = time.monotonic() + ATTENTE_TEST, None
        while time.monotonic() < limite:
            await asyncio.sleep(6)
            d = (await self.api("GET", f"{r}/actions/runs?head_sha={commit}&per_page=1")).json()["workflow_runs"]
            lance = d[0] if d else None
            if lance and lance["status"] == "completed":
                break
        if not lance:
            raise Refus("GitHub n'a pas lancé le test : vérifie que les Actions sont activées dans ce dépôt")
        if lance["status"] != "completed":
            raise Refus(f"test trop long, pas encore fini : {lance['html_url']}")
        travail = (await self.api("GET", f"{r}/actions/runs/{lance['id']}/jobs")).json()["jobs"][0]
        reussi = lance["conclusion"] == "success"
        # Le journal est sur un autre domaine : httpx retire tout seul le jeton en changeant d'adresse
        journal = (await self.api("GET", f"{r}/actions/jobs/{travail['id']}/logs")).text
        journal = re.sub(r"^\ufeff?\d{4}-\S+Z ", "", journal, flags=re.M)
        journal = SECRET.sub("[clé cachée]", journal[-7000:])
        return f"{'RÉUSSI' if reussi else 'ÉCHEC'}\nFin du journal :\n{journal}", "Réussi" if reussi else "Le programme a échoué"

    async def preparer(self, r: str) -> dict:
        """Ouvre ou retrouve la proposition d'un dépôt."""
        essai = await self.contenu(r, WORKFLOW, BRANCHE)
        if essai:  # le fichier de test n'a rien à faire dans le projet
            await self.api("DELETE", f"{r}/contents/{WORKFLOW}", message="Retire le test", branch=BRANCHE, sha=essai[1])
        ouvertes = (await self.api("GET", f"{r}/pulls?state=open&head={self.moi}:{BRANCHE}")).json()
        return ouvertes[0] if ouvertes else (await self.api(
            "POST", f"{r}/pulls", title="Changements de Dark Kevin", head=BRANCHE, base=self.principales[r],
            body="Changements préparés par Dark Kevin. Relis-les avant d'accepter.")).json()

    async def proposer(self) -> str:
        """Ouvre (ou retrouve) la proposition de chaque dépôt modifié et renvoie le texte à montrer."""
        lignes = []
        for r in sorted(self.modifies):
            nom, principale = r.rsplit("/", 1)[1], self.principales[r]
            lien = f"https://github.com/{self.moi}/{nom}/compare/{quote(principale)}...{BRANCHE}?expand=1"
            try:
                lien = (await self.preparer(r))["html_url"]
            except (Refus, httpx.HTTPError):
                pass  # le lien de comparaison permet de faire la même chose à la main
            lignes.append(f"- [{nom}]({lien})")
        if not lignes:
            return ""
        return ("\n\n**Rien n'est encore appliqué.** Écris « publie » pour appliquer, ou relis d'abord ici :\n" + "\n".join(lignes))
