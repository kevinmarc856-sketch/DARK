"""
Réponses qui continuent sur le serveur quand la personne quitte le site, et notification quand elles sont prêtes.

Tout est en mémoire : rien n'est écrit dans la base. Une réponse est gardée 6 heures, puis effacée.
Si le serveur redémarre pendant une réponse, elle est perdue et le site propose « Réessayer ».
"""

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import time
from collections import OrderedDict
from urllib.parse import urlparse

log = logging.getLogger("reponses")

GARDE = 6 * 3600      # secondes pendant lesquelles une réponse finie peut être retrouvée
MAXIMUM = 300         # réponses gardées en même temps, tous clients confondus
EN_MEME_TEMPS = 3     # réponses en cours par client
BATTEMENT = 10        # signe de vie, pour que la connexion ne soit pas coupée

reponses: "OrderedDict[str, Reponse]" = OrderedDict()


class Reponse:
    def __init__(self, ident: str, client_id):
        self.ident, self.client_id = ident, client_id
        self.evenements: list[str] = []
        self.signal = asyncio.Event()
        self.finie, self.reussie = False, False
        self.cachee = False       # la personne a quitté l'écran, même si la connexion tient encore
        self.ecoutes = 0          # pages qui lisent la réponse en direct
        self.abonnement = ""      # adresse de notification donnée par le navigateur
        self.quand = time.monotonic()
        self.tache: asyncio.Task | None = None

    def _reveiller(self) -> None:
        ancien, self.signal = self.signal, asyncio.Event()
        ancien.set()

    def ajouter(self, evenement: str) -> None:
        self.evenements.append(evenement)
        self.reussie = self.reussie or evenement.startswith("event: final")
        self._reveiller()

    def terminer(self) -> None:
        self.finie, self.quand = True, time.monotonic()
        if self.reussie:
            # Nouvelle liste : les pages qui lisent encore l'ancienne ne sont pas perturbées
            self.evenements = resserrer(self.evenements)
        self._reveiller()


def _sse(nom: str, donnees: dict) -> str:
    return f"event: {nom}\ndata: {json.dumps(donnees, ensure_ascii=False)}\n\n"


def resserrer(evenements: list[str]) -> list[str]:
    """Une fois la réponse finie, les milliers de petits morceaux de texte ne servent plus."""
    etapes, garde, pensee, fin = {}, [], "", []
    for e in evenements:
        entete, _, corps = e.partition("\n")
        nom = entete.removeprefix("event: ")
        if nom == "etape":
            d = json.loads(corps.removeprefix("data: "))
            etapes[d["id"]] = e
        elif nom == "reflexion":
            pensee += json.loads(corps.removeprefix("data: "))["texte"]
        elif nom in ("image", "compressed"):
            garde.append(e)
        elif nom in ("final", "error"):
            fin.append(e)
    return [*garde, *etapes.values(), *([_sse("reflexion", {"texte": pensee})] if pensee else []), *fin]


def nettoyer_ident(texte: str) -> str:
    return texte if re.fullmatch(r"[A-Za-z0-9-]{16,64}", texte or "") else ""


def trouver(ident: str, client_id) -> "Reponse | None":
    """Seule la personne qui a posé la question peut retrouver sa réponse."""
    r = reponses.get(ident)
    return r if r and r.client_id == client_id else None


def trop_en_cours(client_id) -> bool:
    return sum(r.client_id == client_id and not r.finie for r in reponses.values()) >= EN_MEME_TEMPS


def _menage() -> None:
    limite = time.monotonic() - GARDE
    for ident in [i for i, r in reponses.items() if r.finie and r.quand < limite]:
        del reponses[ident]
    for ident in [i for i, r in reponses.items() if r.finie][:max(0, len(reponses) - MAXIMUM)]:
        del reponses[ident]


