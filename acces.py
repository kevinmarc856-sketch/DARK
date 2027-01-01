"""
Accès achetés, énergie (tokens) et demandes envoyées à l'administrateur (forfait, dictée, message).

Énergie : chaque forfait a une réserve de tokens par jour. Elle remonte d'une part égale à chaque heure de recharge
(7 h, 13 h et 19 h, heure d'Haïti : un tiers à chaque fois). Les heures et les limites se changent dans le bot.
Les dates des demandes sont affichées à l'heure de Paris, comme le reste du site.
"""

import os
import math
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import comptes

PARIS = ZoneInfo(os.environ.get("FUSEAU_AFFICHAGE", "").strip() or "Europe/Paris")
HAITI = ZoneInfo(os.environ.get("FUSEAU_ENERGIE", "").strip() or "America/Port-au-Prince")
OBJETS = {"pro": "Dark Pro", "premium": "Dark Premium", "kevin6": "Kevin 6.0", "dictee": "Dictée vocale", "message": "Message"}
STATUTS = {"attente": "En attente", "acceptee": "Acceptée", "refusee": "Refusée", "lue": "Lue"}


# ---------- heures ----------
def heure_paris(quand: datetime | None = None, forme: str = "%d/%m/%Y à %H:%M") -> str:
    return (quand or datetime.now(PARIS)).astimezone(PARIS).strftime(forme)


# ---------- énergie ----------
def heures() -> list[int]:
    return [int(x) for x in str(comptes.REGLAGES["heures"]).split(",")]


def recharges_entre(avant: datetime, apres: datetime) -> int:
    """Combien d'heures de recharge sont passées entre ces deux moments."""
    avant, apres = avant.astimezone(HAITI), apres.astimezone(HAITI)
    liste = heures()
    jours = (apres.date() - avant.date()).days
    if jours > 2:
        return jours * len(liste)
    return sum(avant < datetime.combine(avant.date() + timedelta(days=j), time(h), HAITI) <= apres for j in range(jours + 1) for h in liste)


def prochaine_recharge(maintenant: datetime | None = None) -> datetime:
    maintenant = (maintenant or datetime.now(HAITI)).astimezone(HAITI)
    return min(m for j in (0, 1) for h in heures() if (m := datetime.combine(maintenant.date() + timedelta(days=j), time(h), HAITI)) > maintenant)


def texte_heure(quand: datetime) -> str:
    return f"{quand.astimezone(HAITI).hour} h"


def energie_max(client: dict) -> int:
    """Tokens par jour du forfait. 0 = sans limite."""
    if client["forfait"] == "admin":
        return 0
    return int(comptes.REGLAGES["energie_" + ("gratuit" if client["forfait"] == "base" else client["forfait"])] or 0)


def energie_prise(client: dict, maintenant: datetime | None = None) -> int:
    """Tokens utilisés, une fois les recharges passées retirées."""
    maximum, maintenant = energie_max(client), maintenant or datetime.now(HAITI)
    part = math.ceil(maximum / len(heures()))
    return max(0, min(client["energie_prise"], maximum) - recharges_entre(client["energie_quand"], maintenant) * part)


