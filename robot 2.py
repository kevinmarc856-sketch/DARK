"""
DARK KEVIN — bot Telegram : mêmes réponses que le site.
Il démarre tout seul si TELEGRAM_BOT_TOKEN (ou BOT_TOKEN) est dans Render.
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
from contextlib import asynccontextmanager
from urllib.parse import urlparse

import httpx
from fastapi import BackgroundTasks, FastAPI, Request

import comptes

log = logging.getLogger("bot")
JETON = (os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("BOT_TOKEN", "")).strip(" \n\t\"'")
ADMIN = os.environ.get("TELEGRAM_ADMIN_ID", "").strip()
ADRESSE = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
API = f"https://api.telegram.org/bot{JETON}"
SECRET = hashlib.sha256(f"webhook:{JETON}".encode()).hexdigest()

BIENVENUE = """Je suis DARK KEVIN ★. Pose ta question. La bonne, de préférence.

Le code arrive dans un message séparé, facile à copier.

/compte : ton forfait et tes messages restants
/connexion NUMÉRO CODE : utiliser ton compte du site ici
/reset : oublier cette discussion
/support : contacter l'administrateur"""

BIENVENUE_ADMIN = """👑 C'est vous l'admin.

Messages sans limite, toutes les versions. Je vous préviens ici à chaque connexion et quand un client finit ses essais.

/clients : les derniers clients
/quitter : ne plus être admin dans cette discussion"""

TABLE = """CREATE TABLE IF NOT EXISTS dk_telegram (
    chat BIGINT PRIMARY KEY, client BIGINT, utilises INTEGER NOT NULL DEFAULT 0)"""
COLONNES = """ALTER TABLE dk_telegram
    ADD COLUMN IF NOT EXISTS nom TEXT NOT NULL DEFAULT '', ADD COLUMN IF NOT EXISTS forfait TEXT NOT NULL DEFAULT 'gratuit',
    ADD COLUMN IF NOT EXISTS suspendu BOOLEAN NOT NULL DEFAULT FALSE, ADD COLUMN IF NOT EXISTS admin BOOLEAN NOT NULL DEFAULT FALSE"""
_table_prete = False
_taches: set = set()

historiques: "OrderedDict[int, list]" = OrderedDict()
verrous: dict[int, asyncio.Lock] = {}
recus = 0


async def tg_api(method: str, **payload) -> dict:
    payload = {cle: v for cle, v in payload.items() if v is not None}
    async with httpx.AsyncClient(timeout=20) as client:
        data = (await client.post(f"{API}/{method}", json=payload)).json()
    if not data.get("ok"):
        log.warning("Telegram a refusé %s : %s", method, data.get("description"))
    return data


async def dire(chat_id: int, texte: str) -> dict:
    return await tg_api("sendMessage", chat_id=chat_id, text=texte)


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
    """Titres, gras et code en ligne, au format accepté par Telegram."""
    t = escape_html(texte)
    t = re.sub(r"^#{1,6}\s+(.+)$", lambda m: "**" + m[1].replace("**", "") + "**", t, flags=re.M)
    morceaux = re.split(r"(`[^`\n]+`)", t)
    for k, x in enumerate(morceaux):
        if k % 2:
            morceaux[k] = f"<code>{x[1:-1]}</code>"
        else:
            morceaux[k] = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", x)
    return "".join(morceaux)


EXTENSIONS = {"javascript": "js", "python": "py", "typescript": "ts", "bash": "sh", "shell": "sh", "text": "txt", "": "txt"}


async def envoyer_fichier(chat_id: int, nom: str, contenu: str) -> dict:
    async with httpx.AsyncClient(timeout=30) as client:
        res = await client.post(f"{API}/sendDocument", data={"chat_id": str(chat_id)},
                                files={"document": (nom, contenu.encode("utf-8"), "text/plain")})
    return res.json()


async def send_telegram_reply(chat_id: int, text: str) -> None:
    """Le texte et chaque script partent dans des messages séparés : copier un script ne copie que lui.
    Un script trop long pour un seul message est envoyé en fichier, pour rester entier."""
    avant = ""
    for genre, contenu, langue in split_markdown_blocks(text):
        if genre == "code" and len(contenu) > 4000:
            nom = re.search(r"([\w.-]+\.[a-z0-9]{1,5})[`*:\s]*$", avant, re.I)
            nom = nom[1] if nom else "script." + EXTENSIONS.get(langue.lower(), langue.lower() or "txt")
            if (await envoyer_fichier(chat_id, nom, contenu)).get("ok"):
                continue
        for morceau in decouper(contenu):
            if genre == "code":
                classe = f' class="language-{langue}"' if langue else ""
                html = f"<pre><code{classe}>{escape_html(morceau)}</code></pre>"
            else:
                html, avant = html_telegram(morceau), morceau
            envoi = await tg_api("sendMessage", chat_id=chat_id, text=html, parse_mode="HTML")
            if not envoi.get("ok"):
                await tg_api("sendMessage", chat_id=chat_id, text=morceau)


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


