"""
DARK KEVIN — bot Telegram : menu, espace administrateur et même IA que le site.
L'IA répond seulement après le bouton « 🤖 Dark Kevin IA ».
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

import comptes
from prompts import PROMPT_TELEGRAM

log = logging.getLogger("bot")
JETON = (os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("BOT_TOKEN", "")).strip(" \n\t\"'")
ADRESSE = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
EVEILLE = os.environ.get("GARDER_EVEILLE", "1").strip() != "0"
API = f"https://api.telegram.org/bot{JETON}"
SECRET = hashlib.sha256(f"webhook:{JETON}".encode()).hexdigest()

QUITTER_IA, NOUVELLE = "⬅️ Quitter l'IA", "🧹 Nouvelle discussion"
CLAVIER_IA = {"keyboard": [[{"text": NOUVELLE}, {"text": QUITTER_IA}]], "resize_keyboard": True, "is_persistent": True,
              "input_field_placeholder": "Écris à Dark Kevin…"}
COMMANDES = [("start", "Ouvrir le menu"), ("ia", "Parler à Dark Kevin IA"), ("compte", "Mon forfait et mes messages"),
             ("reset", "Nouvelle discussion"), ("support", "Contacter l'administrateur")]
NOMS = {"gratuit": "Gratuit", "pro": "Dark Pro", "premium": "Dark Premium", "admin": "Administrateur"}

# Réglages modifiables ici : titre et consigne montrés à l'administrateur
REGLABLES = {
    "prix_pro": ("💲 Prix de Dark Pro", "Envoie le nouveau prix en dollars. Exemple : 5\nEnvoie 0 pour afficher « Prix sur demande »."),
    "prix_premium": ("👑 Prix de Dark Premium", "Envoie le nouveau prix en dollars. Exemple : 10\nEnvoie 0 pour afficher « Prix sur demande »."),
    "taux": ("💱 Taux du dollar", "Envoie combien de gourdes vaut 1 dollar.\nLe site affichera aussi les prix en gourdes. Envoie 0 pour les cacher."),
    "essais": ("🎁 Messages gratuits", "Envoie le nombre de messages offerts à chaque client. Exemple : 10"),
    "paiement": ("💳 Moyen de paiement", "Envoie le texte affiché aux clients. Exemple : Natcash ou MonCash, au nom de…"),
    "contact": ("☎️ Contact", "Envoie le compte Telegram que les clients doivent contacter. Exemple : @monpseudo"),
}
PAS = {"prix_pro": 1, "prix_premium": 1, "taux": 1, "essais": 5}

TABLE = """CREATE TABLE IF NOT EXISTS dk_telegram (
    chat BIGINT PRIMARY KEY, client BIGINT, utilises INTEGER NOT NULL DEFAULT 0)"""
COLONNES = """ALTER TABLE dk_telegram
    ADD COLUMN IF NOT EXISTS nom TEXT NOT NULL DEFAULT '', ADD COLUMN IF NOT EXISTS forfait TEXT NOT NULL DEFAULT 'gratuit',
    ADD COLUMN IF NOT EXISTS suspendu BOOLEAN NOT NULL DEFAULT FALSE, ADD COLUMN IF NOT EXISTS admin BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT 'menu'"""
_table_prete = False
_taches: set = set()

historiques: "OrderedDict[int, list]" = OrderedDict()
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


async def tg_api(method: str, **payload) -> dict:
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
    return data


async def dire(chat_id: int, texte: str, clavier: dict | None = None) -> dict:
    return await tg_api("sendMessage", chat_id=chat_id, text=texte, reply_markup=clavier)


async def montrer(chat_id: int, texte: str, boutons: list, message_id: int | None = None) -> None:
    """Affiche un écran du menu ; remplace le message d'avant pour ne pas remplir la discussion."""
    envoi = {"chat_id": chat_id, "text": texte, "parse_mode": "HTML", "reply_markup": {"inline_keyboard": boutons}}
    if message_id:
        res = await tg_api("editMessageText", message_id=message_id, **envoi)
        if res.get("ok") or "not modified" in str(res.get("description")):
            return
    await tg_api("sendMessage", **envoi)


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
    """Titres, gras, citations, liens et code en ligne, au format accepté par Telegram.
    Telegram ne permet pas la couleur du texte : les titres ont une pastille rouge."""
    t = escape_html(texte)
    t = re.sub(r"^#{1,6}\s+(.+)$", lambda m: "🔴 **" + m[1].replace("**", "") + "**", t, flags=re.M)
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
    return res.json()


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


