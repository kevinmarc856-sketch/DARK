"""
Bot Telegram : menu, espace administrateur, demandes venues du site et même IA que le site.
L'IA répond seulement après le bouton « 🤖 (nom de l'IA) ». Chaque écran remplace le précédent.
Un prix ou une limite se change en trois étapes : nouvelle valeur, vérification, confirmation.
Il démarre tout seul si TELEGRAM_BOT_TOKEN (ou BOT_TOKEN) est dans Render.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from urllib.parse import parse_qsl, urlparse

import httpx
from fastapi import BackgroundTasks, FastAPI, Request

import acces
import comptes
import paiement
from prompts import PROMPT_TELEGRAM

log = logging.getLogger("bot")
JETON = (os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("BOT_TOKEN", "")).strip(" \n\t\"'")
ADRESSE = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
EVEILLE = os.environ.get("GARDER_EVEILLE", "1").strip() != "0"
API = f"https://api.telegram.org/bot{JETON}"
SECRET = hashlib.sha256(f"webhook:{JETON}".encode()).hexdigest()

MENU, NOUVELLE, BALAI = "🏠 Menu", "✏️ Nouvelle discussion", "🧹 Balai"
ANCIENS_BOUTONS = {"⬅️ Quitter l'IA": MENU, "🧹 Nouvelle discussion": NOUVELLE}  # claviers déjà ouverts chez les clients
CLAVIER_IA = {"keyboard": [[{"text": NOUVELLE}], [{"text": MENU}, {"text": BALAI}]], "resize_keyboard": True, "is_persistent": True,
              "input_field_placeholder": "Écris ton message"}
COMMANDES = [("menu", "🏠 Revenir au menu"), ("start", "👑 Ouvrir le menu"), ("ia", "🤖 Parler à l'IA"), ("compte", "👤 Mon forfait et mon énergie"),
             ("reset", "✏️ Nouvelle discussion"), ("balai", "🧹 Tout effacer"), ("support", "☎️ Contacter l'administrateur")]
NOMS = {"dictee": "Dictée vocale", "gratuit": "Gratuit", "base": "Accès de base", "pro": "Dark Pro", "premium": "Dark Premium", "kevin6": "Kevin 6.0", "admin": "Administrateur"}
SIGNES = {"gratuit": "⚪️", "base": "🟢", "pro": "🔵", "premium": "👑", "kevin6": "💎", "admin": "⭐", "dictee": "🎙"}

# Réglages modifiables ici : titre et consigne montrés à l'administrateur
_ENERGIE = "Envoie le nombre de tokens par jour. Exemple : {}\n0 = sans limite."
REGLABLES = {
    "prix_pro": ("🔵 Prix de Dark Pro", "Envoie le nouveau prix en dollars. Exemple : 5\n0 affiche « Prix sur demande » et bloque la commande."),
    "prix_premium": ("👑 Prix de Dark Premium", "Envoie le nouveau prix en dollars. Exemple : 7\n0 affiche « Prix sur demande » et bloque la commande."),
    "prix_kevin6": ("💎 Prix de Kevin 6.0", "Envoie le nouveau prix en dollars. Exemple : 15\n0 affiche « Prix sur demande » et bloque la commande."),
    "energie_gratuit": ("⚪️ Énergie gratuite", _ENERGIE.format("40000")),
    "energie_pro": ("🔵 Énergie de Dark Pro", _ENERGIE.format("180000")),
    "energie_premium": ("👑 Énergie de Dark Premium", _ENERGIE.format("600000")),
    "energie_kevin6": ("💎 Énergie de Kevin 6.0", _ENERGIE.format("900000")),
    "heures": ("🕒 Heures de recharge", "Envoie les heures, à l'heure d'Haïti. Exemple : 7, 13, 19\nL'énergie remonte d'une part égale à chaque heure."),
    "natcash": ("📱 Numéro NatCash", "Envoie le numéro qui reçoit l'argent. Exemple : +509 00 00 00 00"),
    "natcash_nom": ("👤 Nom NatCash", "Envoie le nom que NatCash affiche au client avant de payer."),
    "meru": ("🔗 Lien Meru", "Envoie le lien de paiement complet, avec https://"),
    "prix_dictee": ("🎙 Prix de la dictée vocale", "Envoie le prix en dollars. 0 = dictée offerte à tous."),
    "taux": ("💱 Taux du dollar", "Envoie combien de gourdes vaut 1 dollar. Exemple : 135"),
    "paiement": ("📝 Note de paiement", "Envoie un texte en plus, affiché aux clients. Exemple : paiement accepté de 7 h à 21 h"),
    "annonce": ("📢 Annonce du site", "Envoie le texte à afficher sur l'accueil du site et dans le bot. Exemple : Promo ce week-end sur Dark Pro\n0 = retirer l'annonce."),
    "github_client": ("🐙 Connexion GitHub", "Pour que les clients connectent GitHub sans copier de clé. À faire une seule fois :\n\n"
                      "1. Ouvre https://github.com/settings/applications/new\n2. Application name : Dark Kevin\n3. Homepage URL et Authorization callback URL : l'adresse de ton site\n"
                      "4. Coche « Enable Device Flow » (flux de périphériques). Décoche l'expiration des jetons d'accès, sinon GitHub se déconnecte tout seul\n5. Touche « Register application »\n6. Copie le « Client ID » et envoie-le ici\n\n"
                      "N'envoie jamais le « Client secret ». Il ne sert pas.\n0 = désactiver."),
    "contact": ("☎️ Contact", "Envoie le compte Telegram que les clients doivent contacter. Exemple : @monpseudo"),
    "nom_ia": ("✏️ Nom de l'IA", "Envoie le nom affiché partout. Exemple : Dark Kevin, ou Da Vinci"),
}
PAS = {"prix_pro": 1, "prix_premium": 1, "prix_kevin6": 1, "prix_dictee": 1, "taux": 1,
       "energie_gratuit": 10_000, "energie_pro": 20_000, "energie_premium": 50_000, "energie_kevin6": 50_000}
DANS_PAIEMENT = ("prix_pro", "prix_premium", "prix_kevin6", "taux", "natcash", "natcash_nom", "meru", "paiement")
DANS_AJOUTS = ("annonce", "github_client")
DANS_ENERGIE = ("energie_gratuit", "energie_pro", "energie_premium", "energie_kevin6", "heures")


def chiffre(x: float) -> str:
    """Nombre sans écriture scientifique, pour les boutons : 1000000, 7.5"""
    return str(int(x)) if x == int(x) else f"{x:.2f}".rstrip("0")


TABLE = """CREATE TABLE IF NOT EXISTS dk_telegram (
    chat BIGINT PRIMARY KEY, client BIGINT, utilises INTEGER NOT NULL DEFAULT 0)"""
COLONNES = """ALTER TABLE dk_telegram
    ADD COLUMN IF NOT EXISTS nom TEXT NOT NULL DEFAULT '', ADD COLUMN IF NOT EXISTS forfait TEXT NOT NULL DEFAULT 'gratuit',
    ADD COLUMN IF NOT EXISTS suspendu BOOLEAN NOT NULL DEFAULT FALSE, ADD COLUMN IF NOT EXISTS admin BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT 'menu', ADD COLUMN IF NOT EXISTS ecran BIGINT,
    ADD COLUMN IF NOT EXISTS traces BIGINT[] NOT NULL DEFAULT '{}'"""
_table_prete = False
_taches: set = set()

historiques: "OrderedDict[int, list]" = OrderedDict()
taches_ia: dict[int, str] = {}  # discussion -> tâche en cours (« prompt_image »)
_transcrire = None
_tester = None
verrous: dict[int, asyncio.Lock] = {}
recus = 0


_reseau: httpx.AsyncClient | None = None


def reseau() -> httpx.AsyncClient:
    """Une seule connexion gardée ouverte vers Telegram : chaque envoi est bien plus rapide."""
    global _reseau
    if _reseau is None:
        _reseau = httpx.AsyncClient(timeout=30, limits=httpx.Limits(keepalive_expiry=90))
    return _reseau


def lancer(coroutine) -> asyncio.Task:
    """Travail en arrière-plan ; on garde une référence, sinon Python peut l'arrêter."""
    tache = asyncio.get_running_loop().create_task(coroutine)
    _taches.add(tache)
    tache.add_done_callback(_taches.discard)
    return tache


async def tg_api(method: str, garder: bool = False, **payload) -> dict:
    """« garder » : message déjà effacé par le programme, inutile de le retenir pour le balai."""
    payload = {cle: v for cle, v in payload.items() if v is not None}
    try:
        try:
            data = (await reseau().post(f"{API}/{method}", json=payload)).json()
        except (httpx.ConnectError, httpx.RemoteProtocolError):  # connexion fermée par Telegram après une pause
            data = (await reseau().post(f"{API}/{method}", json=payload)).json()
    except (httpx.HTTPError, ValueError) as e:
        log.warning("Telegram ne répond pas (%s) : %s", method, type(e).__name__)
        return {"ok": False, "description": "réseau"}
    if not data.get("ok") and "not modified" not in str(data.get("description")):
        log.warning("Telegram a refusé %s : %s", method, data.get("description"))
    if method == "sendMessage" and data.get("ok") and not garder:
        tracer(payload["chat_id"], data["result"].get("message_id"))
    return data


def tracer(chat_id: int, message_id: int | None) -> None:
    """Retient les 300 derniers messages de la discussion, pour que le balai sache quoi effacer."""
    if message_id:
        lancer(comptes.sql("UPDATE dk_telegram SET traces = (ARRAY[%s::bigint] || traces)[1:300] WHERE chat = %s", message_id, chat_id))


async def dire(chat_id: int, texte: str, clavier: dict | None = None, garder: bool = False) -> dict:
    return await tg_api("sendMessage", garder, chat_id=chat_id, text=texte, reply_markup=clavier)


async def montrer(chat_id: int, texte: str, boutons: list, message_id: int | None = None) -> None:
    """Affiche un écran du menu ; remplace le message d'avant pour ne pas remplir la discussion."""
    envoi = {"chat_id": chat_id, "text": texte, "parse_mode": "HTML", "reply_markup": {"inline_keyboard": boutons}}
    if message_id:
        res = await tg_api("editMessageText", message_id=message_id, **envoi)
        if res.get("ok") or "not modified" in str(res.get("description")):
            await comptes.sql("UPDATE dk_telegram SET ecran = %s WHERE chat = %s", message_id, chat_id)
            return
    nouveau = (await tg_api("sendMessage", **envoi)).get("result", {}).get("message_id")
    if nouveau:
        avant = (await comptes.sql("SELECT ecran FROM dk_telegram WHERE chat = %s", chat_id) or [{"ecran": None}])[0]["ecran"]
        await comptes.sql("UPDATE dk_telegram SET ecran = %s WHERE chat = %s", nouveau, chat_id)
        if avant and avant != nouveau:
            lancer(tg_api("deleteMessage", chat_id=chat_id, message_id=avant))


def split_markdown_blocks(text: str) -> list[tuple[str, str, str]]:
    """Découpe en segments (type, contenu, langage) : 'text' ou 'code'."""
    parts, lignes, langue, dans_code = [], [], "", False
    for ligne in [*text.split("\n"), None]:
        cloture = ligne is not None and ligne.strip().startswith("```")
        if ligne is None or cloture:
            contenu = "\n".join(lignes)
            if dans_code and langue.lower() == "dialogue":  # un dialogue reste du texte, avec les prénoms en gras
                contenu = re.sub(r"^\s*\**([^:*\n]{1,30}?)\s*:\**\s*", r"**\1 :** ", contenu, flags=re.M)
                parts.append(("text", contenu.strip(), ""))
            elif contenu.strip():
                parts.append(("code", contenu, langue) if dans_code else ("text", contenu.strip(), ""))
            lignes = []
            if cloture:
                dans_code = not dans_code
                langue = re.sub(r"[^\w+-]", "", ligne.strip().strip("`").split(" ")[0])
        else:
            lignes.append(ligne)
    return parts


