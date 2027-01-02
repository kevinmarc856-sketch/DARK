"""
Ce que la fenêtre « Passer la commande » affiche : montants exacts et moyens de paiement.
Tout se change dans le bot Telegram : « 💰 Prix et paiement ». NatCash et Meru sont toujours là ;
les autres (Binance, MonCash, Zelle…) s'ajoutent avec « 💳 Moyens de paiement ».
"""

import base64
import re
import secrets
from pathlib import Path

import comptes

NOMS = {"pro": "Dark Pro", "premium": "Dark Premium", "kevin6": "Kevin 6.0"}
MAX_MOYENS = 10
DOSSIER = Path(__file__).resolve().parent


def montant(forfait: str) -> tuple[float, int]:
    """(dollars, gourdes) à payer. (0, 0) si le prix n'est pas fixé."""
    dollars = float(comptes.REGLAGES[f"prix_{forfait}"] or 0)
    return dollars, round(dollars * float(comptes.REGLAGES["taux"] or 0))


def en_dollars(x: float) -> str:
    return (f"{x:.0f}" if x == int(x) else f"{x:.2f}".replace(".", ",")) + " $"


def en_gourdes(x: int) -> str:
    return f"{x:,}".replace(",", " ") + " HTG"


def moyens(tous: bool = False) -> list[dict]:
    """Moyens de paiement dans l'ordre affiché. « tous » : avec ceux que l'administrateur a cachés."""
    r = comptes.REGLAGES
    liste = [{"cle": "natcash", "nom": "NatCash", "monnaie": "htg", "valeur": r["natcash"], "note": "Nom affiché : " + r["natcash_nom"]},
             {"cle": "meru", "nom": "Meru", "monnaie": "usd", "valeur": r["meru"], "note": ""}, *r["moyens"]]
    return [{**m, "cache": m["cle"] in r["moyens_caches"]} for m in liste if tous or m["cle"] not in r["moyens_caches"]]


def moyen(cle: str, tous: bool = False) -> dict | None:
    return next((m for m in moyens(tous) if m["cle"] == cle), None)


LONGUEURS = {"nom": (2, 30), "valeur": (3, 200), "note": (0, 160)}


def controler(champ: str, texte: str) -> str:
    """Texte propre pour un moyen de paiement. Lève Refus avec une explication sinon."""
    texte, (mini, maxi) = " ".join((texte or "").split()), LONGUEURS[champ]
    if not mini <= len(texte) <= maxi:
        raise comptes.Refus(400, f"Écris entre {mini} et {maxi} caractères.")
    if champ == "valeur" and "://" in texte and not re.fullmatch(r"https://[\w.-]+\.[a-z]{2,}([/?][^\s<>\"']*)?", texte):
        raise comptes.Refus(400, "Ce lien n'est pas correct. Il doit commencer par https:// et ne pas contenir d'espace.")
    return texte


async def ajouter(nom: str, monnaie: str, valeur: str, note: str) -> dict:
    actuels = comptes.REGLAGES["moyens"]
    if len(actuels) >= MAX_MOYENS:
        raise comptes.Refus(400, f"{MAX_MOYENS} moyens ajoutés au maximum. Supprimes-en un d'abord.")
    if any(m["nom"].lower() == nom.lower() for m in moyens(True)):
        raise comptes.Refus(400, f"{nom} existe déjà. Touche son nom dans la liste pour le modifier.")
    neuf = {"cle": "x" + secrets.token_hex(3), "nom": controler("nom", nom), "monnaie": "htg" if monnaie == "htg" else "usd",
            "valeur": controler("valeur", valeur), "note": controler("note", note)}
    await comptes.garder_reglage("moyens", [*actuels, neuf])
    return neuf


async def changer(cle: str, champ: str, texte: str) -> None:
    neuf = texte if champ == "monnaie" else controler(champ, texte)
    await comptes.garder_reglage("moyens", [{**m, champ: neuf} if m["cle"] == cle else m for m in comptes.REGLAGES["moyens"]])


async def cacher(cle: str) -> None:
    """Cache le moyen, ou le montre de nouveau."""
    caches = comptes.REGLAGES["moyens_caches"]
    await comptes.garder_reglage("moyens_caches", [c for c in caches if c != cle] if cle in caches else [*caches, cle])


async def supprimer(cle: str) -> None:
    await comptes.garder_reglage("moyens", [m for m in comptes.REGLAGES["moyens"] if m["cle"] != cle])
    await comptes.garder_reglage("moyens_caches", [c for c in comptes.REGLAGES["moyens_caches"] if c != cle])
    await garder_qr(None, cle)


async def image_qr(cle: str = "natcash") -> tuple[bytes, str] | None:
    """QR code envoyé par l'administrateur au bot ; pour NatCash, sinon webapp/natcash-qr.png (ou .jpg) s'il existe."""
    lignes = await comptes.sql("SELECT valeur FROM dk_config WHERE cle = %s", "qr_" + cle)
    if lignes:
        return base64.b64decode(lignes[0]["valeur"]), "image/jpeg"
    if cle != "natcash":
        return None
    for fin, genre in ((".png", "image/png"), (".jpg", "image/jpeg"), (".jpeg", "image/jpeg")):
        chemin = DOSSIER / "webapp" / ("natcash-qr" + fin)
        if chemin.is_file():
            return chemin.read_bytes(), genre
    return None


async def garder_qr(image: bytes | None, cle: str = "natcash") -> None:
    if image:
        await comptes.sql("INSERT INTO dk_config VALUES (%s, %s) ON CONFLICT (cle) DO UPDATE SET valeur = EXCLUDED.valeur", "qr_" + cle, base64.b64encode(image).decode())
    else:
        await comptes.sql("DELETE FROM dk_config WHERE cle = %s", "qr_" + cle)


async def infos() -> dict:
    forfaits = []
    for cle, nom in NOMS.items():
        dollars, gourdes = montant(cle)
        forfaits.append({"cle": cle, "nom": nom, "disponible": bool(dollars), "dollars": en_dollars(dollars) if dollars else "",
                         "gourdes": en_gourdes(gourdes) if gourdes else "",
                         # à recopier dans l'application de paiement, sans espace ni monnaie
                         "a_taper": {"htg": str(gourdes), "usd": f"{dollars:.2f}"}})
    return {"forfaits": forfaits, "moyens": [{**m, "lien": m["valeur"].startswith("https://"), "qr": bool(await image_qr(m["cle"]))} for m in moyens()]}


def attendu(forfait: str) -> str:
    dollars, gourdes = montant(forfait)
    return " ou ".join(x for x in (en_gourdes(gourdes) if gourdes else "", en_dollars(dollars) if dollars else "") if x)


def message_admin(forfait: str, cle: str, nom: str, numero: str) -> str:
    (dollars, gourdes), m = montant(forfait), moyen(cle)
    somme = en_gourdes(gourdes) if m["monnaie"] == "htg" else en_dollars(dollars)
    return (f"PREUVE DE PAIEMENT\nMoyen : {m['nom']}\nMontant attendu : {somme}\n"
            f"Nom du payeur : {nom}\nNuméro ou compte du payeur : {numero}\n"
            f"AVANT D'ACCEPTER : ouvre {m['nom']} et vérifie que l'argent est bien arrivé. Une capture peut être fausse.")