async def send_telegram_reply(chat_id: int, text: str, message_id: int | None = None) -> None:
    """Le texte et chaque script partent dans des messages séparés : copier un script ne copie que lui.
    Un script trop long pour un seul message est envoyé en fichier, pour rester entier."""
    avant = ""
    for genre, contenu, langue in split_markdown_blocks(text):
        if genre == "code" and len(contenu) > 4000:
            nom = re.search(r"([\w.-]+\.[a-z0-9]{1,5})[`*:\s]*$", avant, re.I)
            nom = nom[1] if nom else "script." + EXTENSIONS.get(langue.lower(), langue.lower() or "txt")
            if (await envoyer_fichier(chat_id, nom, contenu)).get("ok"):
                continue
        for morceau in decouper(contenu, 3800):
            if genre == "code":
                classe = f' class="language-{langue}"' if langue else ""
                html = f"<pre><code{classe}>{escape_html(morceau)}</code></pre>"
            else:
                html, avant = html_telegram(morceau), morceau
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


def texte_support() -> str:
    return f"Contacte l'administrateur : @{comptes.CONTACT}"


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
    return f"Nom : {client['nom']}\nNuméro : {comptes.numero_lisible(client['numero'])}"


def annoncer_connexion(client: dict, titre: str) -> None:
    if client["forfait"] == "admin":
        return
    reste = max(0, comptes.ESSAIS - client["utilises"])
    detail = f"Messages gratuits restants : {reste}" if client["forfait"] == "gratuit" else f"Forfait : {client['forfait']}"
    _prevenir(f"🔔 {titre}\n{_fiche(client)}\n{detail}")


def annoncer_fin(client: dict) -> None:
    cible = f"c|{client['id']}"
    _prevenir(f"⏳ Essais gratuits terminés\n{_fiche(client)}\n\nVoulez-vous l'approuver ?", [
        [{"text": "⭐ VIP (Dark Premium)", "callback_data": f"premium|{cible}"}, {"text": "Dark Pro", "callback_data": f"pro|{cible}"}],
        [{"text": "❌ Refuser", "callback_data": f"refuse|{cible}"}, {"text": "⏸ Pause", "callback_data": f"pause|{cible}"}]])


# ---------- écrans du menu ----------
def b(texte: str, donnee: str) -> dict:
    return {"text": texte, "callback_data": donnee}


def mini_app(texte: str = "📱 Mini App", page: str = "") -> list:
    """Une ligne avec le bouton de la mini-app, ou rien si l'adresse du site est inconnue."""
    return [[{"text": texte, "web_app": {"url": ADRESSE + page}}]] if ADRESSE.startswith("https://") else []


RETOUR = [b("⬅️ Retour au menu", "m|menu")]


def valeur_reglage(cle: str) -> str:
    valeur = comptes.REGLAGES[cle]
    if cle in ("prix_pro", "prix_premium"):
        return comptes.texte_prix(valeur) or "sur demande"
    if cle == "taux":
        return f"1 $ = {valeur:g} gourdes" if valeur else "non défini"
    return ("@" if cle == "contact" else "") + (str(valeur) or "non défini")


