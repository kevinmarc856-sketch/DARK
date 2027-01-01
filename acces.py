"""
Accès achetés : quotas du jour et demandes envoyées à l'administrateur (forfait, dictée, message).

Heures : tout est affiché à l'heure de Paris. Le compteur du jour, lui, suit Istanbul avec un décalage
de 5 heures : une journée commence à 05:00 à Istanbul, soit 03:00 à Paris en hiver et 04:00 en été.
"""

import os
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import comptes

PARIS = ZoneInfo(os.environ.get("FUSEAU_AFFICHAGE", "").strip() or "Europe/Paris")
FUSEAU_QUOTA = ZoneInfo(os.environ.get("FUSEAU_QUOTA", "").strip() or "Europe/Istanbul")
DECALAGE = timedelta(hours=float(os.environ.get("DECALAGE_QUOTA", "").strip() or 5))
OBJETS = {"pro": "Dark Pro", "premium": "Dark Premium", "dictee": "Dictée vocale", "message": "Message"}
STATUTS = {"attente": "En attente", "acceptee": "Acceptée", "refusee": "Refusée", "lue": "Lue"}


# ---------- heures ----------
def heure_paris(quand: datetime | None = None, forme: str = "%d/%m/%Y à %H:%M") -> str:
    return (quand or datetime.now(PARIS)).astimezone(PARIS).strftime(forme)


def jour_quota(maintenant: datetime | None = None) -> date:
    """Jour du compteur, à l'heure d'Istanbul moins le décalage."""
    return ((maintenant or datetime.now(FUSEAU_QUOTA)).astimezone(FUSEAU_QUOTA).replace(tzinfo=None) - DECALAGE).date()


def prochaine_remise(maintenant: datetime | None = None) -> datetime:
    demain = datetime.combine(jour_quota(maintenant) + timedelta(days=1), time()) + DECALAGE
    return demain.replace(tzinfo=FUSEAU_QUOTA).astimezone(PARIS)


# ---------- quotas ----------
def limite_jour(client: dict) -> int:
    """Messages par jour du forfait payant. 0 = sans limite."""
    return int(comptes.REGLAGES.get("limite_" + client["forfait"], 0) or 0)


async def prendre_message(client: dict) -> int | None:
    """Compte un message. Renvoie les essais gratuits restants, ou None pour un forfait payant. Lève Refus s'il n'y en a plus."""
    if client["forfait"] == "gratuit":
        reste = await comptes.prendre_essai(client)
        if reste is None:
            raise comptes.Refus(402, "Tes messages gratuits sont terminés.")
        return reste
    if client["forfait"] != "admin":
        limite = limite_jour(client)
        pris = await comptes.sql("""INSERT INTO dk_usage VALUES (%s, %s, 1) ON CONFLICT (client, jour)
                                    DO UPDATE SET nombre = dk_usage.nombre + 1 WHERE dk_usage.nombre < %s RETURNING nombre""",
                                 client["id"], jour_quota(), limite or 1_000_000)
        if not pris:
            raise comptes.Refus(429, f"Limite du jour atteinte ({limite} messages). Le compteur repart le "
                                     f"{heure_paris(prochaine_remise())}, heure de Paris.")
    return None


async def rendre_message(client: dict) -> None:
    """Une réponse qui échoue ne compte pas."""
    if client["forfait"] == "gratuit":
        await comptes.rendre_essai(client)
    elif client["forfait"] != "admin":
        await comptes.sql("UPDATE dk_usage SET nombre = GREATEST(0, nombre - 1) WHERE client = %s AND jour = %s", client["id"], jour_quota())


async def utilises_aujourdhui(client: dict) -> int:
    lignes = await comptes.sql("SELECT nombre FROM dk_usage WHERE client = %s AND jour = %s", client["id"], jour_quota())
    return lignes[0]["nombre"] if lignes else 0


