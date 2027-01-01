"""
Plugins GitHub, Render et Railway, pour les forfaits payants (Dark Pro, Dark Premium, Kevin 6.0) et l'administrateur.

- Chaque personne connecte SES comptes avec SA clé. Elle est chiffrée avant d'aller dans la base et n'est jamais réaffichée.
- Lire est libre. Tout ce qui modifie quelque chose attend l'accord de la personne dans une fenêtre du site.
- Le chiffrement dépend de ADMIN_CODE : si tu le changes, chacun devra reconnecter ses plugins.
"""

import asyncio
import base64
import hashlib
import secrets

import httpx

import comptes
import plugin_github
import plugin_railway
import plugin_render
from plugin_github import Refus

SERVICES = {
    "github": {"nom": "GitHub", "module": plugin_github, "classe": plugin_github.Agent, "lien": "https://github.com/settings/personal-access-tokens/new",
               "texte": "Lire, corriger, tester et publier ton code",
               "aide": ["Donne un nom à la clé, puis choisis une date d'expiration.", "Repository access : choisis tes dépôts.",
                        "Permissions, en « Read and write » : Contents, Pull requests, Workflows, Administration. En lecture : Actions.",
                        "Touche « Generate token », puis colle la clé ici."]},
    "render": {"nom": "Render", "module": plugin_render, "classe": plugin_render.Render, "lien": "https://dashboard.render.com/u/settings?add-api-key",
               "texte": "Déployer, lire les logs, ajouter des variables",
               "aide": ["Touche « Create API key » et donne-lui un nom.", "Copie la clé : elle n'est montrée qu'une fois.", "Colle-la ici."]},
    "railway": {"nom": "Railway", "module": plugin_railway, "classe": plugin_railway.Railway, "lien": "https://railway.com/account/tokens",
                "texte": "Déployer, lire les logs, ajouter des variables",
                "aide": ["Donne un nom à la clé.", "Laisse « No workspace » pour voir tous tes projets.", "Crée la clé, copie-la, puis colle-la ici."]},
}
LIBRES = {"gh_depots", "gh_fichiers", "gh_lire", "rd_services", "rd_deploiements", "rd_logs", "rd_variables",
          "rw_projets", "rw_deploiements", "rw_logs", "rw_variables"}
TOUJOURS_POSSIBLE = {"gh_ecrire", "gh_modifier", "gh_tester", "rd_deployer", "rw_deployer"}  # les autres demandent à chaque fois
AVEC_VALEUR = {"rd_variable", "rw_variable"}
ATTENTE = 600  # secondes pour répondre à une demande d'autorisation
TABLE = """CREATE TABLE IF NOT EXISTS dk_connexions (
    client BIGINT NOT NULL REFERENCES dk_clients (id) ON DELETE CASCADE, service TEXT NOT NULL, jeton TEXT NOT NULL,
    compte TEXT NOT NULL DEFAULT '', cree TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (client, service))"""
_prete = False
_attentes: dict[str, tuple[int, asyncio.Future]] = {}


def permis(client: dict) -> bool:
    return client["forfait"] in comptes.PAYANTS


def exiger(client: dict) -> None:
    if not permis(client):
        raise comptes.Refus(402, "Les plugins sont disponibles à partir de Dark Pro, et avec Kevin 6.0.")


async def _preparer() -> None:
    global _prete
    if not _prete:
        await comptes.sql(TABLE)
        _prete = True


def _coffre():
    """La clé de chiffrement demande à la fois un secret de Render et un secret de la base."""
    from cryptography.fernet import Fernet
    if len(comptes.ADMIN_CODE) < 12:
        raise comptes.Refus(503, "ADMIN_CODE manque dans Render : les plugins ne peuvent pas protéger les clés.")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"plugins:" + comptes.ADMIN_CODE.encode() + b":" + comptes._cle).digest()))


async def _jetons(client: dict) -> dict[str, str]:
    from cryptography.fernet import InvalidToken
    await _preparer()
    jetons = {}
    for ligne in await comptes.sql("SELECT service, jeton FROM dk_connexions WHERE client = %s", client["id"]):
        try:
            jetons[ligne["service"]] = _coffre().decrypt(ligne["jeton"].encode()).decode()
        except InvalidToken:  # ADMIN_CODE a changé : la clé n'est plus lisible, il faut reconnecter
            await comptes.sql("DELETE FROM dk_connexions WHERE client = %s AND service = %s", client["id"], ligne["service"])
    return {s: j for s, j in jetons.items() if s in SERVICES}


async def etat(client: dict) -> dict:
    await _preparer()
    lies = {x["service"]: x["compte"] for x in await comptes.sql("SELECT service, compte FROM dk_connexions WHERE client = %s", client["id"])}
    return {"permis": permis(client), "services": [
        {"cle": cle, "connecte": cle in lies, "compte": lies.get(cle, ""), **{k: s[k] for k in ("nom", "texte", "lien", "aide")}} for cle, s in SERVICES.items()]}