def demarrer(ident: str, client_id, source, http, abonnement: str = "") -> Reponse:
    """Lance la réponse dans une tâche à part : fermer la page ne l'arrête plus."""
    _menage()
    r = reponses[ident] = Reponse(ident, client_id)
    r.abonnement = abonnement if adresse_permise(abonnement) else ""

    async def produire() -> None:
        try:
            async for evenement in source:
                r.ajouter(evenement)
        except asyncio.CancelledError:
            r.ajouter(_sse("error", {"text": "Réponse arrêtée."}))
            return
        except Exception:
            log.exception("Erreur inattendue pendant une réponse")
            r.ajouter(_sse("error", {"text": "Erreur inattendue du serveur."}))
        finally:
            partie = r.cachee or not r.ecoutes
            r.terminer()
        if r.reussie and partie and r.abonnement:
            await prevenir(http, r.abonnement)

    r.tache = asyncio.create_task(produire())
    return r


async def suivre(r: Reponse):
    """Rejoue la réponse depuis le début, puis continue en direct."""
    r.ecoutes += 1
    evenements, i = r.evenements, 0
    try:
        while True:
            signal = r.signal
            while i < len(evenements):
                i += 1
                yield evenements[i - 1]
            if r.finie:
                return
            if i < len(evenements):
                continue
            try:
                await asyncio.wait_for(signal.wait(), BATTEMENT)
            except asyncio.TimeoutError:
                yield ": attente\n\n"
    finally:
        r.ecoutes -= 1


def arreter(r: Reponse) -> None:
    if r.tache and not r.tache.done():
        r.tache.cancel()


# ==================== NOTIFICATIONS ====================
# Le navigateur donne une adresse chez Google, Apple, Mozilla ou Microsoft. On la sonne sans aucun contenu :
# le texte « … a répondu » est écrit par le téléphone, la question et la réponse ne passent jamais par là.
SERVICES_PUSH = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com")
SERVICES_PUSH_FINS = (".push.apple.com", ".notify.windows.com", ".push.services.mozilla.com")
_cle = None


def adresse_permise(adresse: str) -> bool:
    """Le serveur n'appelle que les vrais services de notification, jamais une adresse inventée."""
    try:
        u = urlparse(adresse or "")
        hote = u.hostname or ""
        return (len(adresse) < 1000 and u.scheme == "https" and u.port in (None, 443) and not u.username
                and (hote in SERVICES_PUSH or hote.endswith(SERVICES_PUSH_FINS)))
    except ValueError:
        return False


def _b64(octets: bytes) -> str:
    return base64.urlsafe_b64encode(octets).decode().rstrip("=")


def preparer_cle(secret: str) -> None:
    """Clé de notification calculée à partir d'un secret déjà présent dans Render : rien de plus à régler."""
    global _cle
    _cle = None
    if not secret:
        return
    try:
        from cryptography.hazmat.primitives.asymmetric import ec
    except ImportError:
        log.warning("Notifications désactivées : ajoute « cryptography » dans requirements.txt")
        return
    ordre = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
    nombre = int.from_bytes(hashlib.sha512(b"notifications:" + secret.encode()).digest(), "big") % (ordre - 1) + 1
    _cle = ec.derive_private_key(nombre, ec.SECP256R1())


def cle_publique() -> str:
    """À donner au navigateur. Vide si les notifications ne sont pas possibles."""
    if not _cle:
        return ""
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    return _b64(_cle.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))


def _jeton(adresse: str) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    u = urlparse(adresse)
    site = os.environ.get("RENDER_EXTERNAL_URL", "").strip() or "https://t.me"
    corps = ".".join(_b64(json.dumps(x, separators=(",", ":")).encode()) for x in (
        {"typ": "JWT", "alg": "ES256"},
        {"aud": f"{u.scheme}://{u.hostname}", "exp": int(time.time()) + 12 * 3600, "sub": site}))
    a, b = decode_dss_signature(_cle.sign(corps.encode(), ec.ECDSA(hashes.SHA256())))
    return f"{corps}.{_b64(a.to_bytes(32, 'big') + b.to_bytes(32, 'big'))}"


async def prevenir(http, adresse: str) -> int:
    if not _cle:
        return 0
    try:
        res = await http.post(adresse, content=b"", timeout=15, headers={
            "Authorization": f"vapid t={_jeton(adresse)}, k={cle_publique()}", "TTL": "3600", "Urgency": "high"})
        if res.status_code >= 300:
            log.warning("Notification refusée par %s : %s", urlparse(adresse).hostname, res.status_code)
        return res.status_code
    except Exception as e:
        log.warning("Notification impossible : %s", type(e).__name__)
        return 0
