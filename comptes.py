"""
DARK KEVIN — comptes clients dans PostgreSQL : nom, numéro WhatsApp, code personnel, forfait.

Les tables commencent par « dk_ » et ne touchent pas à celles de l'ancienne version.
Les conversations ne sont PAS enregistrées ici : elles restent dans le navigateur du client.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections import OrderedDict

import psycopg
from psycopg.rows import dict_row

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip().strip("\"'")
ADMIN_CODE = os.environ.get("ADMIN_CODE", "").strip()


def _nombre(texte: str) -> float | None:
    trouve = re.search(r"\d+(?:[.,]\d+)?", (texte or "").replace(" ", ""))
    return float(trouve[0].replace(",", ".")) if trouve else None


# Réglages du site, modifiables depuis le bot Telegram ou le site. Les variables de Render
# donnent seulement la valeur de départ : ensuite, c'est la base de données qui compte.
REGLAGES = {
    "prix_pro": _nombre(os.environ.get("PRIX_PRO", "")),
    "prix_premium": _nombre(os.environ.get("PRIX_PREMIUM", "")),
    "taux": _nombre(os.environ.get("TAUX", "")),        # gourdes pour 1 dollar
    "essais": int(_nombre(os.environ.get("ESSAIS", "")) or 10),
    "paiement": os.environ.get("PAIEMENT", "").strip(),
    "contact": (os.environ.get("TELEGRAM_CONTACT") or "inocsene").strip().lstrip("@"),
    "nom_ia": (os.environ.get("NOM_IA") or "Dark Kevin").strip()[:30],
    "limite_pro": int(_nombre(os.environ.get("LIMITE_PRO", "")) or 0),          # messages par jour, 0 = sans limite
    "limite_premium": int(_nombre(os.environ.get("LIMITE_PREMIUM", "")) or 0),
    "limite_base": int(_nombre(os.environ.get("LIMITE_BASE", "20")) or 0),      # accès de base : dark4.4 et dark5.6 sans essais
    "prix_dictee": _nombre(os.environ.get("PRIX_DICTEE", "")),                  # 0 = dictée offerte à tous
}
LIMITES = {"prix_pro": (0, 10_000), "prix_premium": (0, 10_000), "prix_dictee": (0, 10_000), "taux": (0, 100_000),
           "essais": (0, 1_000), "limite_pro": (0, 10_000), "limite_premium": (0, 10_000), "limite_base": (0, 10_000)}
ENTIERS = ("essais", "limite_pro", "limite_premium", "limite_base")
CONTACT, ESSAIS, PAIEMENT, NOM_IA, PRIX = "", 10, "", "", {}

# Versions proposées sur le site. « forfait » : le premier forfait qui y donne droit ; il ajoute la couronne.
# Pour changer un nom sans toucher au code : NOMS_VERSIONS="dark4=dark4.4, dark5=dark5.6, beau=dark beau"
VERSIONS = {
    "dark40": {"nom": "Dark 4", "texte": "Le plus rapide, pour les réponses courtes", "forfait": ""},
    "dark4": {"nom": "dark4.4", "texte": "Rapide, pour les questions courantes", "forfait": ""},
    "dark5": {"nom": "dark5.6", "texte": "Plus précis, reconnaît les questions de code", "forfait": ""},
    "beau": {"nom": "dark beau", "texte": "Textes soignés et bien présentés", "forfait": "pro"},
    "pro": {"nom": "Dark Pro", "texte": "Code complexe et longs projets", "forfait": "pro"},
    "premium": {"nom": "Dark Premium", "texte": "Réflexion et recherche approfondies", "forfait": "premium"},
    "kevin6": {"nom": "Kevin 6.0", "texte": "Le plus exigeant : il vérifie et corrige avant de répondre", "forfait": "premium"},
}
for _paire in os.environ.get("NOMS_VERSIONS", "").split(","):
    _cle_version, _, _nom_version = _paire.partition("=")
    if _cle_version.strip() in VERSIONS and _nom_version.strip():
        VERSIONS[_cle_version.strip()]["nom"] = _nom_version.strip()[:30]


def texte_prix(dollars: float | None) -> str:
    if not dollars:
        return ""
    gourdes = f" ({round(dollars * REGLAGES['taux']):,} gourdes)".replace(",", " ") if REGLAGES["taux"] else ""
    return f"{dollars:g} ${gourdes}"


def _publier() -> None:
    """Recopie les réglages dans les noms utilisés par le reste du programme."""
    global CONTACT, ESSAIS, PAIEMENT, NOM_IA, PRIX
    CONTACT, ESSAIS, PAIEMENT, NOM_IA = REGLAGES["contact"], int(REGLAGES["essais"]), REGLAGES["paiement"], REGLAGES["nom_ia"]
    PRIX = {cle: texte_prix(REGLAGES["prix_" + cle]) for cle in ("pro", "premium", "dictee")}


_publier()

# Forfait -> versions autorisées et messages par minute
FORFAITS = {
    "gratuit": {"versions": ("dark40", "dark4", "dark5"), "minute": 8},
    "base": {"versions": ("dark4", "dark5"), "minute": 8},
    "pro": {"versions": ("dark40", "dark4", "dark5", "beau", "pro"), "minute": 15},
    "premium": {"versions": ("dark40", "dark4", "dark5", "beau", "pro", "premium", "kevin6"), "minute": 30},
    "admin": {"versions": ("dark40", "dark4", "dark5", "beau", "pro", "premium", "kevin6"), "minute": 60},
}
PAYANTS = ("pro", "premium", "admin")
COOKIE = "dk"
ECHECS_MAX = 5
BLOCAGE = "15 minutes"


class Refus(Exception):
    """Erreur à montrer au client."""
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# ---------- base de données ----------
TABLES = """
CREATE TABLE IF NOT EXISTS dk_config (cle TEXT PRIMARY KEY, valeur TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS dk_clients (
    id BIGSERIAL PRIMARY KEY,
    nom TEXT NOT NULL,
    numero TEXT NOT NULL UNIQUE,
    code TEXT NOT NULL,
    forfait TEXT NOT NULL DEFAULT 'gratuit',
    utilises INTEGER NOT NULL DEFAULT 0,
    confirme BOOLEAN NOT NULL DEFAULT FALSE,
    suspendu BOOLEAN NOT NULL DEFAULT FALSE,
    version INTEGER NOT NULL DEFAULT 1,
    echecs INTEGER NOT NULL DEFAULT 0,
    bloque_jusqua TIMESTAMPTZ,
    cree TIMESTAMPTZ NOT NULL DEFAULT now(),
    vu TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE dk_clients ADD COLUMN IF NOT EXISTS dictee BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS bonus INTEGER NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS dk_usage (
    client BIGINT NOT NULL REFERENCES dk_clients (id) ON DELETE CASCADE,
    jour DATE NOT NULL, nombre INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (client, jour)
);
DELETE FROM dk_usage WHERE jour < current_date - 40;
CREATE TABLE IF NOT EXISTS dk_commandes (
    id BIGSERIAL PRIMARY KEY,
    client BIGINT NOT NULL REFERENCES dk_clients (id) ON DELETE CASCADE,
    objet TEXT NOT NULL, numero TEXT NOT NULL DEFAULT '', message TEXT NOT NULL DEFAULT '',
    statut TEXT NOT NULL DEFAULT 'attente', reponse TEXT NOT NULL DEFAULT '',
    cree TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""
_verrou = threading.Lock()
_connexion = None
_cle: bytes | None = None


def _executer(sql: str, valeurs: tuple = ()) -> list[dict]:
    global _connexion, _cle
    if not DATABASE_URL:
        raise Refus(503, "DATABASE_URL manque dans Render > Environment.")
    with _verrou:
        for essai in (1, 2):
            try:
                if _connexion is None or _connexion.closed:
                    _connexion = psycopg.connect(DATABASE_URL, autocommit=True, connect_timeout=10, row_factory=dict_row)
                    for table in filter(str.strip, TABLES.split(";")):
                        _connexion.execute(table)
                    _connexion.execute("INSERT INTO dk_config VALUES ('cle', %s) ON CONFLICT DO NOTHING", (secrets.token_hex(32),))
                    _cle = _connexion.execute("SELECT valeur FROM dk_config WHERE cle = 'cle'").fetchall()[0]["valeur"].encode()
                    for ligne in _connexion.execute("SELECT cle, valeur FROM dk_config WHERE cle LIKE 'reglage_%'").fetchall():
                        if ligne["cle"][8:] in REGLAGES:
                            REGLAGES[ligne["cle"][8:]] = json.loads(ligne["valeur"])
                    _publier()
                curseur = _connexion.execute(sql, valeurs)
                return curseur.fetchall() if curseur.description else []
            except (psycopg.OperationalError, psycopg.InterfaceError):
                _connexion = None  # connexion coupée après une période calme : on se reconnecte une fois
                if essai == 2:
                    raise Refus(503, "La base de données ne répond pas. Vérifie DATABASE_URL et que la base n'a pas expiré.")
    return []


async def sql(requete: str, *valeurs) -> list[dict]:
    return await asyncio.to_thread(_executer, requete, valeurs)


# ---------- protection contre les abus ----------
_compteurs: "OrderedDict[str, tuple[float, int]]" = OrderedDict()


def depasse(cle: str, maximum: int, duree: float) -> bool:
    maintenant = time.monotonic()
    fin, n = _compteurs.get(cle, (0.0, 0))
    if maintenant > fin:
        fin, n = maintenant + duree, 0
    _compteurs[cle] = (fin, n + 1)
    _compteurs.move_to_end(cle)
    while len(_compteurs) > 5000:
        _compteurs.popitem(last=False)
    return n + 1 > maximum


# ---------- inscription et connexion ----------
def nettoyer_numero(texte: str) -> str:
    chiffres = re.sub(r"\D", "", texte or "").removeprefix("00")
    if len(chiffres) == 8:  # numéro haïtien écrit sans l'indicatif
        chiffres = "509" + chiffres
    if not 10 <= len(chiffres) <= 15:
        raise Refus(400, "Numéro incorrect. Écris-le avec l'indicatif du pays, ex. +509 00 00 00 00.")
    return chiffres


def verifier_format_code(code: str) -> str:
    code = (code or "").strip()
    if not re.fullmatch(r"\d{6}", code):
        raise Refus(400, "Ton code personnel doit avoir 6 chiffres.")
    if len(set(code)) == 1 or code in "01234567890" or code in "9876543210":
        raise Refus(400, "Ce code est trop facile à deviner. Choisis-en un autre.")
    return code


def _hacher(code: str, sel: str | None = None) -> str:
    sel = sel or secrets.token_hex(16)
    return sel + ":" + hashlib.scrypt(code.encode(), salt=bytes.fromhex(sel), n=2**14, r=8, p=1).hex()


async def inscrire(nom: str, numero: str, code: str) -> dict:
    nom = " ".join((nom or "").split())[:40]
    if len(nom) < 2:
        raise Refus(400, "Écris ton nom.")
    numero, code = nettoyer_numero(numero), verifier_format_code(code)
    empreinte = await asyncio.to_thread(_hacher, code)
    lignes = await sql("INSERT INTO dk_clients (nom, numero, code) VALUES (%s, %s, %s) ON CONFLICT (numero) DO NOTHING RETURNING *",
                       nom, numero, empreinte)
    if not lignes:
        raise Refus(409, "Ce numéro a déjà un compte. Choisis « Se connecter ».")
    return lignes[0]


async def connecter(numero: str, code: str) -> dict:
    lignes = await sql("SELECT *, (bloque_jusqua IS NOT NULL AND bloque_jusqua > now()) AS bloque FROM dk_clients WHERE numero = %s",
                       nettoyer_numero(numero))
    if lignes and lignes[0]["bloque"]:
        raise Refus(429, "Trop de codes faux. Réessaie dans 15 minutes.")
    client = lignes[0] if lignes else None
    attendu = client["code"] if client else _hacher("000000", "00" * 16)
    recu = await asyncio.to_thread(_hacher, (code or "").strip(), attendu.split(":")[0])
    if not client or not hmac.compare_digest(recu, attendu):
        if client:
            await sql(f"""UPDATE dk_clients SET echecs = (echecs + 1) %% {ECHECS_MAX},
                          bloque_jusqua = CASE WHEN echecs + 1 >= {ECHECS_MAX} THEN now() + interval '{BLOCAGE}' ELSE NULL END
                          WHERE id = %s""", client["id"])
        raise Refus(401, "Numéro ou code incorrect.")
    await sql("UPDATE dk_clients SET echecs = 0, bloque_jusqua = NULL WHERE id = %s", client["id"])
    return client


def _signer(texte: str) -> str:
    return hmac.new(_cle, texte.encode(), hashlib.sha256).hexdigest()


def creer_cookie(client: dict) -> str:
    corps = base64.urlsafe_b64encode(json.dumps([client["id"], client["version"]]).encode()).decode().rstrip("=")
    return f"{corps}.{_signer(corps)}"


async def client_du_cookie(valeur: str | None) -> dict | None:
    corps, _, signature = (valeur or "").partition(".")
    if not corps or not signature.isascii():
        return None
    if _cle is None:
        await sql("SELECT 1")
    if not hmac.compare_digest(signature, _signer(corps)):
        return None
    ident, version = json.loads(base64.urlsafe_b64decode(corps + "=" * (-len(corps) % 4)))
    # « retour » est vrai si le client n'était pas venu depuis une heure
    lignes = await sql("""UPDATE dk_clients c SET vu = now() FROM (SELECT vu AS avant FROM dk_clients WHERE id = %s) a
                          WHERE c.id = %s AND c.version = %s RETURNING c.*, (a.avant < now() - interval '1 hour') AS retour""",
                       ident, ident, version)
    return lignes[0] if lignes else None


def numero_lisible(numero: str) -> str:
    """Les comptes créés depuis Telegram n'ont pas de numéro : leur identifiant commence par « tg »."""
    return "Compte Telegram" if numero.startswith("tg") else "+" + numero


def dictee_permise(client: dict) -> bool:
    """La dictée est offerte à tous tant qu'elle n'a pas de prix."""
    return not REGLAGES["prix_dictee"] or client["dictee"] or client["forfait"] in PAYANTS


def total_essais(client: dict) -> int:
    """Essais offerts à tous, plus ceux que l'administrateur a ajoutés (ou retirés) à ce client."""
    return max(0, ESSAIS + client["bonus"])


def essais_restants(client: dict) -> int:
    return max(0, total_essais(client) - client["utilises"])


def resume(client: dict) -> dict:
    return {"nom": client["nom"], "numero": numero_lisible(client["numero"]), "forfait": client["forfait"], "confirme": client["confirme"],
            "essais": total_essais(client), "restants": essais_restants(client), "versions": FORFAITS[client["forfait"]]["versions"],
            "dictee": dictee_permise(client)}


# ---------- essais ----------
async def prendre_essai(client: dict) -> int | None:
    """Compte un message gratuit et renvoie combien il en reste ensuite. None s'il n'y en avait plus."""
    lignes = await sql("UPDATE dk_clients SET utilises = utilises + 1 WHERE id = %s AND utilises < %s + bonus RETURNING utilises, bonus",
                       client["id"], ESSAIS)
    return essais_restants(lignes[0]) if lignes else None


async def rendre_essai(client: dict) -> None:
    await sql("UPDATE dk_clients SET utilises = GREATEST(0, utilises - 1) WHERE id = %s", client["id"])


# ---------- administrateur ----------
def code_admin_bon(code: str) -> bool:
    if len(ADMIN_CODE) < 12:
        raise Refus(503, "ADMIN_CODE manque dans Render, ou il a moins de 12 caractères.")
    return hmac.compare_digest((code or "").strip().encode(), ADMIN_CODE.encode())


async def devenir_admin(client: dict, code: str) -> dict:
    if not code_admin_bon(code):
        raise Refus(400, "Ce code n'est pas valable.")
    return (await sql("UPDATE dk_clients SET forfait = 'admin', confirme = TRUE WHERE id = %s RETURNING *", client["id"]))[0]


def controler_reglage(cle: str, valeur: str) -> float | int | str:
    """Renvoie la valeur propre d'un réglage. Lève Refus avec une explication si elle ne va pas."""
    valeur = " ".join((valeur or "").split())
    if cle in LIMITES:
        nombre, (mini, maxi) = _nombre(valeur), LIMITES[cle]
        if nombre is None or valeur.startswith("-") or not mini <= nombre <= maxi:
            raise Refus(400, f"Écris un nombre entre {mini} et {maxi}. Exemple : 5")
        nouveau: float | int | str = int(nombre) if cle in ENTIERS else nombre
    elif cle == "paiement":
        nouveau = valeur[:200]
    elif cle == "nom_ia":
        nouveau = valeur[:30]
        if len(nouveau) < 2 or re.search(r"[<>*_`{}\[\]]", nouveau):
            raise Refus(400, "Écris un nom de 2 à 30 caractères, sans symbole. Exemple : Da Vinci")
    elif cle == "contact":
        nouveau = re.sub(r"^(https?://)?t\.me/", "", valeur).lstrip("@")
        if not re.fullmatch(r"[A-Za-z]\w{3,31}", nouveau):
            raise Refus(400, "Écris un nom d'utilisateur Telegram. Exemple : @monpseudo")
    else:
        raise Refus(400, "Réglage inconnu.")
    return nouveau


async def modifier_reglage(cle: str, valeur: str) -> None:
    nouveau = controler_reglage(cle, valeur)
    await sql("INSERT INTO dk_config VALUES (%s, %s) ON CONFLICT (cle) DO UPDATE SET valeur = EXCLUDED.valeur",
              "reglage_" + cle, json.dumps(nouveau))
    REGLAGES[cle] = nouveau
    _publier()


async def liste_clients(recherche: str) -> dict:
    motif = "%" + re.sub(r"[%_\\]", "", recherche or "") + "%"
    lignes = await sql("""SELECT id, nom, numero, forfait, utilises, bonus, confirme, suspendu, dictee, to_char(cree, 'DD/MM/YYYY') AS cree
                          FROM dk_clients WHERE nom ILIKE %s OR numero LIKE %s ORDER BY id DESC LIMIT 100""", motif, motif)
    total = await sql("SELECT count(*) AS n, count(*) FILTER (WHERE forfait IN ('pro', 'premium')) AS payants FROM dk_clients")
    for ligne in lignes:
        ligne["restants"] = essais_restants(ligne)
    return {"clients": lignes, "total": total[0]["n"], "payants": total[0]["payants"]}


async def modifier_client(ident: int, action: str, valeur: str) -> dict:
    if action == "forfait" and valeur in ("gratuit", "base", "pro", "premium"):
        lignes = await sql("UPDATE dk_clients SET forfait = %s, confirme = TRUE, suspendu = FALSE WHERE id = %s AND forfait <> 'admin' RETURNING id", valeur, ident)
    elif action == "bonus":  # le client aura bien ce nombre de messages en plus, même s'il a tout utilisé
        nombre = _nombre(valeur)
        if not nombre or not 1 <= nombre <= 1000:
            raise Refus(400, "Écris un nombre entre 1 et 1000. Exemple : 20")
        lignes = await sql("""UPDATE dk_clients SET bonus = GREATEST(utilises, %s + bonus) + %s - %s, forfait = 'gratuit', suspendu = FALSE
                              WHERE id = %s AND forfait IN ('gratuit', 'base') RETURNING id""", ESSAIS, int(nombre), ESSAIS, ident)
    elif action == "sans_essais":
        lignes = await sql("UPDATE dk_clients SET bonus = utilises - %s WHERE id = %s AND forfait = 'gratuit' RETURNING id", ESSAIS, ident)
    elif action == "deconnecter":  # les pages ouvertes du site ne sont plus reconnues
        lignes = await sql("UPDATE dk_clients SET version = version + 1 WHERE id = %s AND forfait <> 'admin' RETURNING id", ident)
    elif action == "confirme":
        lignes = await sql("UPDATE dk_clients SET confirme = TRUE WHERE id = %s RETURNING id", ident)
    elif action == "dictee":
        lignes = await sql("UPDATE dk_clients SET dictee = NOT dictee WHERE id = %s RETURNING id", ident)
    elif action == "suspendu":
        lignes = await sql("UPDATE dk_clients SET suspendu = NOT suspendu WHERE id = %s AND forfait <> 'admin' RETURNING id", ident)
    elif action == "refuse":
        lignes = await sql("UPDATE dk_clients SET suspendu = TRUE WHERE id = %s AND forfait <> 'admin' RETURNING id", ident)
    elif action == "code":  # code oublié : l'ancien est annulé et le client est déconnecté partout
        nouveau = f"{secrets.randbelow(10**6):06d}"
        lignes = await sql("""UPDATE dk_clients SET code = %s, version = version + 1, echecs = 0, bloque_jusqua = NULL
                              WHERE id = %s AND forfait <> 'admin' RETURNING id""", await asyncio.to_thread(_hacher, nouveau), ident)
        if lignes:
            return {"ok": True, "code": nouveau}
    else:
        raise Refus(400, "Action inconnue.")
    if not lignes:
        raise Refus(404, "Client introuvable, ou c'est un administrateur.")
    return {"ok": True}
