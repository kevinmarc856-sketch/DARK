"""
Voix humaine avec Gemini (Google), facultative : elle s'active si GEMINI_API_KEY est dans Render.
Le quota gratuit de Google est petit. Quand il est fini, la page repasse seule à la voix du téléphone.
"""

import base64
import os
import re
import time

import httpx

CLE = os.environ.get("GEMINI_API_KEY", "").strip(" \n\t\"'")
ADRESSE = "https://generativelanguage.googleapis.com/v1beta/interactions"
MODELES = ("gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts")
MAXIMUM = 1500   # caractères par demande

# Voix du site -> (voix de Gemini, façon de parler)
VOIX = {
    "homme2": ("Algenib", "homme à la voix grave, orgueilleux, froid et sûr de lui, débit un peu rapide, respirations naturelles entre les phrases"),
    "homme": ("Charon", "homme posé, sérieux et hautain, débit normal à rapide, respirations naturelles"),
    "ami": ("Fenrir", "homme énergique et sûr de lui, débit rapide, ton moqueur"),
    "femme": ("Kore", "femme à la voix ferme et supérieure, débit un peu rapide, respirations naturelles"),
    "femme2": ("Achernar", "femme à la voix douce et calme, légèrement hautaine, respirations naturelles"),
}
_repos: dict[str, float] = {}   # modèle -> heure jusqu'à laquelle on ne l'appelle plus


class VoixIndisponible(Exception):
    pass


def _trouver_son(donnees) -> bytes | None:
    """Cherche le morceau audio dans la réponse de Google."""
    if isinstance(donnees, dict):
        if isinstance(donnees.get("data"), str) and len(donnees["data"]) > 200:
            return base64.b64decode(donnees["data"])
        donnees = list(donnees.values())
    if isinstance(donnees, list):
        for x in donnees:
            son = _trouver_son(x)
            if son:
                return son
    return None


def _respirer(texte: str) -> str:
    """Ajoute un souffle toutes les deux phrases et une pause entre les paragraphes."""
    paragraphes = []
    for p in filter(None, (x.strip() for x in texte.replace("<", " ").replace(">", " ").splitlines())):
        phrases = re.split(r"(?<=[.!?…])\s+", p)
        paragraphes.append(" ".join(("<breath> " if i and i % 2 == 0 else "") + x for i, x in enumerate(phrases)))
    return "\n<short pause> ".join(paragraphes)


async def parler(client: httpx.AsyncClient, texte: str, voix: str) -> bytes:
    """Renvoie un fichier WAV, ou lève VoixIndisponible."""
    if not CLE:
        raise VoixIndisponible("clé absente")
    nom, style = VOIX.get(voix, VOIX["homme2"])
    probleme = "quota du jour utilisé"
    for modele in MODELES:
        if _repos.get(modele, 0) > time.monotonic():
            continue
        try:
            res = await client.post(ADRESSE, headers={"x-goog-api-key": CLE}, timeout=45, json={
                "model": modele,
                "input": [{"type": "user_input", "content": [{"type": "text", "text": _respirer(texte[:MAXIMUM]),
                                                              "annotations": [{"type": "speech_metadata", "style": style}]}]}],
                "response_format": {"type": "audio"},
                "generation_config": {"speech_config": [{"voice": nom}]}})
            if res.status_code == 200:
                son = _trouver_son(res.json())
                if son and son[:4] == b"RIFF":
                    return son
                probleme = "réponse sans audio"
            else:
                probleme = f"Google a répondu {res.status_code}"
                _repos[modele] = time.monotonic() + (1800 if res.status_code in (401, 403, 404, 429) else 60)
        except (httpx.HTTPError, ValueError) as e:
            probleme = type(e).__name__
            _repos[modele] = time.monotonic() + 60
    raise VoixIndisponible(probleme)