async def client_telegram(chat_id: int, nom: str) -> dict:
    """Le compte du site s'il est relié, sinon un compte gratuit propre à cette discussion."""
    await preparer_table()
    ligne = (await comptes.sql("""INSERT INTO dk_telegram (chat, nom) VALUES (%s, %s)
                                  ON CONFLICT (chat) DO UPDATE SET nom = EXCLUDED.nom RETURNING *""", chat_id, nom or "sans nom"))[0]
    admin = ligne["admin"] or (ADMIN and str(chat_id) == ADMIN)
    if ligne["client"]:
        trouve = await comptes.sql("SELECT * FROM dk_clients WHERE id = %s", ligne["client"])
        if trouve:
            return {**trouve[0], "relie": True, "chat": chat_id, **({"forfait": "admin", "suspendu": False} if admin else {})}
    forfait = "admin" if admin else ligne["forfait"]
    return {"id": f"tg{chat_id}", "chat": chat_id, "nom": nom or "ami", "forfait": forfait,
            "utilises": ligne["utilises"], "suspendu": ligne["suspendu"] and not admin, "relie": False}


async def prendre_essai(client: dict) -> int | None:
    if client["relie"]:
        return await comptes.prendre_essai(client)
    lignes = await comptes.sql("UPDATE dk_telegram SET utilises = utilises + 1 WHERE chat = %s AND utilises < %s RETURNING utilises",
                               client["chat"], comptes.ESSAIS)
    return comptes.ESSAIS - lignes[0]["utilises"] if lignes else None


async def rendre_essai(client: dict) -> None:
    if client["relie"]:
        await comptes.rendre_essai(client)
    else:
        await comptes.sql("UPDATE dk_telegram SET utilises = GREATEST(0, utilises - 1) WHERE chat = %s", client["chat"])


def texte_support() -> str:
    return f"Contacte l'administrateur : @{comptes.CONTACT}"


# ---------- administrateur ----------
async def chats_admin() -> set[int]:
    await preparer_table()
    chats = {ligne["chat"] for ligne in await comptes.sql("SELECT chat FROM dk_telegram WHERE admin")}
    return chats | ({int(ADMIN)} if re.fullmatch(r"-?\d+", ADMIN) else set())


def _prevenir(texte: str, boutons: list | None = None) -> None:
    """Envoie un message à l'administrateur sans faire attendre le client."""
    async def envoyer():
        try:
            for chat in await chats_admin():
                await tg_api("sendMessage", chat_id=chat, text=texte, reply_markup={"inline_keyboard": boutons} if boutons else None)
        except Exception as e:
            log.warning("Administrateur non prévenu : %s", type(e).__name__)
    if JETON:
        tache = asyncio.get_running_loop().create_task(envoyer())
        _taches.add(tache)
        tache.add_done_callback(_taches.discard)


def _fiche(client: dict) -> str:
    return f"Nom : {client['nom']}\n" + (f"Numéro : +{client['numero']}" if client.get("numero") else "Depuis Telegram")


def annoncer_connexion(client: dict, titre: str) -> None:
    if client["forfait"] == "admin":
        return
    reste = max(0, comptes.ESSAIS - client["utilises"])
    detail = f"Messages gratuits restants : {reste}" if client["forfait"] == "gratuit" else f"Forfait : {client['forfait']}"
    _prevenir(f"🔔 {titre}\n{_fiche(client)}\n{detail}")


def annoncer_fin(client: dict) -> None:
    cible = f"c|{client['id']}" if client.get("numero") else f"t|{client['chat']}"
    _prevenir(f"⏳ Essais gratuits terminés\n{_fiche(client)}\n\nVoulez-vous l'approuver ?", [
        [{"text": "⭐ VIP (Dark Premium)", "callback_data": f"premium|{cible}"}, {"text": "Dark Pro", "callback_data": f"pro|{cible}"}],
        [{"text": "❌ Refuser", "callback_data": f"refuse|{cible}"}, {"text": "⏸ Pause", "callback_data": f"pause|{cible}"}]])