def escape_html(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def decouper(texte: str, taille: int = 4000) -> list[str]:
    """Telegram refuse les messages de plus de 4096 caractères : on coupe, si possible en fin de ligne."""
    morceaux = []
    while len(texte) > taille:
        coupe = texte.rfind("\n", 0, taille)
        if coupe <= 0:
            coupe = taille
        morceaux.append(texte[:coupe])
        texte = texte[coupe:].removeprefix("\n")
    morceaux.append(texte)
    return [m for m in morceaux if m.strip()]


def html_telegram(texte: str) -> str:
    """Titres, gras, citations, liens et code en ligne, au format accepté par Telegram."""
    t = escape_html(texte)
    t = re.sub(r"^#{1,6}\s+(.+)$", lambda m: "**" + m[1].replace("**", "") + "**", t, flags=re.M)
    t = re.sub(r"^(\s*)[-*]\s+", r"\1• ", t, flags=re.M)
    morceaux = re.split(r"(`[^`\n]+`)", t)
    for k, x in enumerate(morceaux):
        if k % 2:
            morceaux[k] = f"<code>{x[1:-1]}</code>"
        else:
            x = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", x)
            morceaux[k] = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s)\"]+)\)", r'<a href="\2">\1</a>', x)
    t = "".join(morceaux)
    return re.sub(r"(?:^&gt;.*(?:\n|$))+", lambda m: "<blockquote>" + re.sub(r"^&gt; ?", "", m[0].strip("\n"), flags=re.M) + "</blockquote>\n", t, flags=re.M).strip("\n")


def apercu(texte: str) -> str:
    """Réponse en cours d'écriture, dans un seul message."""
    html = [f"<pre>{escape_html(c)}</pre>" if g == "code" else html_telegram(c) for g, c, _ in split_markdown_blocks(texte)]
    return "\n\n".join(html) + " ▌"


EXTENSIONS = {"javascript": "js", "python": "py", "typescript": "ts", "bash": "sh", "shell": "sh", "text": "txt", "": "txt"}


async def envoyer_fichier(chat_id: int, nom: str, contenu: str) -> dict:
    res = await reseau().post(f"{API}/sendDocument", data={"chat_id": str(chat_id)},
                              files={"document": (nom, contenu.encode("utf-8"), "text/plain")})
    data = res.json()
    tracer(chat_id, (data.get("result") or {}).get("message_id"))
    return data


async def envoyer_morceau(chat_id: int, html: str, brut: str, message_id: int | None) -> None:
    """Remplace le message en cours s'il y en a un, sinon en envoie un nouveau. Sans mise en forme si Telegram la refuse."""
    for texte, mode in ((html, "HTML"), (brut, None)):
        if message_id:
            res = await tg_api("editMessageText", chat_id=chat_id, message_id=message_id, text=texte, parse_mode=mode)
            if res.get("ok") or "not modified" in str(res.get("description")):
                return
        elif (await tg_api("sendMessage", chat_id=chat_id, text=texte, parse_mode=mode)).get("ok"):
            return
    if message_id:
        await tg_api("sendMessage", chat_id=chat_id, text=brut)


async def send_telegram_reply(chat_id: int, text: str, message_id: int | None = None, pied: str = "") -> None:
    """Le texte et chaque script partent dans des messages séparés : copier un script ne copie que lui.
    Un script trop long pour un seul message est envoyé en fichier, pour rester entier."""
    avant = ""
    segments = split_markdown_blocks(text)
    if pied and (not segments or segments[-1][0] == "code"):
        segments.append(("text", "", ""))  # la mention ne doit pas se retrouver dans un script à copier
    for rang, (genre, contenu, langue) in enumerate(segments):
        if genre == "code" and len(contenu) > 4000:
            nom = re.search(r"([\w.-]+\.[a-z0-9]{1,5})[`*:\s]*$", avant, re.I)
            nom = nom[1] if nom else "script." + EXTENSIONS.get(langue.lower(), langue.lower() or "txt")
            if (await envoyer_fichier(chat_id, nom, contenu)).get("ok"):
                continue
        if pied and rang == len(segments) - 1 and not contenu:
            await envoyer_morceau(chat_id, f"<i>{escape_html(pied)}</i>", pied, message_id)
            message_id = None
        morceaux = decouper(contenu, 3800)
        for n, morceau in enumerate(morceaux):
            if genre == "code":
                classe = f' class="language-{langue}"' if langue else ""
                html = f"<pre><code{classe}>{escape_html(morceau)}</code></pre>"
            else:
                html, avant = html_telegram(morceau), morceau
                if pied and rang == len(segments) - 1 and n == len(morceaux) - 1:
                    html, morceau = f"{html}\n\n<i>{escape_html(pied)}</i>", f"{morceau}\n\n{pied}"
            await envoyer_morceau(chat_id, html, morceau, message_id)
            message_id = None
    if message_id:  # rien n'a remplacé le message en cours
        await tg_api("deleteMessage", chat_id=chat_id, message_id=message_id)


def historique_court(historique: list[dict], maximum: int = 8000) -> list[dict]:
    """Groq limite la taille des demandes : on envoie les derniers messages, les plus anciens sont raccourcis."""
    garde = []
    for m in reversed(historique):
        texte = m["content"]
        if garde and len(texte) > maximum:
            if maximum > 500:
                garde.append({**m, "content": texte[:maximum] + "\n[… coupé]"})
            break
        garde.append(m)
        maximum -= len(texte)
    return garde[::-1]


# ---------- comptes ----------
async def preparer_table() -> None:
    global _table_prete
    if not _table_prete:
        await comptes.sql(TABLE)
        await comptes.sql(COLONNES)
        _table_prete = True


async def client_telegram(chat_id: int, nom: str = "") -> dict:
    """Le compte de cette personne, créé la première fois. C'est le même compte dans le bot et dans la mini-app."""
    await preparer_table()
    nom = " ".join(nom.split())[:40]
    ligne = (await comptes.sql("""INSERT INTO dk_telegram (chat, nom) VALUES (%s, %s) ON CONFLICT (chat) DO UPDATE
                                  SET nom = CASE WHEN EXCLUDED.nom = '' THEN dk_telegram.nom ELSE EXCLUDED.nom END RETURNING *""", chat_id, nom))[0]
    trouve = await comptes.sql("SELECT * FROM dk_clients WHERE id = %s", ligne["client"]) if ligne["client"] else []
    if not trouve:
        trouve = await comptes.sql("""INSERT INTO dk_clients (nom, numero, code, forfait, utilises, suspendu) VALUES (%s, %s, '', %s, %s, %s)
                                      ON CONFLICT (numero) DO UPDATE SET vu = now() RETURNING *""",
                                   ligne["nom"] or "Ami", f"tg{chat_id}", ligne["forfait"], ligne["utilises"], ligne["suspendu"])
        await comptes.sql("UPDATE dk_telegram SET client = %s WHERE chat = %s", trouve[0]["id"], chat_id)
    if ligne["admin"] and trouve[0]["forfait"] != "admin":
        trouve = await comptes.sql("UPDATE dk_clients SET forfait = 'admin', confirme = TRUE, suspendu = FALSE WHERE id = %s RETURNING *", trouve[0]["id"])
    return {**trouve[0], "chat": chat_id, "mode": ligne["mode"], "admin": ligne["admin"]}


async def changer_mode(chat_id: int, mode: str) -> None:
    await comptes.sql("UPDATE dk_telegram SET mode = %s WHERE chat = %s", mode, chat_id)