async def connecter(client: dict, service: str, jeton: str) -> dict:
    """Essaie la clé avant de l'enregistrer."""
    exiger(client)
    jeton = "".join((jeton or "").split())
    if service not in SERVICES or not 10 <= len(jeton) <= 400 or not jeton.isascii():
        raise comptes.Refus(400, "Colle la clé complète.")
    await _preparer()
    coffre, outil = _coffre(), SERVICES[service]["classe"](jeton)
    try:
        compte = str(await outil.identite())[:80]
    except Refus as e:
        raise comptes.Refus(400, str(e)[:1].upper() + str(e)[1:200] + ".")
    except (httpx.HTTPError, KeyError, ValueError):
        raise comptes.Refus(502, f"{SERVICES[service]['nom']} ne répond pas. Réessaie dans une minute.")
    finally:
        await outil.fermer()
    await comptes.sql("""INSERT INTO dk_connexions (client, service, jeton, compte) VALUES (%s, %s, %s, %s)
                         ON CONFLICT (client, service) DO UPDATE SET jeton = EXCLUDED.jeton, compte = EXCLUDED.compte, cree = now()""",
                      client["id"], service, coffre.encrypt(jeton.encode()).decode(), compte)
    return await etat(client)


async def retirer(client: dict, service: str) -> dict:
    await _preparer()
    await comptes.sql("DELETE FROM dk_connexions WHERE client = %s AND service = %s", client["id"], service)
    return await etat(client)


# ==================== PENDANT UNE RÉPONSE ====================
class Boite:
    """Les outils des services que cette personne a connectés."""

    def __init__(self, client: dict, jetons: dict[str, str]):
        self.client_id = client["id"]
        self.outils = {s: SERVICES[s]["classe"](j) for s, j in jetons.items()}
        self.schema = [o for s in self.outils for o in SERVICES[s]["module"].OUTILS]
        self.noms = {o["function"]["name"]: s for s in self.outils for o in SERVICES[s]["module"].OUTILS}

    def services(self) -> str:
        return ", ".join(SERVICES[s]["nom"] for s in self.outils)

    def titre(self, nom: str, args: dict) -> tuple[str, str, str]:
        return SERVICES[self.noms[nom]]["module"].titre(nom, args)

    async def executer(self, nom: str, args: dict, valeur: str = "") -> tuple[bool, str, str]:
        outil = self.outils[self.noms[nom]]
        try:
            resultat = await (outil.executer(nom, args) if self.noms[nom] == "github" else outil.executer(nom, args, valeur))
            return True, *resultat
        except Refus as e:
            detail = str(e)
        except httpx.HTTPError:
            detail = "service injoignable"
        except (KeyError, IndexError, TypeError, ValueError) as e:
            detail = f"réponse inattendue ({type(e).__name__})"
        return False, f"Échec de {nom} : {detail}", f"Échec : {detail[:160]}"

    def modifies(self) -> bool:
        return "github" in self.outils and bool(self.outils["github"].modifies)

    async def proposer(self) -> str:
        return await self.outils["github"].proposer() if "github" in self.outils else ""

    async def fermer(self) -> None:
        for outil in self.outils.values():
            await outil.fermer()


async def ouvrir(client: dict) -> Boite | None:
    jetons = await _jetons(client) if permis(client) else {}
    return Boite(client, jetons) if jetons else None


def apercu(nom: str, args: dict) -> str:
    """Ce que l'action va vraiment faire, montré avant d'autoriser."""
    if nom == "gh_modifier":
        return f"{args.get('depot', '')} / {args.get('chemin', '')}\n\n--- retiré\n{args.get('ancien', '')}\n\n+++ ajouté\n{args.get('nouveau', '')}"[:6000]
    if nom == "gh_ecrire":
        return f"{args.get('depot', '')} / {args.get('chemin', '')}\n\n{args.get('contenu', '')}"[:6000]
    texte = "\n".join(f"{k} : {v}" for k, v in args.items())[:6000]
    return texte + ("\n\nTape la valeur ci-dessous. Elle va directement au service : l'IA ne la voit pas." if nom in AVEC_VALEUR else "")


def demander(client_id: int) -> tuple[str, asyncio.Future]:
    cle = secrets.token_urlsafe(16)
    _attentes[cle] = (client_id, asyncio.get_running_loop().create_future())
    return cle, _attentes[cle][1]


def oublier(cle: str) -> None:
    _attentes.pop(cle, None)


def repondre(client: dict, cle: str, choix: str, valeur: str) -> None:
    """Seule la personne qui a lancé la demande peut y répondre."""
    client_id, attente = _attentes.get(cle, (None, None))
    if client_id != client["id"] or attente.done():
        raise comptes.Refus(404, "Cette demande n'est plus valable.")
    attente.set_result((choix if choix in ("une_fois", "toujours") else "refuser", valeur[:5000]))