async def ecran_mot_de_passe(chat_id: int, message_id: int | None = None) -> None:
    await changer_mode(chat_id, "mdp")
    await montrer(chat_id, "🔒 <b>DARK KEVIN ★</b>\n\nQuel est le mot de passe ?\nEnvoie-le ici, je l'efface aussitôt.\n\n<i>Tu n'es pas l'administrateur ? Touche le bouton.</i>",
                  [[b("➡️ Continuer comme client", "m|client")]], message_id)


async def ecran_menu(chat_id: int, client: dict, message_id: int | None = None) -> None:
    await changer_mode(chat_id, "menu")
    if client["admin"]:
        d = await comptes.liste_clients("")
        texte = ("👑 <b>Vous êtes l'admin du bot de l'IA DARK KEVIN ★</b>\n\n"
                 f"👥 Clients : <b>{d['total']}</b>, dont <b>{d['payants']}</b> payants\n"
                 f"💲 Dark Pro : <b>{valeur_reglage('prix_pro')}</b>\n👑 Dark Premium : <b>{valeur_reglage('prix_premium')}</b>\n"
                 f"💱 Taux : <b>{valeur_reglage('taux')}</b>\n🎁 Messages gratuits : <b>{valeur_reglage('essais')}</b>\n"
                 f"💳 Paiement : <b>{escape_html(valeur_reglage('paiement'))}</b>\n☎️ Contact : <b>{valeur_reglage('contact')}</b>\n\n"
                 "Ce que vous changez ici change aussi sur le site.")
        boutons = [[b("🤖 Dark Kevin IA", "m|ia")], *mini_app(),
                   [b("💲 Prix Dark Pro", "r|prix_pro"), b("👑 Prix Premium", "r|prix_premium")],
                   [b("💱 Taux du dollar", "r|taux"), b("🎁 Essais gratuits", "r|essais")],
                   [b("💳 Paiement", "r|paiement"), b("☎️ Contact", "r|contact")],
                   [b("👥 Clients", "m|clients"), b("🔄 Actualiser", "m|menu")], [b("🔒 Quitter l'espace admin", "m|quitter")]]
    else:
        texte = ("<b>DARK KEVIN ★</b>\n<i>Froid. Précis. Toujours une longueur d'avance.</i>\n\n"
                 f"Te voilà, {escape_html(client['nom'])}. Touche <b>🤖 Dark Kevin IA</b> pour me parler. Essaie d'avoir une vraie question.")
        boutons = [[b("🤖 Dark Kevin IA", "m|ia")], *mini_app(),
                   [b("👑 Forfaits et prix", "m|forfaits"), b("👤 Mon compte", "m|compte")],
                   [{"text": "☎️ Support", "url": f"https://t.me/{comptes.CONTACT}"}, b("🔒 Admin", "m|mdp")]]
    await montrer(chat_id, texte, boutons, message_id)


async def ecran_forfaits(chat_id: int, message_id: int | None = None) -> None:
    paiement = f"\n\n💳 Paiement : {escape_html(comptes.PAIEMENT)}" if comptes.PAIEMENT else ""
    await montrer(chat_id, f"👑 <b>Forfaits</b>\n\n<b>Dark Pro : {valeur_reglage('prix_pro')}</b>\nSans limite d'essais, avec Dark Pro pour le code complexe.\n\n"
                  f"<b>Dark Premium : {valeur_reglage('prix_premium')}</b>\nTout Dark Pro, avec Dark Premium et plus d'images par jour.{paiement}",
                  [[{"text": "💬 Prendre un forfait", "url": f"https://t.me/{comptes.CONTACT}"}], RETOUR], message_id)