async def bouton_admin(appui: dict) -> None:
    """L'administrateur a touché un bouton sous une annonce."""
    message = appui.get("message") or {}
    chat_id = message.get("chat", {}).get("id")
    morceaux = appui.get("data", "").split("|")
    if chat_id not in await chats_admin() or len(morceaux) != 3:
        await tg_api("answerCallbackQuery", callback_query_id=appui["id"], text="Réservé à l'administrateur.")
        return
    action, genre, ident = morceaux[0], morceaux[1], int(morceaux[2])
    if action == "pause":
        await tg_api("answerCallbackQuery", callback_query_id=appui["id"], text="En pause. Il reste bloqué, vous pourrez décider plus tard.", show_alert=True)
        return
    resultat = {"premium": "⭐ Approuvé : Dark Premium", "pro": "✅ Approuvé : Dark Pro", "refuse": "❌ Refusé"}[action]
    try:
        if genre == "c":
            await (comptes.modifier_client(ident, "refuse", "") if action == "refuse" else comptes.modifier_client(ident, "forfait", action))
            chats = [ligne["chat"] for ligne in await comptes.sql("SELECT chat FROM dk_telegram WHERE client = %s", ident)]
        else:
            await comptes.sql("UPDATE dk_telegram SET suspendu = %s, forfait = %s WHERE chat = %s",
                              action == "refuse", "gratuit" if action == "refuse" else action, ident)
            chats = [ident]
    except comptes.Refus as e:
        await tg_api("answerCallbackQuery", callback_query_id=appui["id"], text=e.message, show_alert=True)
        return
    await tg_api("answerCallbackQuery", callback_query_id=appui["id"], text=resultat)
    await tg_api("editMessageText", chat_id=chat_id, message_id=message["message_id"], text=f"{message.get('text', '')}\n\n{resultat}")
    if action != "refuse":
        for chat in chats:
            await dire(chat, f"L'administrateur a activé ton forfait : {'Dark Premium' if action == 'premium' else 'Dark Pro'}. Profites-en.")


async def essayer_admin(chat_id: int, nom: str, message: dict, code: str, explicite: bool) -> bool:
    """Vrai si le message était une demande d'accès administrateur."""
    if comptes.depasse(f"tgadmin:{chat_id}", 10, 3600) or comptes.depasse("tgadmin:tous", 200, 3600):
        if explicite:
            await dire(chat_id, "Trop d'essais. Attends une heure.")
        return explicite
    if not comptes.code_admin_bon(code):
        if explicite:
            await dire(chat_id, "Mauvais mot de passe.")
        return explicite
    await client_telegram(chat_id, nom)
    await comptes.sql("UPDATE dk_telegram SET admin = TRUE WHERE chat = %s", chat_id)
    await tg_api("deleteMessage", chat_id=chat_id, message_id=message["message_id"])  # efface le mot de passe
    await dire(chat_id, BIENVENUE_ADMIN)
    return True


async def commande_clients(chat_id: int) -> None:
    d = await comptes.liste_clients("")
    lignes = [f"{c['nom']}, +{c['numero']} : {c['forfait']}, {c['utilises']} messages gratuits utilisés{' (en pause)' if c['suspendu'] else ''}" for c in d["clients"][:20]]
    await dire(chat_id, f"{d['total']} comptes, dont {d['payants']} payants.\n\n" + ("\n".join(lignes) or "Aucun client."))


async def commande_connexion(chat_id: int, message: dict, valeur: str) -> None:
    await tg_api("deleteMessage", chat_id=chat_id, message_id=message["message_id"])  # ne laisse pas le code dans la discussion
    numero, _, code = valeur.strip().rpartition(" ")
    if not numero:
        await dire(chat_id, "Écris : /connexion NUMÉRO CODE\nExemple : /connexion 50900000000 et tes 6 chiffres")
        return
    if comptes.depasse(f"tgcode:{chat_id}", 10, 3600):
        await dire(chat_id, "Trop d'essais. Attends une heure.")
        return
    client = await comptes.connecter(numero, code)
    await preparer_table()
    await comptes.sql("INSERT INTO dk_telegram (chat, client) VALUES (%s, %s) ON CONFLICT (chat) DO UPDATE SET client = EXCLUDED.client",
                      chat_id, client["id"])
    await dire(chat_id, f"C'est bon, {client['nom']}. Ton compte du site est relié ici.")


# ---------- réponses ----------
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
    nom = message.get("from", {}).get("first_name", "")[:40]
    commande, _, valeur = texte.partition(" ")
    commande = commande.split("@")[0].lower()
    if commande == "/admin":
        await essayer_admin(chat_id, nom, message, valeur, True)
        return
    # Le mot de passe peut aussi être envoyé tout seul
    if len(comptes.ADMIN_CODE) >= 12 and " " not in texte and len(texte) >= 12 and await essayer_admin(chat_id, nom, message, texte, False):
        return
    if commande in ("/start", "/help"):
        await dire(chat_id, BIENVENUE_ADMIN if chat_id in await chats_admin() else BIENVENUE)
    elif commande in ("/clients", "/quitter") and chat_id in await chats_admin():
        if commande == "/clients":
            await commande_clients(chat_id)
        else:
            await comptes.sql("UPDATE dk_telegram SET admin = FALSE WHERE chat = %s", chat_id)
            await dire(chat_id, "C'est fait. Cette discussion n'est plus celle de l'admin.")
    elif commande == "/support":
        await dire(chat_id, texte_support())
    elif commande == "/reset":
        historiques.pop(chat_id, None)
        await dire(chat_id, "Discussion oubliée.")
    elif commande == "/connexion":
        await commande_connexion(chat_id, message, valeur)
    elif commande == "/compte":
        c = await client_telegram(chat_id, nom)
        reste = f"\nMessages gratuits restants : {max(0, comptes.ESSAIS - c['utilises'])}" if c["forfait"] == "gratuit" else ""
        await dire(chat_id, f"Forfait : {c['forfait']}{reste}")
    elif not texte:
        await dire(chat_id, "Ici, je lis seulement le texte. Pour les photos et les audios, va sur le site.")
    else:
        async with verrous.setdefault(chat_id, asyncio.Lock()):
            await repondre(chat_id, texte, nom, run_agent, avec_battements)


