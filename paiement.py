"""
Ce que la fenêtre « Passer la commande » affiche : montants exacts, NatCash, QR code et lien Meru.
Tout se change dans le bot Telegram : « 💰 Prix et paiement ».
"""

import base64
from pathlib import Path

import comptes

NOMS = {"pro": "Dark Pro", "premium": "Dark Premium", "kevin6": "Kevin 6.0"}
MOYENS = {"natcash": "NatCash", "meru": "Meru"}
DOSSIER = Path(__file__).resolve().parent


def montant(forfait: str) -> tuple[float, int]:
    """(dollars, gourdes) à payer. (0, 0) si le prix n'est pas fixé."""
    dollars = float(comptes.REGLAGES[f"prix_{forfait}"] or 0)
    return dollars, round(dollars * float(comptes.REGLAGES["taux"] or 0))


def en_dollars(x: float) -> str:
    return (f"{x:.0f}" if x == int(x) else f"{x:.2f}".replace(".", ",")) + " $"


def en_gourdes(x: int) -> str:
    return f"{x:,}".replace(",", " ") + " HTG"


async def image_qr() -> tuple[bytes, str] | None:
    """QR code envoyé par l'administrateur au bot ; sinon webapp/natcash-qr.png (ou .jpg) s'il existe."""
    lignes = await comptes.sql("SELECT valeur FROM dk_config WHERE cle = 'qr_natcash'")
    if lignes:
        return base64.b64decode(lignes[0]["valeur"]), "image/jpeg"
    for fin, genre in ((".png", "image/png"), (".jpg", "image/jpeg"), (".jpeg", "image/jpeg")):
        chemin = DOSSIER / "webapp" / ("natcash-qr" + fin)
        if chemin.is_file():
            return chemin.read_bytes(), genre
    return None


async def garder_qr(image: bytes | None) -> None:
    if image:
        await comptes.sql("INSERT INTO dk_config VALUES ('qr_natcash', %s) ON CONFLICT (cle) DO UPDATE SET valeur = EXCLUDED.valeur", base64.b64encode(image).decode())
    else:
        await comptes.sql("DELETE FROM dk_config WHERE cle = 'qr_natcash'")


async def infos() -> dict:
    forfaits = []
    for cle, nom in NOMS.items():
        dollars, gourdes = montant(cle)
        forfaits.append({"cle": cle, "nom": nom, "disponible": bool(dollars), "dollars": en_dollars(dollars) if dollars else "",
                         "gourdes": en_gourdes(gourdes) if gourdes else "",
                         # à recopier dans NatCash ou Meru, sans espace ni monnaie
                         "a_taper": {"natcash": str(gourdes), "meru": f"{dollars:.2f}"}})
    return {"forfaits": forfaits, "natcash": {"numero": comptes.REGLAGES["natcash"], "nom": comptes.REGLAGES["natcash_nom"], "qr": bool(await image_qr())},
            "meru": comptes.REGLAGES["meru"]}


def attendu(forfait: str) -> str:
    dollars, gourdes = montant(forfait)
    return " ou ".join(x for x in (en_gourdes(gourdes) if gourdes else "", en_dollars(dollars) if dollars else "") if x)


def message_admin(forfait: str, moyen: str, nom: str, numero: str) -> str:
    dollars, gourdes = montant(forfait)
    somme = en_gourdes(gourdes) if moyen == "natcash" else en_dollars(dollars)
    return (f"PREUVE DE PAIEMENT\nMoyen : {MOYENS[moyen]}\nMontant attendu : {somme}\n"
            f"Nom du payeur : {nom}\nNuméro du payeur : {numero}\n"
            f"AVANT D'ACCEPTER : ouvre {MOYENS[moyen]} et vérifie que l'argent est bien arrivé. Une capture peut être fausse.")