async def ecran_compte(chat_id: int, client: dict, message_id: int | None = None) -> None:
    reste = f"\nMessages gratuits restants : <b>{max(0, comptes.ESSAIS - client['utilises'])}</b>" if client["forfait"] == "gratuit" else ""
    await montrer(chat_id, f"👤 <b>{escape_html(client['nom'])}</b>\n{comptes.numero_lisible(client['numero'])}\nForfait : <b>{NOMS[client['forfait']]}</b>{reste}\n\n"
                  "Tu as déjà un compte sur le site ? Relie-le en écrivant :\n<code>/connexion NUMÉRO CODE</code>",
                  [[b("👑 Forfaits et prix", "m|forfaits")], RETOUR], message_id)


async def ecran_reglage(chat_id: int, cle: str, message_id: int | None = None, avant: str = "") -> None:
    await changer_mode(chat_id, "regler:" + cle)
    titre, consigne = REGLABLES[cle]
    boutons = [[b(f"➖ {PAS[cle]}", f"p|{cle}|-"), b(f"➕ {PAS[cle]}", f"p|{cle}|+")]] if cle in PAS else []
    await montrer(chat_id, f"{avant}<b>{titre}</b>\nMaintenant : <b>{escape_html(valeur_reglage(cle))}</b>\n\n{consigne}", [*boutons, RETOUR], message_id)


async def ecran_clients(chat_id: int, message_id: int | None = None) -> None:
    d = await comptes.liste_clients("")
    signes = {"gratuit": "⚪️", "pro": "🔵", "premium": "⭐", "admin": "👑"}
    boutons = [[b(f"{'⏸' if c['suspendu'] else signes[c['forfait']]} {c['nom']}, {comptes.numero_lisible(c['numero'])}", f"c|{c['id']}")] for c in d["clients"][:12]]
    await montrer(chat_id, f"👥 <b>Clients</b> : {d['total']}, dont {d['payants']} payants\n\n⚪️ Gratuit   🔵 Pro   ⭐ Premium   ⏸ En pause\nTouche un nom pour changer son forfait. Les 12 plus récents sont ici, tous les autres dans la mini-app.",
                  [*boutons, *mini_app("🔎 Chercher dans la mini-app", "/?ouvrir=admin"), RETOUR], message_id)


async def ecran_client(chat_id: int, ident: int, message_id: int, note: str = "") -> None:
    lignes = await comptes.sql("SELECT * FROM dk_clients WHERE id = %s", ident)
    if not lignes:
        return await ecran_clients(chat_id, message_id)
    c = lignes[0]
    boutons = []
    if c["forfait"] != "admin":
        boutons = [[b(("✅ " if c["forfait"] == f else "") + NOMS[f], f"a|{ident}|{f}") for f in ("gratuit", "pro", "premium")],
                   [b("▶️ Réactiver" if c["suspendu"] else "⏸ Mettre en pause", f"a|{ident}|suspendu")]]
        if not c["numero"].startswith("tg"):
            boutons[1].append(b("🔑 Nouveau code", f"a|{ident}|code"))
            boutons.append([{"text": "💬 WhatsApp", "url": f"https://wa.me/{c['numero']}"}])
    await montrer(chat_id, f"👤 <b>{escape_html(c['nom'])}</b>\n{comptes.numero_lisible(c['numero'])}\nForfait : <b>{NOMS[c['forfait']]}</b>{' (en pause)' if c['suspendu'] else ''}\n"
                  f"Messages gratuits utilisés : {c['utilises']}{note}", [*boutons, [b("⬅️ Tous les clients", "m|clients")]], message_id)


async def ouvrir_ia(chat_id: int, client: dict) -> None:
    await changer_mode(chat_id, "ia")
    await dire(chat_id, f"🤖 Dark Kevin IA est là, {client['nom']}. Pose ta question. La bonne, de préférence.\n\nPour sortir, touche « {QUITTER_IA} ».", CLAVIER_IA)