async def etat(client: dict) -> dict:
    """Tout ce que montre le menu « Accès acheté »."""
    forfait = client["forfait"]
    demandes = await comptes.sql("SELECT id, objet, statut, reponse, cree FROM dk_commandes WHERE client = %s ORDER BY id DESC LIMIT 5", client["id"])
    return {
        "acces": [
            {"cle": "dictee", "nom": OBJETS["dictee"], "actif": comptes.dictee_permise(client), "prix": comptes.PRIX["dictee"] or "Incluse",
             "detail": "Parler au lieu d'écrire"},
            {"cle": "pro", "nom": OBJETS["pro"], "actif": forfait in ("pro", "premium", "admin"), "prix": comptes.PRIX["pro"] or "Prix sur demande",
             "detail": "Code complexe, textes soignés, double recherche web, " + texte_limite("limite_pro")},
            {"cle": "premium", "nom": OBJETS["premium"], "actif": forfait in ("premium", "admin"), "prix": comptes.PRIX["premium"] or "Prix sur demande",
             "detail": "Tout Dark Pro, Kevin 6.0, réflexion approfondie, plus d'images, " + texte_limite("limite_premium")},
        ],
        "limite": limite_jour(client), "utilises": await utilises_aujourdhui(client),
        "remise": heure_paris(prochaine_remise()),
        "demandes": [{"id": d["id"], "objet": OBJETS.get(d["objet"], d["objet"]), "statut": STATUTS.get(d["statut"], d["statut"]),
                      "reponse": d["reponse"], "date": heure_paris(d["cree"])} for d in demandes],
    }


def texte_limite(cle: str) -> str:
    return f"{comptes.REGLAGES[cle]} messages par jour" if comptes.REGLAGES[cle] else "sans limite de messages par jour"


# ---------- demandes à l'administrateur ----------
async def creer_demande(client: dict, objet: str, message: str, numero: str = "") -> dict:
    if objet not in OBJETS:
        raise comptes.Refus(400, "Choisis ce que tu veux commander.")
    message = message.strip()[:600]
    if client["forfait"] == "admin" or (objet == "pro" and client["forfait"] in ("pro", "premium")) or objet == client["forfait"]:
        raise comptes.Refus(400, "Tu as déjà cet accès.")
    if objet == "message" and not message:
        raise comptes.Refus(400, "Écris ton message.")
    if client["numero"].startswith("tg"):
        numero = comptes.nettoyer_numero(numero) if numero.strip() else ""
    else:
        numero = client["numero"]
    return (await comptes.sql("INSERT INTO dk_commandes (client, objet, numero, message) VALUES (%s, %s, %s, %s) RETURNING *",
                              client["id"], objet, numero, message))[0]


async def lire_demande(ident: int) -> tuple[dict, dict] | None:
    demandes = await comptes.sql("SELECT * FROM dk_commandes WHERE id = %s", ident)
    clients = await comptes.sql("SELECT * FROM dk_clients WHERE id = %s", demandes[0]["client"]) if demandes else []
    return (demandes[0], clients[0]) if clients else None


async def demandes_en_attente() -> list[dict]:
    return await comptes.sql("""SELECT d.id, d.objet, c.nom FROM dk_commandes d JOIN dk_clients c ON c.id = d.client
                                WHERE d.statut = 'attente' ORDER BY d.id DESC LIMIT 12""")


async def decider(demande: dict, accepter: bool) -> bool:
    """Active ce qui est demandé. Renvoie False si un autre clic a déjà traité la demande."""
    statut = ("lue" if demande["objet"] == "message" else "acceptee") if accepter else "refusee"
    pris = await comptes.sql("UPDATE dk_commandes SET statut = %s WHERE id = %s AND statut = 'attente' RETURNING id", statut, demande["id"])
    if not pris:
        return False
    if accepter and demande["objet"] in ("pro", "premium"):
        await comptes.sql("""UPDATE dk_clients SET forfait = %s, confirme = TRUE, suspendu = FALSE
                             WHERE id = %s AND forfait <> 'admin'""", demande["objet"], demande["client"])
    elif accepter and demande["objet"] == "dictee":
        await comptes.sql("UPDATE dk_clients SET dictee = TRUE WHERE id = %s", demande["client"])
    return True


async def repondre_demande(ident: int, texte: str) -> None:
    await comptes.sql("UPDATE dk_commandes SET reponse = %s, statut = CASE WHEN objet = 'message' THEN 'lue' ELSE statut END WHERE id = %s",
                      texte.strip()[:600], ident)