def energie(client: dict) -> dict:
    maximum = energie_max(client)
    prise = energie_prise(client) if maximum else 0
    return {"max": maximum, "prise": prise, "pourcent": min(100, prise * 100 // maximum) if maximum else 0, "recharge": texte_heure(prochaine_recharge())}


def resume(client: dict) -> dict:
    return {**comptes.resume(client), "energie": energie(client)}


async def prendre_message(client: dict) -> None:
    """Refuse si l'énergie est vide. La dépense est comptée seulement quand la réponse a réussi."""
    e = energie(client)
    if e["max"] and e["prise"] >= e["max"]:
        raise comptes.Refus(402, f"Ton énergie est vide. Elle revient à {e['recharge']}.")


async def consommer(client: dict, tokens: int) -> bool:
    """Retire les tokens. Renvoie True si la réserve vient de se vider."""
    if tokens <= 0:
        return False
    for _ in range(8):  # deux réponses peuvent finir en même temps : on relit, puis on écrit si rien n'a bougé
        lignes = await comptes.sql("SELECT id, forfait, energie_prise, energie_quand FROM dk_clients WHERE id = %s", client["id"])
        if not lignes or not energie_max(lignes[0]):
            return False
        ligne, maximum = lignes[0], energie_max(lignes[0])
        avant = energie_prise(ligne)
        apres = min(maximum, avant + int(tokens))
        if await comptes.sql("""UPDATE dk_clients SET energie_prise = %s, energie_quand = clock_timestamp()
                                WHERE id = %s AND energie_prise = %s AND energie_quand = %s RETURNING id""",
                             apres, client["id"], ligne["energie_prise"], ligne["energie_quand"]):
            return avant < maximum <= apres
    return False


DETAILS = {
    "pro": "IA de code en premier, une recherche et une relecture. Plugins GitHub, Render et Railway. ",
    "premium": "Tout Dark Pro, deux recherches comparées et code vérifié. ",
    "kevin6": "Tout Dark Premium, deux IA comparées et une synthèse claire. ",
}


async def etat(client: dict) -> dict:
    """Tout ce que montre le menu « Accès acheté »."""
    demandes = await comptes.sql("SELECT id, objet, statut, reponse, cree FROM dk_commandes WHERE client = %s ORDER BY id DESC LIMIT 5", client["id"])
    return {
        "acces": [
            {"cle": "dictee", "nom": OBJETS["dictee"], "actif": comptes.dictee_permise(client), "prix": comptes.PRIX["dictee"] or "Incluse",
             "detail": "Parler au lieu d'écrire"},
            *({"cle": cle, "nom": OBJETS[cle], "actif": comptes.RANGS[client["forfait"]] >= comptes.RANGS[cle], "prix": comptes.PRIX[cle] or "Prix sur demande",
               "detail": DETAILS[cle] + texte_limite("energie_" + cle)} for cle in comptes.A_VENDRE),
        ],
        "energie": energie(client),
        "demandes": [{"id": d["id"], "objet": OBJETS.get(d["objet"], d["objet"]), "statut": STATUTS.get(d["statut"], d["statut"]),
                      "reponse": d["reponse"], "date": heure_paris(d["cree"])} for d in demandes],
    }


def texte_limite(cle: str) -> str:
    valeur = int(comptes.REGLAGES[cle] or 0)
    return f"{valeur:,} tokens par jour".replace(",", " ") if valeur else "Énergie sans limite"


# ---------- demandes à l'administrateur ----------
async def creer_demande(client: dict, objet: str, message: str, numero: str = "") -> dict:
    if objet not in OBJETS:
        raise comptes.Refus(400, "Choisis ce que tu veux commander.")
    message = message.strip()[:600]
    if objet in comptes.A_VENDRE and comptes.RANGS[client["forfait"]] >= comptes.RANGS[objet]:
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


async def decider(demande: dict, accepter: bool, forfait: str = "") -> bool:
    """Active ce qui est demandé, ou le forfait choisi par l'administrateur. Renvoie False si un autre clic a déjà traité la demande."""
    objet = forfait if forfait in comptes.A_VENDRE and demande["objet"] in comptes.A_VENDRE else demande["objet"]
    statut = ("lue" if objet == "message" else "acceptee") if accepter else "refusee"
    pris = await comptes.sql("UPDATE dk_commandes SET statut = %s, objet = %s WHERE id = %s AND statut = 'attente' RETURNING id", statut, objet, demande["id"])
    if not pris:
        return False
    if accepter and objet in comptes.A_VENDRE:
        await comptes.sql("""UPDATE dk_clients SET forfait = %s, confirme = TRUE, suspendu = FALSE, energie_prise = 0, energie_quand = now()
                             WHERE id = %s AND forfait <> 'admin'""", objet, demande["client"])
    elif accepter and objet == "dictee":
        await comptes.sql("UPDATE dk_clients SET dictee = TRUE WHERE id = %s", demande["client"])
    return True


async def repondre_demande(ident: int, texte: str) -> None:
    await comptes.sql("UPDATE dk_commandes SET reponse = %s, statut = CASE WHEN objet = 'message' THEN 'lue' ELSE statut END WHERE id = %s",
                      texte.strip()[:600], ident)