async def prevenir_client(ident: int, forfait: str) -> None:
    for ligne in await comptes.sql("SELECT chat FROM dk_telegram WHERE client = %s", ident):
        await dire(ligne["chat"], f"👑 L'administrateur a activé ton forfait : {NOMS[forfait]}. Essaie de le mériter.")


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
    if genre == "m" and valeur in ("ia", "client", "menu", "forfaits", "compte", "mdp"):
        if valeur == "ia":
            await ouvrir_ia(chat_id, client)
        elif valeur in ("client", "menu"):
            await ecran_menu(chat_id, client, message_id)
        elif valeur == "forfaits":
            await ecran_forfaits(chat_id, message_id)
        elif valeur == "compte":
            await ecran_compte(chat_id, client, message_id)
        else:
            await ecran_mot_de_passe(chat_id, message_id)
        return None
    if not client["admin"]:
        return {"text": "Réservé à l'administrateur."}

    if genre == "m" and valeur == "clients":
        await ecran_clients(chat_id, message_id)
    elif genre == "m" and valeur == "quitter":
        await quitter_admin(chat_id, client, message_id)
    elif genre == "r" and valeur in REGLABLES:
        await ecran_reglage(chat_id, valeur, message_id)
    elif genre == "p" and valeur in PAS:
        nouveau = max(0, (comptes.REGLAGES[valeur] or 0) + (PAS[valeur] if morceaux[2] == "+" else -PAS[valeur]))
        await comptes.modifier_reglage(valeur, f"{nouveau:g}")
        await ecran_reglage(chat_id, valeur, message_id)
        return {"text": "Enregistré : " + valeur_reglage(valeur)}
    elif genre == "c":
        await ecran_client(chat_id, int(valeur), message_id)
    elif genre == "a":
        ident, action = int(valeur), morceaux[2]
        if action in ("gratuit", "pro", "premium"):
            await comptes.modifier_client(ident, "forfait", action)
            if action != "gratuit":
                lancer(prevenir_client(ident, action))
        elif action in ("suspendu", "code"):
            code = (await comptes.modifier_client(ident, action, "")).get("code")
            if code:
                await ecran_client(chat_id, ident, message_id, f"\n\n🔑 Nouveau code à donner au client : <code>{code}</code>")
                return None
        await ecran_client(chat_id, ident, message_id)
        return {"text": "Enregistré."}
    elif genre in ("premium", "pro", "refuse", "pause") and len(morceaux) == 3:
        return await decider(chat_id, message, genre, valeur, int(morceaux[2]))
    return None


async def decider(chat_id: int, message: dict, action: str, genre: str, ident: int) -> dict:
    """Boutons sous l'annonce « Essais gratuits terminés »."""
    if action == "pause":
        return {"text": "D'accord. Il reste bloqué, vous pourrez décider plus tard.", "show_alert": True}
    if genre == "t":  # anciennes annonces : l'identifiant est celui de la discussion
        ident = (await client_telegram(ident))["id"]
    await (comptes.modifier_client(ident, "refuse", "") if action == "refuse" else comptes.modifier_client(ident, "forfait", action))
    resultat = {"premium": "⭐ Approuvé : Dark Premium", "pro": "✅ Approuvé : Dark Pro", "refuse": "❌ Refusé"}[action]
    await tg_api("editMessageText", chat_id=chat_id, message_id=message["message_id"], text=f"{message.get('text', '')}\n\n{resultat}")
    if action != "refuse":
        lancer(prevenir_client(ident, action))
    return {"text": resultat}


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
    await dire(chat_id, f"C'est bon, {client['nom']}. Ton compte du site est relié ici.")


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
    texte = message.get("text", "").strip()
    commande, _, valeur = texte.partition(" ")
    commande = commande.split("@")[0].lower() if texte.startswith("/") else ""
    client = await client_telegram(chat_id, message.get("from", {}).get("first_name", ""))
    mode = client["mode"]

    if texte == QUITTER_IA or (commande in ("/start", "/menu", "/help") and mode == "ia"):
        await dire(chat_id, "Déjà ? Bon. L'IA est fermée.", {"remove_keyboard": True})
        await ecran_menu(chat_id, client)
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
        await dire(chat_id, "Discussion oubliée. Repars de zéro, tu as l'habitude.")
    elif commande == "/connexion":
        await commande_connexion(chat_id, message, valeur)
    elif commande == "/compte":
        await ecran_compte(chat_id, client)
    elif mode == "mdp" and texte:
        await essayer_admin(chat_id, message, texte)
    elif mode.startswith("regler:") and client["admin"] and texte:
        cle = mode.removeprefix("regler:")
        await comptes.modifier_reglage(cle, texte)
        await ecran_reglage(chat_id, cle, avant="✅ Enregistré, le site est à jour.\n\n")
    elif mode != "ia":
        await montrer(chat_id, "L'IA est fermée. Ouvre-la avant de me parler.", [[b("🤖 Dark Kevin IA", "m|ia")], RETOUR])
    elif not texte:
        await montrer(chat_id, "Ici, je lis seulement le texte. Pour les photos et les audios, ouvre la mini-app.", mini_app())
    else:
        async with verrous.setdefault(chat_id, asyncio.Lock()):
            await repondre(chat_id, texte, client, run_agent, avec_battements)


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