async def repondre(chat_id: int, texte: str, nom: str, run_agent, avec_battements) -> None:
    client = await client_telegram(chat_id, nom)
    if client["suspendu"]:
        raise comptes.Refus(403, "Ton compte est en pause. " + texte_support())
    if comptes.depasse(f"chat:{client['id']}", comptes.FORFAITS[client["forfait"]]["minute"], 60):
        raise comptes.Refus(429, "Doucement. Attends une minute avant le prochain message.")
    gratuit = client["forfait"] == "gratuit"
    reste = await prendre_essai(client) if gratuit else None
    if gratuit and reste is None:
        raise comptes.Refus(402, f"Tes {comptes.ESSAIS} messages gratuits sont terminés.\nPour Dark Pro ou Dark Premium : @{comptes.CONTACT}")
    if gratuit and reste == comptes.ESSAIS - 1 and not client["relie"]:
        annoncer_connexion({**client, "utilises": 1}, "Nouveau client sur Telegram")

    historique = historiques.setdefault(chat_id, [])
    historiques.move_to_end(chat_id)
    while len(historiques) > 200:
        historiques.popitem(last=False)
    historique.append({"role": "user", "content": texte})
    statut_id = (await dire(chat_id, "Analyse de ton message…")).get("result", {}).get("message_id")
    affiche, derniere_maj, reponse, erreur = "Analyse de ton message", 0.0, "", "Une erreur est survenue."

    async for evenement in avec_battements(run_agent(historique_court(historique), "dark5", client, f"\nL'utilisateur s'appelle : {client['nom']}."), 4):
        if evenement.startswith(":"):
            await tg_api("sendChatAction", chat_id=chat_id, action="typing")
            continue
        entete, corps = evenement.strip().split("\n", 1)
        genre, data = entete.removeprefix("event: "), json.loads(corps.removeprefix("data: "))
        if genre == "image":
            await envoyer_photo(chat_id, data["src"])
        elif genre == "final":
            reponse = data["text"]
        elif genre == "error":
            erreur = data["text"]
        statut = {"etape": data.get("texte"), "activite": data.get("texte"), "reflexion": "Réflexion en cours", "texte": "Rédaction de la réponse"}.get(genre)
        if statut and statut_id and statut != affiche and time.monotonic() - derniere_maj > 1:
            affiche, derniere_maj = statut, time.monotonic()
            await tg_api("editMessageText", chat_id=chat_id, message_id=statut_id, text=statut + "…")

    if statut_id:
        await tg_api("deleteMessage", chat_id=chat_id, message_id=statut_id)
    if reponse:
        historique.append({"role": "assistant", "content": reponse})
        del historique[:-60]
        await send_telegram_reply(chat_id, reponse)
        if reste == 0:
            annoncer_fin(client)
    else:
        historique.pop()
        if gratuit:
            await rendre_essai(client)
        await dire(chat_id, f"{erreur}\n\nAttends une minute, puis renvoie ton message.")


async def envoyer_photo(chat_id: int, source: str) -> None:
    async with httpx.AsyncClient(timeout=60) as client:
        await client.post(f"{API}/sendPhoto", data={"chat_id": str(chat_id)},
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


@asynccontextmanager
async def cycle(app: FastAPI):
    tache = asyncio.create_task(surveiller()) if JETON else None
    yield
    if tache:
        tache.cancel()


def installer(app: FastAPI, run_agent, avec_battements) -> None:
    @app.post("/telegram/webhook")
    async def webhook(request: Request, taches: BackgroundTasks):
        global recus
        if not JETON or request.headers.get("x-telegram-bot-api-secret-token") != SECRET:
            return {"ok": True}  # faux message, ou ancien bot encore relié à cette adresse
        donnees = await request.json()
        if donnees.get("callback_query"):
            taches.add_task(bouton_admin, donnees["callback_query"])
        message = donnees.get("message")
        if message:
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