async def compte_mini_app(donnees: str) -> dict:
    """Vérifie la signature de Telegram, puis renvoie le compte de la personne qui a ouvert la mini-app."""
    if not JETON:
        raise comptes.Refus(503, "Le bot Telegram n'est pas configuré.")
    champs = dict(parse_qsl(donnees, keep_blank_values=True))
    recu = champs.pop("hash", "")
    cle = hmac.new(b"WebAppData", JETON.encode(), hashlib.sha256).digest()
    attendu = hmac.new(cle, "\n".join(f"{k}={v}" for k, v in sorted(champs.items())).encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(recu.encode(), attendu.encode()):
        raise comptes.Refus(401, "Telegram n'a pas confirmé ton identité. Ferme la mini-app et rouvre-la depuis le bot.")
    if time.time() - int(champs.get("auth_date", "0")) > 86400:
        raise comptes.Refus(401, "Cette page est trop ancienne. Rouvre la mini-app depuis le bot.")
    personne = json.loads(champs["user"])
    return await client_telegram(int(personne["id"]), personne.get("first_name", ""))


async def delier(client: dict) -> None:
    """Avant de supprimer un compte : la discussion Telegram garde le nombre d'essais déjà utilisés."""
    await preparer_table()
    await comptes.sql("UPDATE dk_telegram SET client = NULL, utilises = %s, forfait = 'gratuit' WHERE client = %s", client["utilises"], client["id"])


def nom_ia() -> str:
    return comptes.NOM_IA


def marque() -> str:
    return escape_html(comptes.NOM_IA.upper()) + " ★"


def mention() -> str:
    return f"{comptes.NOM_IA} peut se tromper. Vérifie les informations importantes."


def texte_support() -> str:
    return f"☎️ Contacte l'administrateur : @{comptes.CONTACT}"


# ---------- administrateur ----------
async def chats_admin() -> set[int]:
    await preparer_table()
    return {ligne["chat"] for ligne in await comptes.sql("SELECT chat FROM dk_telegram WHERE admin")}


def _prevenir(texte: str, boutons: list | None = None) -> None:
    """Envoie un message à l'administrateur sans faire attendre le client."""
    async def envoyer():
        try:
            for chat in await chats_admin():
                await dire(chat, texte, {"inline_keyboard": boutons} if boutons else None)
        except Exception as e:
            log.warning("Administrateur non prévenu : %s", type(e).__name__)
    if JETON:
        lancer(envoyer())


def _fiche(client: dict) -> str:
    return f"👤 Nom : {client['nom']}\n📱 Numéro : {comptes.numero_lisible(client['numero'])}"


def annoncer_connexion(client: dict, titre: str) -> None:
    if client["forfait"] == "admin":
        return
    detail = f"{SIGNES[client['forfait']]} Forfait : {NOMS[client['forfait']]}"
    _prevenir(f"🔔 {titre}\n{_fiche(client)}\n{detail}")


def texte_fin(client: dict) -> str:
    return f"🪫 Énergie vide\n{_fiche(client)}\n{SIGNES[client['forfait']]} Forfait : {NOMS[client['forfait']]}\n\nElle revient seule à la prochaine recharge. Voulez-vous faire quelque chose ?"


def boutons_fin(ident: int) -> list:
    return [[b("🔵 Dark Pro", f"pro|c|{ident}"), b("👑 Dark Premium", f"premium|c|{ident}")],
            [b("💎 Kevin 6.0", f"kevin6|c|{ident}"), b("⚡ Recharger", f"recharge|c|{ident}")],
            [b("❌ Bloquer", f"refuse|c|{ident}"), b("👌 Laisser", f"pause|c|{ident}")]]


def annoncer_fin(client: dict) -> None:
    """Une annonce par client et par jour, au plus."""
    if client["forfait"] != "admin" and not comptes.depasse(f"fin:{client['id']}", 1, 86400):
        _prevenir(texte_fin(client), boutons_fin(client["id"]))


async def effacer_apres(chat_id: int, message_id: int, secondes: float = 4) -> None:
    """Une confirmation reste quelques secondes à l'écran, puis disparaît toute seule."""
    await asyncio.sleep(secondes)
    await tg_api("deleteMessage", chat_id=chat_id, message_id=message_id)


# ---------- écrans du menu ----------
def b(texte: str, donnee: str) -> dict:
    return {"text": texte, "callback_data": donnee}


def mini_app(texte: str = "📱 Mini App", page: str = "") -> list:
    """Une ligne avec le bouton de la mini-app, ou rien si l'adresse du site est inconnue."""
    return [[{"text": texte, "web_app": {"url": ADRESSE + page}}]] if ADRESSE.startswith("https://") else []


RETOUR = [b("🏠 Menu", "m|menu")]


def valeur_reglage(cle: str, valeur=None) -> str:
    """Texte lisible d'un réglage, actuel ou proposé."""
    valeur = comptes.REGLAGES[cle] if valeur is None else valeur
    if cle == "prix_dictee":
        return comptes.texte_prix(valeur) or "offerte à tous"
    if cle.startswith("prix_"):
        return comptes.texte_prix(valeur) or "sur demande"
    if cle.startswith("energie_"):
        return f"{int(valeur):,} tokens par jour".replace(",", " ") if valeur else "sans limite"
    if cle == "heures":
        return ", ".join(f"{h.strip()} h" for h in str(valeur).split(",")) + " (Haïti)"
    if cle == "taux":
        return f"1 $ = {valeur:g} gourdes" if valeur else "non défini"
    return ("@" if cle == "contact" else "") + (str(valeur) or "non défini")


async def ecran_mot_de_passe(chat_id: int, message_id: int | None = None) -> None:
    await changer_mode(chat_id, "mdp")
    await montrer(chat_id, f"🔒 <b>{marque()}</b>\n\nQuel est le mot de passe ?\nEnvoie-le ici, je l'efface aussitôt.\n\n<i>Tu n'es pas l'administrateur ? Touche le bouton.</i>",
                  [[b("➡️ Continuer comme client", "m|client")]], message_id)


async def ecran_menu(chat_id: int, client: dict, message_id: int | None = None, note: str = "") -> None:
    await changer_mode(chat_id, "menu")
    ia = [b(f"🤖 {nom_ia()} IA", "m|ia")]
    if client["admin"]:
        d, attente = await comptes.liste_clients(""), len(await acces.demandes_en_attente())
        texte = (f"{note}👑 <b>Vous êtes l'admin du bot de l'IA {marque()}</b>\n\n"
                 f"👥 Clients : <b>{d['total']}</b>, dont <b>{d['payants']}</b> payants\n🧾 Demandes en attente : <b>{attente}</b>\n\n"
                 + "".join(f"{SIGNES[c]} {NOMS[c]} : <b>{valeur_reglage('prix_' + c)}</b>, {valeur_reglage('energie_' + c)}\n" for c in comptes.A_VENDRE)
                 + f"⚪️ Gratuit : <b>{valeur_reglage('energie_gratuit')}</b>\n🕒 Recharges : <b>{valeur_reglage('heures')}</b>\n"
                 f"🎙 Dictée : <b>{valeur_reglage('prix_dictee')}</b>\n☎️ Contact : <b>{valeur_reglage('contact')}</b>\n\n"
                 f"🕒 {acces.heure_paris()}, heure de Paris\n\n"
                 "Ce que vous changez ici change aussi sur le site.")
        boutons = [ia, *mini_app(),
                   [b("➕ Ajouter au site", "m|ajouter")],
                   [b("💰 Prix et paiement", "m|paiements"), b("⚡ Énergie", "m|energie")],
                   [b(f"🧾 Demandes ({attente})", "m|demandes"), b("👥 Clients", "m|clients")],
                   [b("🎙 Dictée", "r|prix_dictee"), b("☎️ Contact", "r|contact")],
                   [b("🧪 Tester les IA", "m|tester"), b("✏️ Nom de l'IA", "r|nom_ia")],
                   [b("🔄 Actualiser le site et l'APK", "m|actualiser")],
                   [b("🧹 Balai", "m|balai")],
                   [b("🔒 Quitter l'espace admin", "m|quitter")]]
    else:
        texte = f"{note}👑 <b>{marque()}</b>\n\n{escape_html(client['nom'])}, tu es au bon endroit. Choisis, et fais vite."
        if comptes.REGLAGES["annonce"]:
            texte += f"\n\n📢 {escape_html(comptes.REGLAGES['annonce'])}"
        boutons = [ia, *mini_app(), [b("🖼 Image vers prompt", "m|prompt")],
                   [b("👑 Forfaits et prix", "m|forfaits"), b("👤 Mon compte", "m|compte")],
                   [{"text": "☎️ Contacter l'administrateur", "url": f"https://t.me/{comptes.CONTACT}"}],
                   [b("🧹 Balai", "m|balai"), b("🔒 Admin", "m|mdp")]]
    await montrer(chat_id, texte, boutons, message_id)


def jauge(e: dict) -> str:
    """Barre d'énergie en texte."""
    if not e["max"]:
        return "⚡ Énergie : <b>sans limite</b>"
    plein = round((100 - e["pourcent"]) / 10)
    return f"⚡ Énergie : {'▰' * plein}{'▱' * (10 - plein)} <b>{100 - e['pourcent']} %</b>\n🔋 Prochaine recharge à {e['recharge']}"


async def ecran_forfaits(chat_id: int, client: dict, message_id: int | None = None) -> None:
    etat = await acces.etat(client)
    lignes = [f"{'✅' if a['actif'] else SIGNES[a['cle']]} <b>{a['nom']}</b> : {a['prix']}\n{a['detail']}" for a in etat["acces"]]
    lignes.append(jauge(etat["energie"]))
    if etat["demandes"]:
        lignes.append("🧾 <b>Mes demandes</b>\n" + "\n".join(f"n° {d['id']} · {d['objet']} · {d['statut']}{' · « ' + escape_html(d['reponse']) + ' »' if d['reponse'] else ''}" for d in etat["demandes"][:3]))
    if comptes.PAIEMENT:
        lignes.append(f"💳 {escape_html(comptes.PAIEMENT)}")
    await montrer(chat_id, "👑 <b>Forfaits et prix</b>\n\n" + "\n\n".join(lignes),
                  [*[[b(f"🛒 Commander {a['nom']}", f"n|{a['cle']}")] for a in etat["acces"] if not a["actif"]],
                   [{"text": "☎️ Contacter l'administrateur", "url": f"https://t.me/{comptes.CONTACT}"}], RETOUR], message_id)


async def ecran_paiements(chat_id: int, message_id: int | None = None) -> None:
    """Tout ce qui concerne l'argent, au même endroit."""
    await changer_mode(chat_id, "menu")
    qr = bool(await paiement.image_qr())
    lignes = [f"{SIGNES[c]} {NOMS[c]} : <b>{valeur_reglage('prix_' + c)}</b>" for c in comptes.A_VENDRE]
    await montrer(chat_id, "💰 <b>Prix et paiement</b>\n\n" + "\n".join(lignes)
                  + f"\n💱 Taux : <b>{valeur_reglage('taux')}</b>\n\n📱 NatCash : <b>{escape_html(valeur_reglage('natcash'))}</b>\n👤 Nom affiché : <b>{escape_html(valeur_reglage('natcash_nom'))}</b>"
                  f"\n🔳 QR code : <b>{'présent' if qr else 'absent'}</b>\n🔗 Meru : {escape_html(valeur_reglage('meru'))}\n"
                  + "".join(f"💳 {escape_html(m['nom'])} : {escape_html(m['valeur'])}\n" for m in comptes.REGLAGES["moyens"])
                  + f"📝 Note : {escape_html(valeur_reglage('paiement'))}\n\nTouche ce que tu veux changer.",
                  [[b("💳 Moyens de paiement (ajouter, modifier)", "m|moyens")],
                   [b("🔵 Prix Pro", "r|prix_pro"), b("👑 Prix Premium", "r|prix_premium")], [b("💎 Prix Kevin 6.0", "r|prix_kevin6"), b("💱 Taux du dollar", "r|taux")],
                   [b("📱 Numéro NatCash", "r|natcash"), b("👤 Nom NatCash", "r|natcash_nom")],
                   [b("🔳 Changer le QR code" if qr else "🔳 Ajouter le QR code", "m|qr"), b("🔗 Lien Meru", "r|meru")],
                   [b("📝 Note de paiement", "r|paiement"), *([b("🗑 Retirer le QR", "m|qr_non")] if qr else [])], RETOUR], message_id)


# ---------- ajouter au site : moyens de paiement, annonce, liens ----------
# Le brouillon en cours est gardé dans « mode », sous la forme « ajout:{json} » : il survit à un redémarrage.
MONNAIES = {"htg": "gourdes", "usd": "dollars"}
ETAPES = {
    "nom": "<b>1. Quel est le nom du moyen de paiement ?</b>\n\nExemple : MonCash, Binance, Zelle, Cash App",
    "valeur": "<b>3. Où le client doit-il envoyer l'argent ?</b>\n\nEnvoie le numéro, l'e-mail, l'adresse ou le lien de paiement (https://).\n\n"
              "⚠️ Les clients verront ce texte. N'envoie jamais un mot de passe, un code PIN, un numéro de carte ou une phrase secrète.",
    "note": "<b>4. Une précision pour le client ?</b>\n\nExemple : Nom affiché : Kevin P. Pour une cryptomonnaie, écris la monnaie et le réseau exacts, par exemple « USDT, réseau TRC20 » : sur un autre réseau, l'argent est perdu.",
}
CHAMPS_MOYEN = {"nom": "✏️ Nom", "valeur": "📮 Où envoyer l'argent", "note": "📝 Précision"}


async def garder_brouillon(chat_id: int, brouillon: dict) -> None:
    await changer_mode(chat_id, "ajout:" + json.dumps(brouillon, ensure_ascii=False))


def lire_brouillon(mode: str) -> dict:
    try:
        return json.loads(mode[6:]) if mode.startswith("ajout:") else {}
    except ValueError:
        return {}


async def ecran_ajouter(chat_id: int, message_id: int | None = None, note: str = "") -> None:
    await changer_mode(chat_id, "menu")
    r = comptes.REGLAGES
    await montrer(chat_id, f"{note}➕ <b>Que veux-tu ajouter au site ?</b>\n\n💳 Moyens de paiement : <b>{len(paiement.moyens())}</b> affichés\n"
                  f"📢 Annonce : {escape_html(r['annonce']) or 'aucune'}\n🔗 Liens dans le menu : <b>{len(r['liens'])}</b>\n\nTout apparaît sur le site dès que tu confirmes.",
                  [[b("💳 Un moyen de paiement", "m|moyens")], [b("📢 Une annonce", "r|annonce"), b("🔗 Un lien", "m|liens")],
                   [b("🐙 Connexion GitHub : " + ("active" if r["github_client"] else "à activer"), "r|github_client")], RETOUR], message_id)


async def ecran_moyens(chat_id: int, message_id: int | None = None, note: str = "") -> None:
    await changer_mode(chat_id, "menu")
    tous = paiement.moyens(True)
    await montrer(chat_id, f"{note}💳 <b>Moyens de paiement</b>\n\n" + "\n".join(f"{'🙈' if m['cache'] else '✅'} <b>{escape_html(m['nom'])}</b>, en {MONNAIES[m['monnaie']]}" for m in tous)
                  + "\n\n✅ affiché aux clients   🙈 caché\n\n<b>Veux-tu ajouter un autre moyen de paiement ?</b>",
                  [[b("➕ Oui, ajouter", "x|debut")], *[[b(f"{'🙈' if m['cache'] else '⚙️'} {m['nom']}", f"y|{m['cle']}|voir") for m in tous[i:i + 2]] for i in range(0, len(tous), 2)],
                   [b("⬅️ Prix et paiement", "m|paiements"), *RETOUR]], message_id)


async def ecran_etape(chat_id: int, brouillon: dict, message_id: int | None = None, erreur: str = "") -> None:
    """Pose la question suivante pour un nouveau moyen de paiement."""
    await garder_brouillon(chat_id, brouillon)
    etape, annuler = brouillon["etape"], [b("❌ Annuler", "m|moyens")]
    deja = f"💳 <b>{escape_html(brouillon['nom'])}</b>\n\n" if brouillon.get("nom") else "💳 <b>Nouveau moyen de paiement</b>\n\n"
    erreur = f"⚠️ {escape_html(erreur)}\n\n" if erreur else ""
    if etape == "monnaie":
        await montrer(chat_id, deja + "<b>2. Dans quelle monnaie le client paie-t-il ?</b>\n\nLe montant exact sera calculé tout seul.",
                      [[b("🇭🇹 Gourdes", "x|htg"), b("💵 Dollars", "x|usd")], annuler], message_id)
    elif etape == "fin":
        await montrer(chat_id, f"💳 <b>Voici ce que les clients verront</b>\n\nNom : <b>{escape_html(brouillon['nom'])}</b>\nMonnaie : <b>{MONNAIES[brouillon['monnaie']]}</b>\n"
                      f"À payer sur : <code>{escape_html(brouillon['valeur'])}</code>\nPrécision : {escape_html(brouillon['note']) or 'aucune'}\n\n⚠️ Relis bien chaque caractère : une erreur envoie l'argent ailleurs.",
                      [[b("✅ Ajouter au site", "x|ok"), b("🔁 Recommencer", "x|debut")], annuler], message_id)
    else:
        await montrer(chat_id, deja + erreur + ETAPES[etape], [*([[b("➡️ Rien à préciser", "x|passer")]] if etape == "note" else []), annuler], message_id)


async def bouton_ajout(chat_id: int, client: dict, valeur: str, message_id: int) -> dict | None:
    if valeur == "debut":
        await ecran_etape(chat_id, {"etape": "nom"}, message_id)
        return None
    d = lire_brouillon(client["mode"])
    attendu = {"htg": "monnaie", "usd": "monnaie", "passer": "note", "ok": "fin"}.get(valeur)
    if not attendu or d.get("etape") != attendu:
        return {"text": "Ce bouton n'est plus valable. Recommence depuis « 💳 Moyens de paiement ».", "show_alert": True}
    if valeur in MONNAIES:
        await ecran_etape(chat_id, {**d, "monnaie": valeur, "etape": "valeur"}, message_id)
    elif valeur == "passer":
        await ecran_etape(chat_id, {**d, "note": "", "etape": "fin"}, message_id)
    else:
        neuf = await paiement.ajouter(d["nom"], d["monnaie"], d["valeur"], d["note"])
        await ecran_moyen(chat_id, neuf["cle"], message_id, "✅ <b>C'est ajouté. Les clients le voient déjà sur le site.</b>\n\n")
        return {"text": "Ajouté au site."}
    return None


async def ecran_moyen(chat_id: int, cle: str, message_id: int | None = None, note: str = "") -> None:
    await changer_mode(chat_id, "menu")
    m = paiement.moyen(cle, True)
    if not m:
        return await ecran_moyens(chat_id, message_id)
    qr = bool(await paiement.image_qr(cle))
    if cle == "natcash":
        changer = [[b("📱 Numéro", "r|natcash"), b("👤 Nom affiché", "r|natcash_nom")]]
    elif cle == "meru":
        changer = [[b("🔗 Changer le lien", "r|meru")]]
    else:
        changer = [[b("✏️ Nom", f"y|{cle}|nom"), b("📮 Où envoyer", f"y|{cle}|valeur")],
                   [b("📝 Précision", f"y|{cle}|note"), b("💱 En " + MONNAIES["usd" if m["monnaie"] == "htg" else "htg"], f"y|{cle}|monnaie")]]
    code = [b("🔳 Changer le QR code" if qr else "🔳 Ajouter un QR code", f"y|{cle}|qr"), *([b("🗑 Retirer le QR", f"y|{cle}|qr_non")] if qr else [])]
    fin = [b("👁 Montrer aux clients" if m["cache"] else "🙈 Cacher aux clients", f"y|{cle}|cacher"), *([b("🗑 Supprimer", f"y|{cle}|suppr")] if cle.startswith("x") else [])]
    await montrer(chat_id, f"{note}💳 <b>{escape_html(m['nom'])}</b>\n\nMonnaie : <b>{MONNAIES[m['monnaie']]}</b>\nÀ payer sur : <code>{escape_html(m['valeur'])}</code>\n"
                  f"Précision : {escape_html(m['note']) or 'aucune'}\nQR code : {'présent' if qr else 'absent'}\nÉtat : {'🙈 caché' if m['cache'] else '✅ affiché aux clients'}",
                  [*changer, code, fin, [b("⬅️ Moyens de paiement", "m|moyens"), *RETOUR]], message_id)


async def bouton_moyen(chat_id: int, cle: str, action: str, message_id: int) -> dict | None:
    m = paiement.moyen(cle, True)
    if not m:
        await ecran_moyens(chat_id, message_id)
        return {"text": "Ce moyen de paiement n'existe plus."}
    ajoute = cle.startswith("x")
    if action == "qr":
        await garder_brouillon(chat_id, {"etape": "qr", "cle": cle})
        await montrer(chat_id, f"🔳 <b>QR code {escape_html(m['nom'])}</b>\n\nEnvoie ici la photo ou la capture du QR code. Les clients qui choisissent {escape_html(m['nom'])} la verront.",
                      [[b("❌ Annuler", f"y|{cle}|voir")]], message_id)
        return None
    if action in CHAMPS_MOYEN and ajoute:
        await garder_brouillon(chat_id, {"etape": "champ", "cle": cle, "champ": action})
        await montrer(chat_id, f"{CHAMPS_MOYEN[action]} · <b>{escape_html(m['nom'])}</b>\n\nActuel : {escape_html(m[action]) or 'aucun'}\n\nEnvoie le nouveau texte."
                      + (" 0 = rien." if action == "note" else ""), [[b("❌ Annuler", f"y|{cle}|voir")]], message_id)
        return None
    if action == "suppr" and ajoute:
        await montrer(chat_id, f"🗑 Supprimer <b>{escape_html(m['nom'])}</b> du site ?", [[b("✅ Supprimer", f"y|{cle}|suppr_ok"), b("❌ Annuler", f"y|{cle}|voir")]], message_id)
        return None
    if action == "suppr_ok" and ajoute:
        await paiement.supprimer(cle)
        await ecran_moyens(chat_id, message_id, "🗑 Supprimé.\n\n")
        return {"text": "Supprimé."}
    if action == "cacher":
        await paiement.cacher(cle)
    elif action == "qr_non":
        await paiement.garder_qr(None, cle)
    elif action == "monnaie" and ajoute:
        await paiement.changer(cle, "monnaie", "usd" if m["monnaie"] == "htg" else "htg")
    await ecran_moyen(chat_id, cle, message_id)
    return None


async def ecran_liens(chat_id: int, message_id: int | None = None, note: str = "") -> None:
    await changer_mode(chat_id, "menu")
    liens = comptes.REGLAGES["liens"]
    await montrer(chat_id, f"{note}🔗 <b>Liens dans le menu du site</b>\n\n" + ("\n".join(f"{i + 1}. <b>{escape_html(x['nom'])}</b>\n{escape_html(x['url'])}" for i, x in enumerate(liens)) or "Aucun lien pour le moment.")
                  + "\n\nExemple : ta chaîne WhatsApp ou ta page Facebook.",
                  [*([[b("➕ Ajouter un lien", "l|debut")]] if len(liens) < 5 else []), *[[b(f"🗑 Retirer {x['nom']}", f"l|suppr|{i}|{hashlib.sha256(x['url'].encode()).hexdigest()[:8]}")] for i, x in enumerate(liens)],
                   [b("⬅️ Ajouter", "m|ajouter"), *RETOUR]], message_id)


async def bouton_lien(chat_id: int, morceaux: list[str], message_id: int) -> None:
    liens = comptes.REGLAGES["liens"]
    if morceaux[1] == "suppr":
        i = int(morceaux[2])
        if i < len(liens) and hashlib.sha256(liens[i]["url"].encode()).hexdigest()[:8] == morceaux[3]:
            await comptes.garder_reglage("liens", liens[:i] + liens[i + 1:])
        await ecran_liens(chat_id, message_id)
        return
    await garder_brouillon(chat_id, {"etape": "lien_nom"})
    await montrer(chat_id, "🔗 <b>Nouveau lien</b>\n\nQuel texte afficher dans le menu ? Exemple : Chaîne WhatsApp", [[b("❌ Annuler", "m|liens")]], message_id)


async def recevoir_ajout(chat_id: int, message: dict, texte: str, d: dict) -> None:
    """Réponse écrite (ou photo) de l'administrateur pendant un ajout."""
    lancer(tg_api("deleteMessage", chat_id=chat_id, message_id=message["message_id"]))
    ecran = (await comptes.sql("SELECT ecran FROM dk_telegram WHERE chat = %s", chat_id))[0]["ecran"]
    etape = d.get("etape")
    if etape == "qr":
        if not message.get("photo"):
            raise comptes.Refus(400, "Envoie le QR code en photo, pas en fichier.")
        await paiement.garder_qr(await telecharger(message["photo"][-1]["file_id"]), d["cle"])
        await ecran_moyen(chat_id, d["cle"], ecran, "✅ QR code enregistré.\n\n")
    elif etape in ("lien_nom", "lien_url"):
        if etape == "lien_nom" and 2 <= len(texte) <= 30:
            await garder_brouillon(chat_id, {"etape": "lien_url", "nom": texte})
            await montrer(chat_id, f"🔗 <b>{escape_html(texte)}</b>\n\nEnvoie maintenant l'adresse complète, avec https://", [[b("❌ Annuler", "m|liens")]], ecran)
        elif etape == "lien_url" and len(texte) <= 200 and re.fullmatch(r"https://[\w.-]+\.[a-z]{2,}([/?#][^\s<>\"']*)?", texte):
            await comptes.garder_reglage("liens", [*comptes.REGLAGES["liens"], {"nom": d["nom"], "url": texte}][:5])
            await ecran_liens(chat_id, ecran, "✅ Lien ajouté au menu du site.\n\n")
        else:
            await montrer(chat_id, "⚠️ " + ("Écris un nom de 2 à 30 caractères." if etape == "lien_nom" else "Écris l'adresse complète. Exemple : https://whatsapp.com/channel/…"), [[b("❌ Annuler", "m|liens")]], ecran)
    elif etape == "champ":
        try:
            await paiement.changer(d["cle"], d["champ"], "" if d["champ"] == "note" and texte == "0" else texte)
        except comptes.Refus as e:
            await montrer(chat_id, f"⚠️ {escape_html(e.message)}\n\nRenvoie le texte.", [[b("❌ Annuler", f"y|{d['cle']}|voir")]], ecran)
            return
        await ecran_moyen(chat_id, d["cle"], ecran, "✅ Enregistré. Le site est à jour.\n\n")
    elif etape in ETAPES and texte:
        try:
            texte = paiement.controler(etape, texte)
            if etape == "nom" and any(m["nom"].lower() == texte.lower() for m in paiement.moyens(True)):
                raise comptes.Refus(400, f"{texte} existe déjà. Annule, puis touche son nom pour le modifier.")
        except comptes.Refus as e:
            await ecran_etape(chat_id, d, ecran, e.message)
            return
        await ecran_etape(chat_id, {**d, etape: texte, "etape": {"nom": "monnaie", "valeur": "note", "note": "fin"}[etape]}, ecran)
    else:
        await ecran_etape(chat_id, d, ecran) if etape in ("monnaie", "fin") else await ecran_moyens(chat_id, ecran)


async def ecran_energie(chat_id: int, message_id: int | None = None) -> None:
    await changer_mode(chat_id, "menu")
    await montrer(chat_id, "⚡ <b>Énergie</b>\n\n" + "\n".join(f"{SIGNES[c]} {NOMS[c]} : <b>{valeur_reglage('energie_' + c)}</b>" for c in ("gratuit", *comptes.A_VENDRE))
                  + f"\n\n🕒 Recharges : <b>{valeur_reglage('heures')}</b>\nProchaine : <b>{acces.texte_heure(acces.prochaine_recharge())}</b>, heure d'Haïti",
                  [[b("⚪️ Gratuit", "r|energie_gratuit"), b("🔵 Dark Pro", "r|energie_pro")], [b("👑 Dark Premium", "r|energie_premium"), b("💎 Kevin 6.0", "r|energie_kevin6")],
                   [b("🕒 Heures de recharge", "r|heures")], RETOUR], message_id)


async def ecran_tester(chat_id: int, message_id: int | None = None) -> None:
    """Essaie chaque clé pour de vrai. Seuls les noms sont montrés, jamais les valeurs."""
    await montrer(chat_id, "🧪 <b>Test des IA</b>\n\nJe pose une petite question à chacune. Cela prend jusqu'à 30 secondes…", [RETOUR], message_id)
    lignes = [f"{'✅' if r['ok'] else '⚪️' if r['ok'] is None else '❌'} <b>{r['cle']}</b>\n{escape_html(r['detail'])}" for r in await _tester()]
    await montrer(chat_id, "🧪 <b>Test des IA</b>\n\n" + "\n\n".join(lignes) + "\n\n✅ marche   ❌ en panne   ⚪️ clé absente", [[b("🔄 Refaire", "m|tester")], RETOUR], message_id)


async def ecran_balai(chat_id: int, message_id: int | None = None) -> None:
    await montrer(chat_id, "🧹 <b>Balai</b>\n\nVoulez-vous vraiment effacer <b>tout l'historique</b> de cette discussion ?\n\n"
                  "⚠️ Les messages, les annonces et la mémoire de l'IA seront effacés. Les demandes restent dans « 🧾 Demandes ». "
                  "Telegram refuse d'effacer les messages de plus de 48 heures.",
                  [[b("✅ Confirmer", "m|balayer"), b("❌ Annuler", "m|menu")]], message_id)


async def balayer(chat_id: int, client: dict, message_id: int) -> None:
    """Efface tout ce que Telegram permet, puis transforme l'écran de confirmation en menu."""
    traces = (await comptes.sql("SELECT traces FROM dk_telegram WHERE chat = %s", chat_id))[0]["traces"]
    # Les numéros des messages se suivent : on balaie aussi les 300 précédents, retenus ou non
    vieux = sorted({*traces, *range(max(1, message_id - 300), message_id)} - {message_id}, reverse=True)
    for i in range(0, len(vieux), 100):
        if not (await tg_api("deleteMessages", chat_id=chat_id, message_ids=vieux[i:i + 100])).get("ok"):
            for un in [x for x in vieux[i:i + 100] if x in traces][:40]:  # un message trop ancien bloque l'envoi groupé
                await tg_api("deleteMessage", chat_id=chat_id, message_id=un)
    await comptes.sql("UPDATE dk_telegram SET traces = ARRAY[%s::bigint] WHERE chat = %s", message_id, chat_id)
    historiques.pop(chat_id, None)
    taches_ia.pop(chat_id, None)
    await fermer_clavier(chat_id)
    await ecran_menu(chat_id, client, message_id, "✨ Discussion nettoyée.\n\n")


async def fermer_clavier(chat_id: int) -> None:
    """Telegram retire le clavier de l'IA seulement avec un message : on l'envoie, puis on l'efface."""
    res = await tg_api("sendMessage", True, chat_id=chat_id, text="Retour au menu", reply_markup={"remove_keyboard": True}, disable_notification=True)
    if res.get("ok"):
        await tg_api("deleteMessage", chat_id=chat_id, message_id=res["result"]["message_id"])


async def ecran_compte(chat_id: int, client: dict, message_id: int | None = None) -> None:
    reste = "\n" + jauge(acces.energie(client))
    await montrer(chat_id, f"👤 <b>{escape_html(client['nom'])}</b>\n📱 {comptes.numero_lisible(client['numero'])}\n{SIGNES[client['forfait']]} Forfait : <b>{NOMS[client['forfait']]}</b>{reste}\n\n"
                  "Tu as déjà un compte sur le site ? Relie-le en écrivant :\n<code>/connexion NUMÉRO CODE</code>",
                  [[b("👑 Forfaits et prix", "m|forfaits")], RETOUR], message_id)


def retour_reglage(cle: str) -> list:
    return [b("⬅️ Prix et paiement", "m|paiements")] if cle in DANS_PAIEMENT else [b("⬅️ Énergie", "m|energie")] if cle in DANS_ENERGIE else [b("⬅️ Ajouter", "m|ajouter")] if cle in DANS_AJOUTS else []


async def ecran_reglage(chat_id: int, cle: str, message_id: int | None = None, propose=None) -> None:
    """Étape 1 : choisir la nouvelle valeur. Rien n'est enregistré ici."""
    await changer_mode(chat_id, "regler:" + cle)
    titre, consigne = REGLABLES[cle]
    boutons, nouveau = [], ""
    if cle in PAS:
        base = (comptes.REGLAGES[cle] or 0) if propose is None else propose
        boutons = [[b(f"➖ {PAS[cle]}", f"p|{cle}|{chiffre(max(0, base - PAS[cle]))}"), b(f"➕ {PAS[cle]}", f"p|{cle}|{chiffre(base + PAS[cle])}")]]
        if propose is not None:
            nouveau = f"\nNouveau : <b>{escape_html(valeur_reglage(cle, propose))}</b>"
            boutons.append([b("➡️ Continuer", f"q|{cle}|{chiffre(propose)}")])
    await montrer(chat_id, f"<b>{titre}</b>\n\nActuel : <b>{escape_html(valeur_reglage(cle))}</b>{nouveau}\n\n{consigne}", [*boutons, [*retour_reglage(cle), *RETOUR]], message_id)


async def ecran_confirmer(chat_id: int, cle: str, texte: str, message_id: int | None = None) -> None:
    """Étape 2 : montrer l'ancienne et la nouvelle valeur, et demander la confirmation."""
    nouveau = comptes.controler_reglage(cle, texte)
    await changer_mode(chat_id, f"confirmer:{cle}:{nouveau}")
    question = {"prix": "Voulez-vous vraiment appliquer ce nouveau prix ?", "energie": "Voulez-vous vraiment appliquer cette nouvelle limite ?"}.get(
        cle.split("_")[0], "Voulez-vous vraiment appliquer ce changement ?")
    await montrer(chat_id, f"<b>{REGLABLES[cle][0]}</b>\n\nActuel : {escape_html(valeur_reglage(cle))}\nNouveau : <b>{escape_html(valeur_reglage(cle, nouveau))}</b>\n\n⚠️ {question}",
                  [[b("✅ Confirmer", f"v|{cle}"), b("❌ Annuler", f"r|{cle}")], RETOUR], message_id)


async def ecran_enregistre(chat_id: int, cle: str, message_id: int | None = None) -> None:
    """Étape 3 : le changement est fait."""
    await changer_mode(chat_id, "menu")
    await montrer(chat_id, f"✅ <b>{REGLABLES[cle][0]}</b>\n\nEnregistré : <b>{escape_html(valeur_reglage(cle))}</b>\nLe site et le bot sont à jour.",
                  [[*retour_reglage(cle), *RETOUR]], message_id)


# ---------- demandes venues du site ----------
def fiche_demande(demande: dict, client: dict) -> str:
    """Fiche toujours présentée de la même façon, jamais le texte brut du client collé tel quel."""
    numero = ("+" + demande["numero"]) if demande["numero"] else "non donné"
    lien = f"\n<a href=\"tg://user?id={client['numero'][2:]}\">Ouvrir son profil Telegram</a>" if client["numero"].startswith("tg") else ""
    prix = comptes.PRIX.get(demande["objet"], "")
    message = "\n".join([" ".join(x.split()) for x in demande["message"].splitlines() if x.strip()][:8])
    return (f"🧾 <b>Demande n° {demande['id']}</b> · {acces.STATUTS[demande['statut']]}\n\n"
            f"👤 Nom : <b>{escape_html(client['nom'])}</b>\n📱 Numéro : <code>{numero}</code>{lien}\n"
            f"🛒 Demande : <b>{acces.OBJETS[demande['objet']]}</b>{f' ({prix})' if prix else ''}\n{SIGNES[client['forfait']]} Forfait actuel : {NOMS[client['forfait']]}\n"
            + (f"\n<blockquote>{escape_html(message)}</blockquote>\n" if message else "")
            + (f"\n💬 Réponse envoyée : {escape_html(demande['reponse'])}\n" if demande["reponse"] else "")
            + f"\n🕒 {acces.heure_paris(demande['cree'])}, heure de Paris")


def _repondre(demande: dict) -> list:
    return [[b("💬 Répondre", f"k|{demande['id']}|rep"), *([{"text": "📱 WhatsApp", "url": f"https://wa.me/{demande['numero']}"}] if demande["numero"] else [])]]


def boutons_demande(demande: dict) -> list:
    ident, boutons = demande["id"], []
    if demande["statut"] == "attente":
        if demande["objet"] in comptes.A_VENDRE:  # l'administrateur choisit ce qu'il ouvre ; ✅ = ce que le client a commandé
            choix = [b(("✅ " if c == demande["objet"] else SIGNES[c] + " ") + NOMS[c], f"k|{ident}|oui:{c}") for c in comptes.A_VENDRE]
            boutons = [choix[:2], [choix[2], b("❌ Refuser", f"k|{ident}|non")]]
            return [*boutons, *_repondre(demande)]
        accepter = "✅ Marquer comme lu" if demande["objet"] == "message" else f"✅ Valider {acces.OBJETS[demande['objet']]}"
        boutons = [[b(accepter, f"k|{ident}|oui"), *([] if demande["objet"] == "message" else [b("❌ Refuser", f"k|{ident}|non")])]]
    return [*boutons, *_repondre(demande)]


async def annoncer_demande(demande: dict, client: dict, image: bytes | None) -> int:
    """Envoie la fiche, avec l'image si elle existe, à chaque administrateur. Renvoie combien l'ont reçue."""
    recu, texte, clavier = 0, fiche_demande(demande, client), {"inline_keyboard": boutons_demande(demande)}
    for chat in await chats_admin():
        if image:
            try:
                res = (await reseau().post(f"{API}/sendPhoto", timeout=60, files={"photo": ("demande.jpg", image, "image/jpeg")},
                                           data={"chat_id": str(chat), "caption": texte, "parse_mode": "HTML", "reply_markup": json.dumps(clavier)})).json()
                tracer(chat, (res.get("result") or {}).get("message_id"))
            except (httpx.HTTPError, ValueError):
                res = {"ok": False}
        else:
            res = await tg_api("sendMessage", chat_id=chat, text=texte, parse_mode="HTML", reply_markup=clavier)
        recu += bool(res.get("ok"))
    return recu


async def modifier_fiche(chat_id: int, message: dict, texte: str, boutons: list) -> None:
    """Une fiche avec image se modifie par sa légende."""
    photo = bool(message.get("photo"))
    await tg_api("editMessageCaption" if photo else "editMessageText", chat_id=chat_id, message_id=message["message_id"],
                 parse_mode="HTML", reply_markup={"inline_keyboard": boutons}, **{"caption" if photo else "text": texte})


async def ecran_demandes(chat_id: int, message_id: int | None = None) -> None:
    demandes = await acces.demandes_en_attente()
    await montrer(chat_id, f"🧾 <b>Demandes en attente</b> : {len(demandes)}" + ("" if demandes else "\n\nAucune pour le moment."),
                  [*[[b(f"n° {d['id']} · {d['nom']} · {acces.OBJETS[d['objet']]}", f"k|{d['id']}|voir")] for d in demandes], RETOUR], message_id)


async def traiter_demande(chat_id: int, message: dict, ident: int, action: str) -> dict | None:
    trouve = await acces.lire_demande(ident)
    if not trouve:
        return {"text": "Cette demande n'existe plus.", "show_alert": True}
    demande, client = trouve
    est_ecran = (await comptes.sql("SELECT ecran FROM dk_telegram WHERE chat = %s", chat_id))[0]["ecran"] == message["message_id"]
    retour = [RETOUR] if est_ecran else []
    action, _, forfait = action.partition(":")
    forfait = forfait if forfait in comptes.A_VENDRE and demande["objet"] in comptes.A_VENDRE else ""
    if action in ("oui", "non") and demande["statut"] == "attente":
        if demande["objet"] == "message":
            action = "ok"
        else:
            voulu = forfait or demande["objet"]
            argent = f"Vérifie d'abord dans ton compte que l'argent est bien arrivé : {paiement.attendu(voulu)}.\n" if voulu in comptes.A_VENDRE else ""
            question = (f"{argent}Voulez-vous vraiment activer {acces.OBJETS[voulu]} pour {escape_html(client['nom'])} ?" if action == "oui"
                        else f"Voulez-vous vraiment refuser la demande de {escape_html(client['nom'])} ?")
            await modifier_fiche(chat_id, message, f"{fiche_demande(demande, client)}\n\n⚠️ <b>{question}</b>",
                                 [[b("✅ Argent reçu, activer" if argent and action == "oui" else "✅ Confirmer", f"k|{ident}|{'ok:' + forfait if action == 'oui' else 'ko'}"), b("❌ Annuler", f"k|{ident}|voir")]])
            return None
    if action in ("ok", "ko"):
        fait = await acces.decider(demande, action == "ok", forfait)
        demande, client = await acces.lire_demande(ident)
        if est_ecran:
            await ecran_demandes(chat_id, message["message_id"])
        else:  # la fiche confirme, puis s'efface toute seule ; la demande reste dans la base
            resultat = {"acceptee": f"✅ {acces.OBJETS[demande['objet']]} activé", "refusee": "❌ Demande refusée", "lue": "✅ Message lu"}.get(demande["statut"], "")
            await modifier_fiche(chat_id, message, f"{resultat} : <b>{escape_html(client['nom'])}</b>, {comptes.numero_lisible(client['numero'])}", [])
            lancer(effacer_apres(chat_id, message["message_id"]))
        if not fait:
            return {"text": "Cette demande était déjà traitée."}
        if demande["objet"] != "message":
            lancer(prevenir_client(client["id"], demande["objet"]) if action == "ok" else
                   ecrire_au_client(client["id"], f"❌ Ta demande n° {ident} ({acces.OBJETS[demande['objet']]}) a été refusée. {texte_support()}"))
        return {"text": acces.STATUTS[demande["statut"]]}
    if action == "rep":
        await changer_mode(chat_id, f"repondre:{ident}")
        await montrer(chat_id, f"💬 <b>Répondre à {escape_html(client['nom'])}</b>\n\nÉcris ta réponse. Elle s'affichera sur le site dans « Accès acheté », et sur Telegram si son compte y est relié.",
                      [[b("❌ Annuler", "m|menu")]])
        return None
    await modifier_fiche(chat_id, message, fiche_demande(demande, client), [*boutons_demande(demande), *retour])
    return None


async def ecrire_au_client(ident: int, texte: str) -> int:
    lignes = await comptes.sql("SELECT chat FROM dk_telegram WHERE client = %s", ident)
    return sum([bool((await dire(ligne["chat"], texte)).get("ok")) for ligne in lignes])


async def commander(chat_id: int, client: dict, objet: str, message_id: int, confirme: bool) -> dict | None:
    """Commande faite dans le bot : on confirme, puis la même fiche part à l'administrateur."""
    if objet not in (*comptes.A_VENDRE, "dictee"):
        return None
    if objet in comptes.A_VENDRE:
        if not paiement.montant(objet)[0]:
            return {"text": f"{NOMS[objet]} n'a pas encore de prix. " + texte_support(), "show_alert": True}
        payer = mini_app("🛒 Payer et envoyer la preuve", f"/?ouvrir=commande&forfait={objet}")
        if payer:  # montants, numéro, QR code et preuve : tout est dans la même page que sur le site
            await montrer(chat_id, f"🛒 <b>Commander {NOMS[objet]}</b>\n\n💲 Montant exact : <b>{paiement.attendu(objet)}</b>\n"
                          + "".join(f"💳 {escape_html(m['nom'])} : <code>{escape_html(m['valeur'])}</code>\n" + (f"      {escape_html(m['note'])}\n" if m["note"] else "") for m in paiement.moyens())
                          + "\nTouche le bouton pour payer, puis envoyer ta capture. Ton accès s'ouvre après vérification.",
                          [*payer, [b("⬅️ Forfaits", "m|forfaits"), *RETOUR]], message_id)
            return None
    if not confirme:
        await montrer(chat_id, f"🛒 <b>Commander {acces.OBJETS[objet]}</b>\n\n💲 Prix : <b>{comptes.PRIX[objet] or 'sur demande'}</b>"
                      + (f"\n💳 Paiement : {escape_html(comptes.PAIEMENT)}" if comptes.PAIEMENT else "")
                      + "\n\nEnvoyer la demande à l'administrateur ? Il recevra ton nom et ton numéro.",
                      [[b("✅ Confirmer", f"n|{objet}|ok"), b("❌ Annuler", "m|forfaits")], RETOUR], message_id)
        return None
    if comptes.depasse(f"demande:{client['id']}", 6, 3600):
        raise comptes.Refus(429, "Tu as déjà envoyé plusieurs demandes. Réessaie dans une heure.")
    demande = await acces.creer_demande(client, objet, "")
    if not await annoncer_demande(demande, client, None):
        await comptes.sql("DELETE FROM dk_commandes WHERE id = %s", demande["id"])
        raise comptes.Refus(503, "L'administrateur n'est pas connecté au bot. " + texte_support())
    await ecran_menu(chat_id, client, message_id, f"✅ Demande n° {demande['id']} envoyée.\n\n")
    return None


async def ecran_clients(chat_id: int, message_id: int | None = None) -> None:
    await changer_mode(chat_id, "menu")
    d = await comptes.liste_clients("")
    boutons = [[b(f"{'⏸' if c['suspendu'] else SIGNES[c['forfait']]} {c['nom']}, {comptes.numero_lisible(c['numero'])}", f"c|{c['id']}")] for c in d["clients"][:12]]
    await montrer(chat_id, f"👥 <b>Clients</b> : {d['total']}, dont {d['payants']} payants\n\n⚪️ Gratuit   🔵 Pro   👑 Premium   💎 Kevin 6.0   ⏸ En pause\n"
                  "Touche un nom pour tout régler. Les 12 plus récents sont ici, les autres dans la mini-app.",
                  [*boutons, *mini_app("🔎 Chercher dans la mini-app", "/?ouvrir=admin"), RETOUR], message_id)


async def lire_client(ident: int) -> dict:
    lignes = await comptes.sql("SELECT * FROM dk_clients WHERE id = %s", ident)
    if not lignes:
        raise comptes.Refus(404, "Ce client n'existe plus.")
    return lignes[0]


async def ecran_client(chat_id: int, ident: int, message_id: int, note: str = "") -> None:
    await changer_mode(chat_id, "menu")
    c = await lire_client(ident)
    boutons = []
    if c["forfait"] != "admin":
        choix = [b(("✅ " if c["forfait"] == f else "") + f"{SIGNES[f]} {NOMS[f]}", f"a|{ident}|{f}") for f in ("gratuit", *comptes.A_VENDRE)]
        boutons = [choix[:2], choix[2:],
                   [b("⚡ Recharger l'énergie", f"a|{ident}|recharge")],
                   [b("▶️ Réactiver" if c["suspendu"] else "⏸ Mettre en pause", f"a|{ident}|suspendu"), b("🔌 Déconnecter", f"a|{ident}|deconnecter")],
                   [b(("✅ " if c["dictee"] else "") + "🎙 Dictée", f"a|{ident}|dictee")]]
        if not c["numero"].startswith("tg"):
            boutons[-1].append(b("🔑 Nouveau code", f"a|{ident}|code"))
            boutons.append([{"text": "💬 WhatsApp", "url": f"https://wa.me/{c['numero']}"}])
    essais = "\n" + jauge(acces.energie(c))
    await montrer(chat_id, f"👤 <b>{escape_html(c['nom'])}</b>\n📱 {comptes.numero_lisible(c['numero'])}\n{SIGNES[c['forfait']]} Forfait : <b>{NOMS[c['forfait']]}</b>{' (⏸ en pause)' if c['suspendu'] else ''}"
                  f"{essais}{note}", [*boutons, [b("👥 Tous les clients", "m|clients"), *RETOUR]], message_id)


QUESTIONS = {
    "gratuit": "remettre {nom} en gratuit ?",
    "pro": "activer 🔵 Dark Pro pour {nom} ?",
    "premium": "activer 👑 Dark Premium pour {nom} ?",
    "kevin6": "activer 💎 Kevin 6.0 pour {nom} ?",
    "recharge": "remplir l'énergie de {nom} tout de suite ?",
    "deconnecter": "déconnecter {nom} ? Il devra se reconnecter. Pour le bloquer, utilise plutôt « ⏸ Mettre en pause »",
    "refuse": "refuser {nom} ? Son compte sera bloqué",
}


def question_client(c: dict, action: str) -> str:
    nom = f"<b>{escape_html(c['nom'])}</b> ({comptes.numero_lisible(c['numero'])})"
    return "⚠️ Voulez-vous vraiment " + QUESTIONS[action].format(nom=nom)


async def ecran_verifier(chat_id: int, ident: int, action: str, message_id: int | None) -> None:
    await changer_mode(chat_id, "menu")
    await montrer(chat_id, question_client(await lire_client(ident), action),
                  [[b("✅ Confirmer", f"a|{ident}|{action}|ok"), b("❌ Annuler", f"c|{ident}")]], message_id)


async def appliquer(ident: int, action: str) -> str:
    """Fait le changement, prévient le client, et renvoie la phrase à afficher."""
    nom = escape_html((await lire_client(ident))["nom"])
    if action == "recharge":
        await comptes.modifier_client(ident, action, "")
        lancer(ecrire_au_client(ident, "⚡ L'administrateur a rempli ton énergie. Ne la gaspille pas."))
        return f"⚡ Énergie de {nom} remplie."
    if action == "deconnecter":
        await deconnecter_client(ident)
        return f"🔌 {nom} est déconnecté."
    if action == "refuse":
        await comptes.modifier_client(ident, action, "")
        return f"❌ {nom} est refusé."
    await comptes.modifier_client(ident, "forfait", action)
    if action != "gratuit":
        lancer(prevenir_client(ident, action))
    return f"✅ {NOMS[action]} activé pour {nom}."


async def deconnecter_client(ident: int) -> None:
    """Ferme ses pages ouvertes du site et détache ses discussions Telegram de ce compte."""
    await comptes.modifier_client(ident, "deconnecter", "")
    await preparer_table()
    c = await lire_client(ident)
    for ligne in await comptes.sql("UPDATE dk_telegram SET client = NULL, mode = 'menu', utilises = %s, forfait = 'gratuit' WHERE client = %s RETURNING chat", c["utilises"], ident):
        historiques.pop(ligne["chat"], None)
        taches_ia.pop(ligne["chat"], None)
        lancer(fermer_clavier(ligne["chat"]))
        lancer(dire(ligne["chat"], "🔌 L'administrateur t'a déconnecté. Envoie /start pour revenir."))


async def ouvrir_ia(chat_id: int, client: dict, tache: str = "") -> None:
    await changer_mode(chat_id, "ia")
    taches_ia.pop(chat_id, None)
    if tache:
        taches_ia[chat_id] = tache
        historiques.pop(chat_id, None)
        await dire(chat_id, "🖼 Envoie l'image à transformer en prompt.", CLAVIER_IA)
        return
    await dire(chat_id, f"🤖 {nom_ia()} IA est là, {client['nom']}. Pose ta question. La bonne, de préférence.\n📷 Photos et 🎙 messages vocaux acceptés.\n\nPour sortir, touche « {MENU} ».", CLAVIER_IA)


async def prevenir_client(ident: int, forfait: str) -> None:
    for ligne in await comptes.sql("SELECT chat FROM dk_telegram WHERE client = %s", ident):
        await dire(ligne["chat"], f"{SIGNES[forfait]} L'administrateur a activé ton accès : {NOMS[forfait]}. Essaie de le mériter.")


# ---------- boutons ----------
async def bouton(appui: dict) -> None:
    message = appui.get("message") or {}
    chat_id, message_id = message.get("chat", {}).get("id"), message.get("message_id")
    if not chat_id:
        return
    reponse = {}
    try:
        reponse = await _bouton(chat_id, message_id, message, appui.get("from", {}).get("first_name", ""), appui.get("data", "").split("|")) or {}
    except comptes.Refus as e:
        reponse = {"text": e.message[:200], "show_alert": True}
    except Exception:
        log.exception("Erreur sur un bouton")
        reponse = {"text": "Une erreur est survenue. Réessaie.", "show_alert": True}
    await tg_api("answerCallbackQuery", callback_query_id=appui["id"], **reponse)


async def _bouton(chat_id: int, message_id: int, message: dict, nom: str, morceaux: list[str]) -> dict | None:
    client = await client_telegram(chat_id, nom)
    genre, valeur = morceaux[0], morceaux[1] if len(morceaux) > 1 else ""
    if genre == "m" and valeur in ("ia", "prompt", "client", "menu", "forfaits", "compte", "mdp", "balai", "balayer"):
        if valeur == "ia":
            await ouvrir_ia(chat_id, client)
        elif valeur == "prompt":
            await ouvrir_ia(chat_id, client, "prompt_image")
        elif valeur == "balai":
            await ecran_balai(chat_id, message_id)
        elif valeur == "balayer":
            await balayer(chat_id, client, message_id)
        elif valeur in ("client", "menu"):
            await ecran_menu(chat_id, client, message_id)
        elif valeur == "forfaits":
            await ecran_forfaits(chat_id, client, message_id)
        elif valeur == "compte":
            await ecran_compte(chat_id, client, message_id)
        else:
            await ecran_mot_de_passe(chat_id, message_id)
        return None
    if genre == "n":
        return await commander(chat_id, client, valeur, message_id, morceaux[-1] == "ok")
    if not client["admin"]:
        return {"text": "Réservé à l'administrateur."}

    if genre == "m" and valeur == "clients":
        await ecran_clients(chat_id, message_id)
    elif genre == "m" and valeur == "quitter":
        await quitter_admin(chat_id, client, message_id)
    elif genre == "r" and valeur in REGLABLES:
        await ecran_reglage(chat_id, valeur, message_id)
    elif genre == "m" and valeur == "demandes":
        await ecran_demandes(chat_id, message_id)
    elif (genre == "m" and valeur == "paiements") or genre == "f":  # « f » : bouton d'un ancien menu
        await ecran_paiements(chat_id, message_id)
    elif genre == "m" and valeur == "energie":
        await ecran_energie(chat_id, message_id)
    elif genre == "m" and valeur == "qr":
        await bouton_moyen(chat_id, "natcash", "qr", message_id)
    elif genre == "m" and valeur == "actualiser":
        await comptes.garder_reglage("actualise", int(comptes.REGLAGES["actualise"]) + 1)
        await ecran_menu(chat_id, client, message_id, f"✅ <b>Actualisation demandée à {acces.heure_paris(forme='%H:%M')}</b>\nLe site et l'APK se rechargent tout seuls : en moins d'une minute s'ils sont "
                         "ouverts, sinon à la prochaine ouverture. Une réponse ou un message en cours n'est jamais coupé.\n\n")
    elif genre == "m" and valeur == "ajouter":
        await ecran_ajouter(chat_id, message_id)
    elif genre == "m" and valeur == "moyens":
        await ecran_moyens(chat_id, message_id)
    elif genre == "m" and valeur == "liens":
        await ecran_liens(chat_id, message_id)
    elif genre == "x":
        return await bouton_ajout(chat_id, client, valeur, message_id)
    elif genre == "y" and len(morceaux) == 3:
        return await bouton_moyen(chat_id, valeur, morceaux[2], message_id)
    elif genre == "l" and len(morceaux) in (2, 4):
        await bouton_lien(chat_id, morceaux, message_id)
    elif genre == "m" and valeur == "qr_non":
        await paiement.garder_qr(None)
        await ecran_paiements(chat_id, message_id)
    elif genre == "m" and valeur == "tester":
        if comptes.depasse("tester", 6, 600):
            return {"text": "Tu viens de tester plusieurs fois. Attends dix minutes : chaque test utilise un peu de quota.", "show_alert": True}
        lancer(ecran_tester(chat_id, message_id))
    elif genre == "p" and valeur in PAS:
        if morceaux[2] in ("+", "-"):  # bouton d'un ancien écran : on repart de la valeur actuelle
            await ecran_reglage(chat_id, valeur, message_id)
        else:
            await ecran_reglage(chat_id, valeur, message_id, comptes.controler_reglage(valeur, morceaux[2]))
    elif genre == "q" and valeur in REGLABLES:
        await ecran_confirmer(chat_id, valeur, morceaux[2], message_id)
    elif genre == "v" and valeur in REGLABLES:
        if not client["mode"].startswith(f"confirmer:{valeur}:"):
            return {"text": "Cette confirmation n'est plus valable. Recommence depuis le menu.", "show_alert": True}
        await comptes.modifier_reglage(valeur, client["mode"].split(":", 2)[2])
        await ecran_enregistre(chat_id, valeur, message_id)
        if valeur == "nom_ia":
            lancer(bouton_mini_app())
        return {"text": "Enregistré."}
    elif genre == "k":
        return await traiter_demande(chat_id, message, int(valeur), morceaux[2])
    elif genre == "z":
        return await decider(chat_id, message, valeur, int(morceaux[2]))
    elif genre in ("c", "e"):
        await ecran_client(chat_id, int(valeur), message_id)
    elif genre == "a":
        ident, action = int(valeur), morceaux[2]
        if action in QUESTIONS:
            if morceaux[-1] != "ok":  # étape de vérification
                await ecran_verifier(chat_id, ident, action, message_id)
                return None
            await ecran_client(chat_id, ident, message_id, "\n\n" + await appliquer(ident, action))
            return {"text": "✅ C'est fait."}
        if action in ("suspendu", "code", "dictee"):
            code = (await comptes.modifier_client(ident, action, "")).get("code")
            if code:
                await ecran_client(chat_id, ident, message_id, f"\n\n🔑 Nouveau code à donner au client : <code>{code}</code>")
                return None
        await ecran_client(chat_id, ident, message_id)
        return {"text": "Enregistré."}
    elif genre in ("premium", "pro", "kevin6", "recharge", "base", "bonus20", "refuse", "pause") and len(morceaux) == 3:
        genre = {"base": "recharge", "bonus20": "recharge"}.get(genre, genre)  # boutons des anciennes annonces
        ident = int(morceaux[2])
        if valeur == "t":  # anciennes annonces : l'identifiant est celui de la discussion
            ident = (await client_telegram(ident))["id"]
        return await verifier_annonce(chat_id, message, genre, ident)
    return None


async def verifier_annonce(chat_id: int, message: dict, action: str, ident: int) -> dict | None:
    """Boutons sous l'annonce « Énergie vide » : on confirme avant d'agir."""
    if action == "pause":
        return {"text": "👌 D'accord. Son énergie reviendra seule à la prochaine recharge.", "show_alert": True}
    await tg_api("editMessageText", chat_id=chat_id, message_id=message["message_id"], parse_mode="HTML", text=question_client(await lire_client(ident), action),
                 reply_markup={"inline_keyboard": [[b("✅ Confirmer", f"z|{action}|{ident}"), b("❌ Annuler", f"z|retour|{ident}")]]})
    return None


async def decider(chat_id: int, message: dict, action: str, ident: int) -> dict | None:
    """Après la confirmation, l'annonce montre le résultat quelques secondes puis s'efface."""
    if action == "retour":
        await tg_api("editMessageText", chat_id=chat_id, message_id=message["message_id"], text=texte_fin(await lire_client(ident)),
                     reply_markup={"inline_keyboard": boutons_fin(ident)})
        return None
    if action not in QUESTIONS:
        return {"text": "Ce bouton n'existe plus."}
    resultat = await appliquer(ident, action)
    await tg_api("editMessageText", chat_id=chat_id, message_id=message["message_id"], parse_mode="HTML", text=resultat)
    lancer(effacer_apres(chat_id, message["message_id"]))
    return {"text": "✅ C'est fait."}


# ---------- administrateur ----------
async def essayer_admin(chat_id: int, message: dict, code: str) -> None:
    lancer(tg_api("deleteMessage", chat_id=chat_id, message_id=message["message_id"]))  # ne laisse pas le mot de passe à l'écran
    if comptes.depasse(f"tgadmin:{chat_id}", 10, 3600) or comptes.depasse("tgadmin:tous", 200, 3600):
        raise comptes.Refus(429, "Trop d'essais. Attends une heure.")
    if not comptes.code_admin_bon(code):
        await montrer(chat_id, "❌ <b>Mauvais mot de passe.</b>\nRecommence, ou continue comme client.", [[b("➡️ Continuer comme client", "m|client")]])
        return
    await comptes.sql("UPDATE dk_telegram SET admin = TRUE WHERE chat = %s", chat_id)
    await ecran_menu(chat_id, await client_telegram(chat_id))


async def quitter_admin(chat_id: int, client: dict, message_id: int | None = None) -> None:
    await comptes.sql("UPDATE dk_telegram SET admin = FALSE WHERE chat = %s", chat_id)
    await comptes.sql("UPDATE dk_clients SET forfait = 'gratuit' WHERE id = %s", client["id"])
    await ecran_mot_de_passe(chat_id, message_id)


async def commande_connexion(chat_id: int, message: dict, valeur: str) -> None:
    lancer(tg_api("deleteMessage", chat_id=chat_id, message_id=message["message_id"]))  # ne laisse pas le code dans la discussion
    numero, _, code = valeur.strip().rpartition(" ")
    if not numero:
        await dire(chat_id, "Écris : /connexion NUMÉRO CODE\nExemple : /connexion 50900000000 et tes 6 chiffres")
        return
    if comptes.depasse(f"tgcode:{chat_id}", 10, 3600):
        raise comptes.Refus(429, "Trop d'essais. Attends une heure.")
    client = await comptes.connecter(numero, code)
    await comptes.sql("UPDATE dk_telegram SET client = %s WHERE chat = %s", client["id"], chat_id)
    await dire(chat_id, f"✅ C'est bon, {client['nom']}. Ton compte du site est relié ici.")


# ---------- messages ----------
async def traiter(message: dict, run_agent, avec_battements) -> None:
    chat_id = message["chat"]["id"]
    try:
        await _traiter(chat_id, message, run_agent, avec_battements)
    except comptes.Refus as e:
        await dire(chat_id, e.message)
    except Exception:
        log.exception("Erreur du bot Telegram")
        await dire(chat_id, "Une erreur est survenue. Réessaie dans une minute.")


async def _traiter(chat_id: int, message: dict, run_agent, avec_battements) -> None:
    texte = (message.get("text") or message.get("caption") or "").strip()
    texte = ANCIENS_BOUTONS.get(texte, texte)
    commande, _, valeur = texte.partition(" ")
    commande = commande.split("@")[0].lower() if texte.startswith("/") else ""
    client = await client_telegram(chat_id, message.get("from", {}).get("first_name", ""))
    mode = client["mode"]
    tracer(chat_id, message.get("message_id"))
    saisie = mode.startswith(("regler:", "confirmer:", "repondre:")) and client["admin"]

    if texte == MENU or (commande in ("/start", "/menu", "/help") and mode == "ia"):
        await fermer_clavier(chat_id)
        await ecran_menu(chat_id, client)
    elif texte == BALAI or commande == "/balai":
        await ecran_balai(chat_id)
    elif commande in ("/start", "/menu", "/help"):
        await (ecran_menu(chat_id, client) if client["admin"] or commande == "/menu" else ecran_mot_de_passe(chat_id))
    elif commande == "/admin":
        if client["admin"]:
            await ecran_menu(chat_id, client)
        else:
            await (essayer_admin(chat_id, message, valeur) if valeur else ecran_mot_de_passe(chat_id))
    elif commande == "/quitter" and client["admin"]:
        await quitter_admin(chat_id, client)
    elif commande == "/clients" and client["admin"]:
        await ecran_clients(chat_id)
    elif commande == "/ia":
        await ouvrir_ia(chat_id, client)
    elif commande == "/support":
        await dire(chat_id, texte_support())
    elif commande == "/reset" or texte == NOUVELLE:
        historiques.pop(chat_id, None)
        taches_ia.pop(chat_id, None)
        await dire(chat_id, "✏️ Nouvelle discussion. J'ai oublié la précédente. Elle ne me manquera pas.")
    elif commande == "/connexion":
        await commande_connexion(chat_id, message, valeur)
    elif commande == "/compte":
        await ecran_compte(chat_id, client)
    elif mode == "mdp" and texte:
        await essayer_admin(chat_id, message, texte)
    elif mode.startswith("ajout:") and client["admin"]:
        await recevoir_ajout(chat_id, message, texte, lire_brouillon(mode))
    elif saisie and texte:
        # La réponse tapée disparaît et l'écran en place passe à l'étape suivante : la discussion reste propre
        lancer(tg_api("deleteMessage", chat_id=chat_id, message_id=message["message_id"]))
        ecran = (await comptes.sql("SELECT ecran FROM dk_telegram WHERE chat = %s", chat_id))[0]["ecran"]
        genre, cible = mode.split(":")[:2]
        if genre == "repondre":
            await envoyer_reponse(chat_id, int(cible), texte, client, ecran)
        elif cible not in REGLABLES:
            await ecran_menu(chat_id, client, ecran)
        else:
            try:
                await ecran_confirmer(chat_id, cible, texte, ecran)
            except comptes.Refus as e:
                await montrer(chat_id, f"<b>{REGLABLES[cible][0]}</b>\n\n{escape_html(e.message)}\n\nRenvoie une valeur correcte.", [RETOUR], ecran)
    elif mode != "ia":
        await montrer(chat_id, "🤖 L'IA est fermée. Ouvre-la avant de me parler.", [[b(f"🤖 {nom_ia()} IA", "m|ia")], RETOUR])
    else:
        image = None
        if message.get("photo"):
            image = await telecharger(message["photo"][-1]["file_id"])
        elif message.get("voice") or message.get("audio"):
            if not comptes.dictee_permise(client):
                raise comptes.Refus(402, "La dictée vocale n'est pas dans tes accès. Ouvre « Accès et prix » dans le menu.")
            if comptes.depasse(f"audio0:{client['id']}", 60, 86400):
                raise comptes.Refus(429, "Limite d'enregistrements du jour atteinte.")
            son = message.get("voice") or message["audio"]
            texte = await _transcrire(await telecharger(son["file_id"]), (son.get("mime_type") or "audio/ogg").replace("audio/x-m4a", "audio/mp4"))
            if not texte:
                raise comptes.Refus(400, "Je n'ai rien entendu dans ce message vocal.")
        if not texte and not image:
            raise comptes.Refus(400, "Je lis le texte, les photos et les messages vocaux.")
        async with verrous.setdefault(chat_id, asyncio.Lock()):
            await repondre(chat_id, texte or "Regarde cette image.", client, run_agent, avec_battements, image)


async def envoyer_reponse(chat_id: int, ident: int, texte: str, client: dict, ecran: int | None) -> None:
    trouve = await acces.lire_demande(ident)
    if not trouve:
        return await ecran_menu(chat_id, client, ecran, "Cette demande n'existe plus.\n\n")
    await acces.repondre_demande(ident, texte)
    recu = await ecrire_au_client(trouve[1]["id"], f"💬 Réponse de l'administrateur à ta demande n° {ident} :\n\n{texte[:600]}")
    await ecran_menu(chat_id, client, ecran, f"✅ Réponse {'envoyée sur Telegram et ' if recu else ''}visible sur le site.\n\n")


async def telecharger(file_id: str) -> bytes:
    """Récupère une photo ou un vocal. Telegram limite les bots à 20 Mo."""
    fichier = (await tg_api("getFile", file_id=file_id)).get("result", {})
    if not fichier.get("file_path"):
        raise comptes.Refus(400, "Fichier trop lourd ou illisible.")
    res = await reseau().get(f"{API.replace('/bot', '/file/bot', 1)}/{fichier['file_path']}")
    if res.status_code != 200:
        raise comptes.Refus(502, "Telegram n'a pas donné le fichier. Renvoie-le.")
    return res.content


class MessageVivant:
    """La réponse s'écrit dans un seul message, mis à jour environ une fois par seconde (limite de Telegram)."""

    def __init__(self, chat_id: int):
        self.chat_id, self.id, self.vu, self.quand, self.envoi = chat_id, None, "", 0.0, None

    async def _publier(self, html: str) -> None:
        if self.id:
            await tg_api("editMessageText", chat_id=self.chat_id, message_id=self.id, text=html, parse_mode="HTML")
        else:
            res = await tg_api("sendMessage", chat_id=self.chat_id, text=html, parse_mode="HTML")
            self.id = res.get("result", {}).get("message_id")

    def montrer(self, html: str) -> None:
        """N'attend jamais Telegram : si le dernier envoi n'est pas fini, on saute cette étape."""
        libre = self.envoi is None or self.envoi.done()
        if libre and html != self.vu and time.monotonic() - self.quand > 1.1:
            self.vu, self.quand = html, time.monotonic()
            self.envoi = lancer(self._publier(html))

    async def finir(self) -> int | None:
        if self.envoi:
            await asyncio.wait({self.envoi})
        return self.id


async def repondre(chat_id: int, texte: str, client: dict, run_agent, avec_battements, image: bytes | None = None) -> None:
    if client["suspendu"]:
        raise comptes.Refus(403, "Ton compte est en pause. " + texte_support())
    if comptes.depasse(f"chat:{client['id']}", comptes.FORFAITS[client["forfait"]]["minute"], 60):
        raise comptes.Refus(429, "Trop de messages d'un coup. Attends une minute.")
    lancer(tg_api("sendChatAction", chat_id=chat_id, action="typing"))
    try:
        await acces.prendre_message(client)
    except comptes.Refus as e:
        await montrer(chat_id, "⏳ " + escape_html(e.message), [[b("👑 Voir les forfaits", "m|forfaits")], RETOUR])
        return
    if client["utilises"] == 0:  # premier message de cette personne
        await comptes.sql("UPDATE dk_clients SET utilises = 1 WHERE id = %s", client["id"])
        annoncer_connexion(client, "Nouveau client sur Telegram")

    historique = historiques.setdefault(chat_id, [])
    historiques.move_to_end(chat_id)
    while len(historiques) > 200:
        historiques.popitem(last=False)
    historique.append({"role": "user", "content": texte})
    direct, ecrit, reponse, erreur = MessageVivant(chat_id), "", "", "Une erreur est survenue."

    perso = f"\nL'utilisateur s'appelle : {client['nom']}.{PROMPT_TELEGRAM}"
    messages = historique_court(historique)
    if image:
        photo = "data:image/jpeg;base64," + base64.b64encode(image).decode()
        messages[-1] = {"role": "user", "content": [{"type": "text", "text": texte}, {"type": "image_url", "image_url": {"url": photo}}]}
    # Presque plus d'énergie : le bot passe seul à Dark 4, qui en demande le moins
    choix = "dark40" if acces.energie(client)["pourcent"] >= 92 else {"pro": "pro", "premium": "premium", "kevin6": "kevin6", "admin": "premium"}.get(client["forfait"], "dark5")
    depense: dict = {}
    async for evenement in avec_battements(run_agent(messages, choix, client, perso, taches_ia.get(chat_id, ""), depense), 4):
        if evenement.startswith(":"):
            if not direct.id:
                lancer(tg_api("sendChatAction", chat_id=chat_id, action="typing"))
            continue
        entete, corps = evenement.strip().split("\n", 1)
        genre, data = entete.removeprefix("event: "), json.loads(corps.removeprefix("data: "))
        if genre == "texte":
            ecrit += data["texte"]
            if len(ecrit) > 25 and len(ecrit) < 3500:
                direct.montrer(apercu(ecrit))
        elif genre == "effacer":
            ecrit = ""
        elif genre == "etape" and data["etat"] == "en_cours":
            direct.montrer(f"<i>{escape_html(data['texte'])}…</i>")
        elif genre == "image":
            await envoyer_photo(chat_id, data["src"])
        elif genre == "final":
            reponse = data["text"]
        elif genre == "error":
            erreur = data["text"]

    message_id = await direct.finir()
    if reponse:
        historique.append({"role": "assistant", "content": reponse})
        del historique[:-60]
        await send_telegram_reply(chat_id, reponse, message_id, mention())
        if await acces.consommer(client, depense.get("energie", 0)):
            annoncer_fin(client)
        return
    historique.pop()
    if not client["admin"]:  # les détails techniques sont réservés à l'administrateur
        log.warning("Réponse impossible : %s", erreur)
        erreur = "Les services d'IA sont occupés."
    await envoyer_morceau(chat_id, escape_html(f"{erreur}\n\nAttends une minute, puis renvoie ton message."), erreur, message_id)


async def envoyer_photo(chat_id: int, source: str) -> None:
    res = await reseau().post(f"{API}/sendPhoto", data={"chat_id": str(chat_id)}, timeout=60,
                        files={"photo": ("image.jpg", base64.b64decode(source.split(",", 1)[1]), "image/jpeg")})
    tracer(chat_id, (res.json().get("result") or {}).get("message_id"))


# ---------- liaison avec Telegram ----------
async def reparer(forcer: bool = False) -> dict:
    if not JETON:
        return {"ok": False, "probleme": "TELEGRAM_BOT_TOKEN manque dans Render > Environment."}
    if not ADRESSE:
        return {"ok": False, "probleme": "Ce serveur n'est pas sur Render."}
    moi = await tg_api("getMe")
    if not moi.get("ok"):
        return {"ok": False, "probleme": "Telegram refuse le token. Recopie le dernier token donné par @BotFather."}
    infos = (await tg_api("getWebhookInfo")).get("result", {})
    etat = {"ok": True, "bot": "@" + moi["result"].get("username", ""), "messages_recus": recus}
    if infos.get("last_error_message"):
        etat["derniere_erreur"] = infos["last_error_message"]
    if infos.get("url") and not infos["url"].startswith(ADRESSE + "/"):
        etat["attention"] = "Un autre service utilisait ce token : " + urlparse(infos["url"]).netloc
    if forcer or infos.get("url") != ADRESSE + "/telegram/webhook":
        res = await tg_api("setWebhook", url=ADRESSE + "/telegram/webhook", secret_token=SECRET, allowed_updates=["message", "callback_query"])
        if not res.get("ok"):
            return {**etat, "ok": False, "probleme": f"Telegram a refusé l'adresse : {res.get('description')}"}
        await tg_api("setMyCommands", commands=[{"command": c, "description": d} for c, d in COMMANDES])
        await comptes.sql("SELECT 1")  # lit d'abord le nom de l'IA enregistré dans la base
        await bouton_mini_app()
    return etat


async def bouton_mini_app() -> None:
    """Le bouton à gauche de la zone de texte ouvre directement l'IA."""
    await tg_api("setChatMenuButton", menu_button={"type": "web_app", "text": nom_ia().upper()[:20], "web_app": {"url": ADRESSE}})


async def surveiller() -> None:
    forcer = True
    while True:
        try:
            etat = await reparer(forcer)
            forcer = not etat["ok"]
            log.info("Telegram : %s", etat)
        except Exception as e:
            log.warning("Vérification de Telegram impossible : %s", type(e).__name__)
        await asyncio.sleep(60 if forcer else 600)


async def rester_eveille() -> None:
    """Un service gratuit de Render s'endort après 15 minutes et met ensuite presque une minute à répondre."""
    while True:
        await asyncio.sleep(600)
        try:
            await reseau().get(ADRESSE + "/health")
        except httpx.HTTPError:
            pass


@asynccontextmanager
async def cycle(app: FastAPI):
    taches = [asyncio.create_task(surveiller())] if JETON else []
    if ADRESSE and EVEILLE:
        taches.append(asyncio.create_task(rester_eveille()))
    yield
    for tache in taches:
        tache.cancel()


def installer(app: FastAPI, run_agent, avec_battements, transcrire, tester) -> None:
    global _transcrire, _tester
    _transcrire, _tester = transcrire, tester

    @app.post("/telegram/webhook")
    async def webhook(request: Request, taches: BackgroundTasks):
        global recus
        if not JETON or request.headers.get("x-telegram-bot-api-secret-token") != SECRET:
            return {"ok": True}  # faux message, ou ancien bot encore relié à cette adresse
        donnees = await request.json()
        if donnees.get("callback_query"):
            taches.add_task(bouton, donnees["callback_query"])
        message = donnees.get("message")
        if message and message.get("chat", {}).get("type") == "private":  # le bot ne parle pas dans les groupes
            recus += 1
            taches.add_task(traiter, message, run_agent, avec_battements)  # on répond tout de suite à Telegram
        return {"ok": True}

    @app.get("/telegram/set_webhook")
    async def diagnostic():
        """À ouvrir dans le navigateur : relie le bot et dit ce qui ne va pas."""
        try:
            return await reparer(True)
        except httpx.HTTPError as e:
            return {"ok": False, "probleme": f"Connexion impossible ({type(e).__name__}). Réessaie dans une minute."}