async def repondre(chat_id: int, texte: str, client: dict, run_agent, avec_battements) -> None:
    if client["suspendu"]:
        raise comptes.Refus(403, "Ton compte est en pause. " + texte_support())
    if comptes.depasse(f"chat:{client['id']}", comptes.FORFAITS[client["forfait"]]["minute"], 60):
        raise comptes.Refus(429, "Doucement. Attends une minute avant le prochain message.")
    lancer(tg_api("sendChatAction", chat_id=chat_id, action="typing"))
    gratuit = client["forfait"] == "gratuit"
    reste = await comptes.prendre_essai(client) if gratuit else None
    if gratuit and reste is None:
        await montrer(chat_id, f"Tes {comptes.ESSAIS} messages gratuits sont terminés. Mon temps a un prix.", [[b("👑 Voir les forfaits", "m|forfaits")], RETOUR])
        return
    if gratuit and client["utilises"] == 0:
        annoncer_connexion({**client, "utilises": 1}, "Nouveau client sur Telegram")

    historique = historiques.setdefault(chat_id, [])
    historiques.move_to_end(chat_id)
    while len(historiques) > 200:
        historiques.popitem(last=False)
    historique.append({"role": "user", "content": texte})
    direct, ecrit, reponse, erreur = MessageVivant(chat_id), "", "", "Une erreur est survenue."

    perso = f"\nL'utilisateur s'appelle : {client['nom']}.{PROMPT_TELEGRAM}"
    async for evenement in avec_battements(run_agent(historique_court(historique), "dark5", client, perso), 4):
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
            direct.montrer(f"<i>🔎 {escape_html(data['texte'])}…</i>")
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
        await send_telegram_reply(chat_id, reponse, message_id)
        if reste == 0:
            annoncer_fin(client)
        return
    historique.pop()
    if gratuit:
        await comptes.rendre_essai(client)
    if not client["admin"]:  # les détails techniques sont réservés à l'administrateur
        log.warning("Réponse impossible : %s", erreur)
        erreur = "Trop de monde réclame mon attention."
    await envoyer_morceau(chat_id, escape_html(f"{erreur}\n\nAttends une minute, puis renvoie ton message."), erreur, message_id)


async def envoyer_photo(chat_id: int, source: str) -> None:
    await reseau().post(f"{API}/sendPhoto", data={"chat_id": str(chat_id)}, timeout=60,
                        files={"photo": ("dark-kevin.jpg", base64.b64decode(source.split(",", 1)[1]), "image/jpeg")})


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
        await tg_api("setChatMenuButton", menu_button={"type": "web_app", "text": "Mini App", "web_app": {"url": ADRESSE}})
    return etat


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


def installer(app: FastAPI, run_agent, avec_battements) -> None:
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
