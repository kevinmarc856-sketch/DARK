"""
Serveur du site : chat en direct, comptes clients, recherche web, code, images et dictée.
Plusieurs services d'IA se relaient : Groq, Mistral, OpenRouter, Cloudflare, Gemini, Cerebras, et d'autres si leur clé est là. Une clé absente ou en panne est sautée.
Les variables d'environnement sont expliquées dans LISEZ-MOI.md.
"""

import base64
import hashlib
import os
import re
import sys
import json
import time
import secrets
import shutil
import socket
import asyncio
import ipaddress
import logging
import tempfile
from collections import deque
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import httpx
from bs4 import BeautifulSoup
from fastapi import FastAPI, Request, Response, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

import acces
import application
import comptes
import fichiers
import paiement
import plugins
import reponses
import robot
import voix
from prompts import (PROMPT_CODE, PROMPT_CONTINUER, PROMPT_IMAGE, PROMPT_IMAGE_VERS_PROMPT, PROMPT_KEVIN, PROMPT_PLUGINS, PROMPT_RECHERCHES,
                     PROMPT_RELECTURE, PROMPT_RESULTATS, PROMPT_RESUME, PROMPT_RESUME_DETAILS, PROMPT_SYNTHESE,
                     REGLES_IMAGES, SYSTEM_PROMPT)

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")

# ==================== CONFIGURATION ====================
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "").strip()
GROQ_API_KEY = (os.environ.get("GROQ_API_KEY") or os.environ.get("GROQ_ID_KEY", "")).strip(" \n\t\"'")
MISTRAL_API_KEY = os.environ.get("MISTRAL_API_KEY", "").strip(" \n\t\"'")
CLOUDFLARE_ACCOUNT_ID = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip(" \n\t\"'")
CLOUDFLARE_API_TOKEN = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip(" \n\t\"'")
CLOUDFLARE = bool(CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN)
IMAGES_ACTIVES = CLOUDFLARE   # Cloudflare est le seul des trois à créer des images gratuitement
AUDIO_ACTIF = bool(GROQ_API_KEY) or CLOUDFLARE
SERPER_API_KEY = os.environ.get("SERPER_API_KEY", "").strip(" \n\t\"'")  # facultatif : vrais résultats de Google
TAVILY_API_KEY = os.environ.get("TAVILY_API_KEY", "").strip(" \n\t\"'")  # facultatif : recherche web faite pour les IA
IMAGES_PAR_JOUR = {"gratuit": 3, "base": 3, "pro": 15, "premium": 30, "kevin6": 50, "admin": 100}
MAX_AUDIO = 15_000_000       # octets, environ 10 minutes de voix
MODEL_RAPIDE = os.environ.get("MODEL_RAPIDE", "nvidia/nemotron-3.5-super-vl:free").strip()
MODEL_PRIMARY = os.environ.get("MODEL_PRIMARY", "particle-ai/particle-1:free").strip()
MODEL_FALLBACK = os.environ.get("MODEL_FALLBACK", "z-ai/glm-5.3:free").strip()
# IA payantes d'OpenRouter, pour les forfaits payants. Vide = aucune dépense. Exemple : MODELES_CREDITS=z-ai/glm-5.4
MODELES_CREDITS = [m.strip() for m in os.environ.get("MODELES_CREDITS", "").split(",") if m.strip()]
# NVIDIA offre ces IA pour des essais, pas pour un service vendu : elles répondent seulement à l'administrateur
NVIDIA_API_KEY = os.environ.get("NVIDIA_API_KEY", "").strip(" \n\t\"'")
MODELES_NVIDIA = ["nvidia:" + m.strip() for m in (os.environ.get("MODELES_NVIDIA", "").strip()
                  or "z-ai/glm-5.3-flash,moonshotai/kimi-k3.1-pro,nvidia/nemotron-3-ultra-550b-a55b").split(",") if m.strip()]
NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"


def _cle(nom: str) -> str:
    return os.environ.get(nom, "").strip(" \n\t\"'")


# Autres IA, toutes au même format. Service -> (clé, adresse, modèle). MODEL_... dans Render change le modèle
AUTRES = {
    "gemini": (_cle("GEMINI_API_KEY"), "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", _cle("MODEL_GEMINI") or "gemini-3.8-flash"),
    "cerebras": (_cle("CEREBRAS_API_KEY"), "https://api.cerebras.ai/v1/chat/completions", _cle("MODEL_CEREBRAS") or "qwen-3.8-27b"),
    "claude": (_cle("ANTHROPIC_API_KEY"), "https://api.anthropic.com/v1/chat/completions", _cle("MODEL_CLAUDE") or "claude-haiku-5-5"),
    "openai": (_cle("OPENAI_API_KEY"), "https://api.openai.com/v1/chat/completions", _cle("MODEL_OPENAI") or "gpt-6-luna"),
    "deepseek": (_cle("DEEPSEEK_API_KEY"), "https://api.deepseek.com/chat/completions", _cle("MODEL_DEEPSEEK") or "deepseek-flash"),
    "kimi": (_cle("MOONSHOT_API_KEY"), "https://api.moonshot.ai/v1/chat/completions", _cle("MODEL_KIMI") or "kimi-k3.1-pro"),
}
CLES_AUTRES = {"gemini": "GEMINI_API_KEY", "cerebras": "CEREBRAS_API_KEY", "claude": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY",
               "deepseek": "DEEPSEEK_API_KEY", "kimi": "MOONSHOT_API_KEY"}
GEMINI, CEREBRAS = "gemini:" + AUTRES["gemini"][2], "cerebras:" + AUTRES["cerebras"][2]
# Ces quatre-là coûtent de l'argent à chaque réponse : pour toi seul, sauf si IA_PAYANTES=clients (forfaits payants)
IA_A_PAYER = ("claude", "openai", "deepseek", "kimi")
IA_POUR_CLIENTS = ("claude", "openai", "deepseek")  # Kimi reste pour toi : grand modèle, plus cher
IA_PAYANTES_CLIENTS = _cle("IA_PAYANTES").lower() == "clients"
MODEL_DERNIER_RECOURS = "openrouter/free"  # OpenRouter choisit lui-même un modèle gratuit disponible
# Modèles chez Groq (préfixe « groq: »), utilisés seulement si GROQ_API_KEY est définie
GROQ_TEXTE = ("groq:openai/gpt-oss-120b", "groq:openai/gpt-oss-20b")
# Modèle chez Mistral (préfixe « mistral: ») : texte, code et photos
MISTRAL = "mistral:" + (os.environ.get("MODEL_MISTRAL", "").strip() or "mistral-small-latest")
# Modèles chez Cloudflare (préfixe « cf: ») : en secours, car leur quota gratuit sert aussi aux images
CF_TEXTE = "cf:" + (os.environ.get("MODEL_CLOUDFLARE", "").strip() or "@cf/zai-org/glm-4.7-flash")
CF_PHOTO = "cf:@cf/google/gemma-4-26b-a4b-it"
GROQ_PHOTO = "groq:qwen/qwen3.8-27b"
GROQ_MAX_PHOTOS = 3
GROQ_TOKENS_MINUTE = 7600    # la limite gratuite est de 8000 tokens par minute, question comprise
# Modèles gratuits d'OpenRouter capables de lire une photo
MODELES_PHOTO = ("nvidia/nemotron-3.5-super-vl:free", "google/gemma-4-26b-a4b-it:free",
                 "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free")

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MISTRAL_URL = "https://api.mistral.ai/v1/chat/completions"
TAVILY_URL = "https://api.tavily.com/search"
SERPER_URL = "https://google.serper.dev/search"
GROQ_AUDIO_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
CLOUDFLARE_URL = "https://api.cloudflare.com/client/v4/accounts/{compte}/ai/run/@cf/black-forest-labs/flux-1-schnell"
CLOUDFLARE_CHAT_URL = "https://api.cloudflare.com/client/v4/accounts/{compte}/ai/v1/chat/completions"
CLOUDFLARE_AUDIO_URL = "https://api.cloudflare.com/client/v4/accounts/{compte}/ai/run/@cf/openai/whisper-large-v3-turbo"
LANGUES_AUDIO = {"fr", "en", "es", "ht", "pt", "de", "it", "nl", "ar", "tr", "ru", "hi", "zh", "ja", "ko"}

MAX_IMAGES_PER_MESSAGE = 5
MAX_TOURS_OUTILS = 6         # nombre maximum d'allers-retours avec les outils
MAX_TOURS_PRO = 10           # pour Dark Pro Max
MAX_TOURS_PLUGINS = 25       # lire, écrire, tester, corriger : il faut plus d'étapes
MAX_CONTINUATIONS = 4        # si une réponse est coupée par le modèle, on la fait continuer
SILENCE_MAX = 60             # secondes sans rien recevoir au milieu d'une réponse
ATTENTE_RAPIDE = 7           # secondes pour commencer à répondre, sinon on change de modèle
ATTENTE_CODE = 15
ATTENTE_PHOTO = 20           # lire une image prend plus de temps
PAUSE_PANNE = 600            # un modèle en panne est mis de côté pendant 10 minutes
COMPRESSION_SEUIL = 160_000  # taille (en caractères) à partir de laquelle on compresse
COMPRESSION_GARDE = 50_000   # taille des messages récents gardés mot pour mot

en_panne: dict[str, float] = {}  # modèle -> heure jusqu'à laquelle on l'évite
_client: httpx.AsyncClient | None = None

# Derniers événements, visibles par l'administrateur. Jamais le contenu des messages ni les clés.
journal: deque = deque(maxlen=120)


def noter(quoi: str, detail: str = "", bon: bool = True) -> None:
    journal.appendleft({"heure": acces.heure_paris(forme="%d/%m %H:%M:%S"), "quoi": quoi, "detail": detail[:160], "bon": bon})


PREFIXES = {"groq:": "groq", "mistral:": "mistral", "cf:": "cloudflare", "nvidia:": "nvidia", **{s + ":": s for s in AUTRES}}


def service_de(model: str) -> str:
    return next((s for p, s in PREFIXES.items() if model.startswith(p)), "openrouter")


def sans_prefixe(model: str) -> str:
    return re.sub(r"^(" + "|".join(p[:-1] for p in PREFIXES) + "):", "", model)


def cle_de(service: str) -> str:
    if service in AUTRES:
        return AUTRES[service][0]
    return {"groq": GROQ_API_KEY, "mistral": MISTRAL_API_KEY, "nvidia": NVIDIA_API_KEY,
            "cloudflare": CLOUDFLARE_API_TOKEN if CLOUDFLARE else ""}.get(service, OPENROUTER_API_KEY)


def adresse_de(service: str) -> str:
    if service in AUTRES:
        return AUTRES[service][1]
    return {"groq": GROQ_URL, "mistral": MISTRAL_URL, "nvidia": NVIDIA_URL,
            "cloudflare": CLOUDFLARE_CHAT_URL.format(compte=CLOUDFLARE_ACCOUNT_ID)}.get(service, OPENROUTER_URL)


def nom_modele(model: str) -> str:
    return sans_prefixe(model).removeprefix("@cf/")


def duree_limite(texte: str) -> float:
    """« 2m59.56s » ou « 7.66s » en secondes."""
    unites = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}
    return sum(float(n) * unites[u] for n, u in re.findall(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)", texte or ""))


def surveiller_limite(model: str, entetes) -> None:
    """Le service dit combien il reste. Presque à zéro : on passe à une autre IA AVANT d'être refusé."""
    for quoi, seuil in (("requests", 2), ("tokens", 1500)):
        reste = str(entetes.get(f"x-ratelimit-remaining-{quoi}", "")).split(".")[0]
        if reste.isdigit() and int(reste) <= seuil:
            pause = min(3600, duree_limite(entetes.get(f"x-ratelimit-reset-{quoi}", "")) or 60)
            en_panne[model] = max(en_panne.get(model, 0), time.monotonic() + pause)
            noter("IA presque à sa limite", f"{nom_modele(model)} : au repos {pause:.0f} s")


# ==================== OUTILS RÉELS (le bot les exécute vraiment) ====================
HTTP_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
MAX_PAGE_OCTETS = 3_000_000


def _outil(nom: str, description: str, proprietes: dict) -> dict:
    return {"type": "function", "function": {
        "name": nom,
        "description": description,
        "parameters": {"type": "object", "properties": proprietes, "required": list(proprietes)},
    }}


TOOLS_SCHEMA = [
    _outil("web_search", "Cherche sur le web et renvoie les meilleurs résultats (titre, lien, extrait).",
           {"query": {"type": "string", "description": "La requête de recherche"}}),
    _outil("fetch_url", "Lit le contenu texte d'une page web précise.",
           {"url": {"type": "string", "description": "L'URL complète à lire (https://...)"}}),
    _outil("verify_code", "Vérifie la syntaxe d'un fichier de code, sans l'exécuter.",
           {"language": {"type": "string", "enum": ["python", "javascript", "json", "bash"]},
            "filename": {"type": "string", "description": "Nom du fichier, ex. index.js"},
            "code": {"type": "string", "description": "Le contenu complet du fichier"}}),
]


OUTIL_IMAGE = _outil("create_image", "Crée une image à partir d'une description et l'affiche au client.",
                     {"prompt": {"type": "string", "description": "Description détaillée de l'image, EN ANGLAIS : sujet, style, lumière, couleurs, cadrage"}})


def lien_reel(href: str) -> str:
    """DuckDuckGo cache la vraie adresse dans le paramètre « uddg »."""
    if href.startswith("//"):
        href = "https:" + href
    cible = parse_qs(urlparse(href).query).get("uddg")
    return cible[0] if cible else href


async def chercher_google(query: str) -> list[tuple[str, str, str]]:
    """Résultats de Google par le service Serper, si SERPER_API_KEY est dans Render."""
    if not SERPER_API_KEY or en_panne.get("serper", 0) > time.monotonic():
        return []
    try:
        res = await client_ia().post(SERPER_URL, headers={"X-API-KEY": SERPER_API_KEY}, json={"q": query, "hl": "fr"}, timeout=8)
        res.raise_for_status()
        return [(r.get("title", ""), r["link"], r.get("snippet", "")) for r in res.json().get("organic", []) if r.get("link")][:6]
    except (httpx.HTTPError, ValueError) as e:
        en_panne["serper"] = time.monotonic() + PAUSE_PANNE
        noter("Recherche Google", f"indisponible ({type(e).__name__}), autre moteur utilisé", False)
        return []


async def chercher_tavily(query: str) -> list[tuple[str, str, str]]:
    if not TAVILY_API_KEY or en_panne.get("tavily", 0) > time.monotonic():
        return []
    try:
        res = await client_ia().post(TAVILY_URL, headers={"Authorization": f"Bearer {TAVILY_API_KEY}"}, json={"query": query, "max_results": 6}, timeout=10)
        res.raise_for_status()
        return [(r.get("title") or "", r["url"], (r.get("content") or "")[:400]) for r in res.json().get("results", []) if r.get("url")]
    except (httpx.HTTPError, ValueError) as e:
        en_panne["tavily"] = time.monotonic() + PAUSE_PANNE
        noter("Recherche Tavily", f"indisponible ({type(e).__name__}), autre moteur utilisé", False)
        return []


async def chercher(query: str) -> tuple[list[tuple[str, str, str]], str]:
    """Google d'abord si la clé existe, puis Tavily, DuckDuckGo et Wikipédia. Renvoie (titre, lien, extrait) et la source."""
    resultats = await chercher_google(query)
    if resultats:
        return resultats, "Google"
    resultats = await chercher_tavily(query)
    if resultats:
        return resultats, "Tavily"
    async with httpx.AsyncClient(timeout=12, headers={"User-Agent": HTTP_UA}, follow_redirects=True) as client:
        try:
            res = await client.post("https://html.duckduckgo.com/html/", data={"q": query})
            for r in BeautifulSoup(res.text, "html.parser").select(".result:not(.result--ad)")[:6]:
                titre, extrait = r.select_one("a.result__a"), r.select_one(".result__snippet")
                if titre:
                    resultats.append((titre.get_text(strip=True), lien_reel(titre.get("href", "")),
                                      extrait.get_text(" ", strip=True) if extrait else ""))
        except httpx.HTTPError as e:
            log.warning("DuckDuckGo indisponible : %s", type(e).__name__)
        source = "web"
        if not resultats:  # DuckDuckGo bloque parfois les serveurs : on se rabat sur Wikipédia
            source = "Wikipédia"
            res = await client.get("https://fr.wikipedia.org/w/api.php", params={
                "action": "query", "list": "search", "srsearch": query, "srlimit": 5, "format": "json"})
            res.raise_for_status()
            for r in res.json().get("query", {}).get("search", []):
                resultats.append((r["title"], "https://fr.wikipedia.org/wiki/" + quote(r["title"].replace(" ", "_")),
                                  BeautifulSoup(r["snippet"], "html.parser").get_text()))
    return resultats, source


async def tool_web_search(query: str) -> tuple[str, str]:
    resultats, source = await chercher(query)
    if not resultats:
        return "Aucun résultat trouvé.", "Aucun résultat"
    texte = "\n".join(f"- {t}\n  {u}\n  {x}" for t, u, x in resultats)
    if source == "Wikipédia":
        texte = "(La recherche web générale n'a rien renvoyé ; résultats de Wikipédia seulement.)\n" + texte
    return texte, f"{len(resultats)} résultats ({source})"


async def verifier_adresse_publique(requete: httpx.Request) -> None:
    """Refuse les adresses internes (localhost, réseau privé), y compris après une redirection."""
    infos = await asyncio.to_thread(socket.getaddrinfo, requete.url.host, None)
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ValueError("adresse interne non autorisée")


async def tool_fetch_url(url: str) -> tuple[str, str]:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    corps = b""
    async with httpx.AsyncClient(
        timeout=15,
        headers={"User-Agent": HTTP_UA},
        follow_redirects=True,
        event_hooks={"request": [verifier_adresse_publique]},
    ) as client:
        async with client.stream("GET", url) as res:
            res.raise_for_status()
            type_contenu = res.headers.get("content-type", "")
            if not any(t in type_contenu for t in ("text", "json", "xml", "javascript")):
                raise ValueError(f"contenu non lisible ({type_contenu or 'type inconnu'})")
            async for bout in res.aiter_bytes():
                corps += bout
                if len(corps) > MAX_PAGE_OCTETS:
                    break
            encodage = res.encoding or "utf-8"
    brut = corps.decode(encodage, errors="replace")
    if "html" not in type_contenu:
        return brut[:12000], f"{min(len(brut), 12000)} caractères lus"
    soup = BeautifulSoup(brut, "html.parser")
    titre = soup.title.get_text(strip=True) if soup.title else urlparse(url).netloc
    for tag in soup(["script", "style", "nav", "footer", "noscript", "svg"]):
        tag.decompose()
    lignes = (" ".join(x.split()) for x in soup.get_text("\n").splitlines())
    texte = "\n".join(x for x in lignes if x)
    return f"Titre : {titre}\n\n{texte[:12000]}", titre[:80]


def commande_verification(langage: str, code: str) -> tuple[list[str], str] | None:
    """Commande qui contrôle la syntaxe SANS exécuter le code, et extension du fichier."""
    if langage == "python":
        return [sys.executable, "-I", "-c", "import ast,sys; ast.parse(open(sys.argv[1], encoding='utf-8').read())"], ".py"
    if langage == "json":
        return [sys.executable, "-I", "-c", "import json,sys; json.load(open(sys.argv[1], encoding='utf-8'))"], ".json"
    if langage == "javascript" and shutil.which("node"):
        module = re.search(r"^\s*(import\s[^(]|export\s)", code, re.M)
        return [shutil.which("node"), "--check"], ".mjs" if module else ".cjs"
    if langage == "bash" and shutil.which("bash"):
        return [shutil.which("bash"), "-n"], ".sh"
    return None


async def tool_verify_code(langage: str, code: str) -> tuple[str, str]:
    trouve = commande_verification(langage, code)
    if not trouve:
        return f"Vérification impossible pour {langage} sur ce serveur. Ne dis pas que le code est vérifié.", "Non disponible"
    commande, extension = trouve
    with tempfile.TemporaryDirectory() as dossier:
        chemin = os.path.join(dossier, "code" + extension)
        with open(chemin, "w", encoding="utf-8") as f:
            f.write(code)
        # Environnement vide : les clés du serveur ne sont jamais transmises
        proc = await asyncio.create_subprocess_exec(
            *commande, chemin, cwd=dossier, env={"PATH": os.environ.get("PATH", "")},
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        try:
            _, erreurs = await asyncio.wait_for(proc.communicate(), 15)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return "Vérification trop longue, abandonnée.", "Abandonnée"
    if proc.returncode == 0:
        return "Syntaxe valide.", "Syntaxe valide"
    return "Erreur de syntaxe :\n" + erreurs.decode(errors="replace").replace(dossier, "")[-1500:], "Erreur de syntaxe trouvée"


async def image_permise(prompt: str) -> bool:
    """Contrôle la demande avec un premier modèle, puis un autre s'il est en panne. Sans réponse claire, c'est non."""
    for model in ("groq:openai/gpt-oss-safeguard-20b", MISTRAL, CF_TEXTE):
        service = service_de(model)
        if not cle_de(service):
            continue
        try:
            res = await client_ia().post(adresse_de(service), headers={"Authorization": f"Bearer {cle_de(service)}"}, timeout=20, json={
                "model": sans_prefixe(model), "max_tokens" if service == "mistral" else "max_completion_tokens": 900,
                "messages": [{"role": "system", "content": REGLES_IMAGES}, {"role": "user", "content": prompt}]})
            res.raise_for_status()
            avis = (res.json()["choices"][0]["message"].get("content") or "").strip().upper()
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as e:
            noter("Contrôle d'image impossible", f"{nom_modele(model)} : {type(e).__name__}", False)
            continue
        if avis.startswith(("OUI", "NON")):
            return avis.startswith("OUI")
    return False


async def creer_image(prompt: str, client: dict) -> str:
    """Renvoie l'image en « data URL », ou lève ValueError avec une explication."""
    prompt = prompt.strip()[:1800]
    if not prompt:
        raise ValueError("description vide")
    if comptes.depasse(f"image:{client['id']}", IMAGES_PAR_JOUR[client["forfait"]], 86400):
        raise ValueError("limite d'images du jour atteinte pour ce forfait")
    try:
        if not await image_permise(prompt):
            raise ValueError("cette image n'est pas permise")
        res = await client_ia().post(CLOUDFLARE_URL.format(compte=CLOUDFLARE_ACCOUNT_ID), json={"prompt": prompt, "steps": 6},
                                     headers={"Authorization": f"Bearer {CLOUDFLARE_API_TOKEN}"}, timeout=60)
        res.raise_for_status()
        data = res.json()
    except httpx.HTTPStatusError as e:
        code = e.response.status_code
        raise ValueError("trop de demandes d'images, réessaie plus tard" if code == 429 else f"service d'images indisponible ({code})")
    except httpx.HTTPError:
        raise ValueError("service d'images injoignable")
    image = (data.get("result") or data).get("image")
    if not image:
        raise ValueError("aucune image reçue")
    return "data:image/jpeg;base64," + image


async def question_rapide(consigne: str, question: str) -> str:
    """Petite question interne à un modèle rapide. Renvoie « » si personne ne répond vite."""
    for model in (GROQ_TEXTE[1], MISTRAL, CF_TEXTE, MODEL_RAPIDE):
        service = service_de(model)
        if not cle_de(service) or en_panne.get(model, 0) > time.monotonic():
            continue
        corps = {"model": sans_prefixe(model), "max_tokens" if service == "mistral" else "max_completion_tokens": 400,
                 "messages": [{"role": "system", "content": consigne}, {"role": "user", "content": question}]}
        if service == "groq":
            corps["reasoning_effort"] = "low"
        try:
            res = await client_ia().post(adresse_de(service), headers={"Authorization": f"Bearer {cle_de(service)}"}, json=corps, timeout=6)
            res.raise_for_status()
            texte = (res.json()["choices"][0]["message"].get("content") or "").strip()
            if texte:
                return texte
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as e:
            log.info("Question interne sans réponse de %s : %s", model, type(e).__name__)
    return ""


async def preparer_recherches(messages: list[dict], nombre: int) -> list[str]:
    """Des requêtes différentes pour la même question, ou aucune si chercher ne sert à rien."""
    question = " ".join(texte_seul(messages[-1].get("content")).split())
    if len(question) < 12:
        return []
    contexte = "\n".join(f"{m['role']} : {texte_seul(m.get('content'))[:600]}" for m in messages[-4:] if m["role"] != "system")
    reponse = await question_rapide(PROMPT_RECHERCHES.replace("{nombre}", str(nombre)), contexte)
    if "AUCUNE" in reponse.upper():
        return []
    requetes = [re.sub(r"^\W*(\d+[.)])?\s*", "", x).strip(' "«»')[:150] for x in reponse.splitlines() if x.strip()]
    if len(requetes) < nombre:  # aucun modèle rapide : la question telle quelle, puis avec l'année, puis « explication »
        requetes = list(dict.fromkeys([*requetes, question[:150], f"{question[:140]} {acces.heure_paris(forme='%Y')}", f"{question[:130]} explication"]))
    return requetes[:nombre]


# ==================== CONTRÔLES FAITS PAR LE SERVEUR ====================
LANGAGES = {"python": "python", "py": "python", "javascript": "javascript", "js": "javascript", "json": "json", "bash": "bash", "sh": "bash"}
ADRESSES = re.compile(r"https?://[^\s<>\"'`)\]|]+")


async def verifier_blocs(texte: str) -> list[tuple[str, bool, str]]:
    """Contrôle la syntaxe de chaque bloc de code. Renvoie (nom, bon, explication) pour ceux qu'on sait contrôler."""
    resultats = []
    for langue, code in re.findall(r"^[ \t]*```(\w+)[^\n]*\n(.*?)^[ \t]*```", texte, re.S | re.M)[:8]:
        langage = LANGAGES.get(langue.lower())
        if not langage or len(code) > 200_000:
            continue
        explication, court = await tool_verify_code(langage, code)
        if court in ("Syntaxe valide", "Erreur de syntaxe trouvée"):
            resultats.append((langage, court == "Syntaxe valide", explication))
    return resultats


def nettoyer_liens(texte: str, connus: set[str]) -> str:
    """Retire les liens que personne n'a trouvés : ni une recherche, ni une page lue, ni la personne. Le code n'est pas touché."""
    propre = lambda u: re.sub(r"^https?://(www\.)?", "", u.rstrip(".,;:!?").split("#")[0]).rstrip("/").lower()
    bons = {propre(u) for u in connus}
    sites = {u.split("/")[0] for u in bons}
    local = re.compile(r"https?://(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]|([\w-]+\.)*example\.(com|org|net))\b", re.I)  # exemples de code
    sur = lambda u: propre(u) in bons or propre(u) in sites or bool(local.match(u))
    morceaux = re.split(r"(```.*?(?:```|$)|`[^`\n]+`)", texte, flags=re.S)
    for i in range(0, len(morceaux), 2):
        x = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", lambda m: m[0] if sur(m[2]) else m[1], morceaux[i])
        # une adresse écrite seule ; celles des liens gardés, entre parenthèses, sont déjà contrôlées
        morceaux[i] = re.sub(r"(?<!\]\()" + ADRESSES.pattern, lambda m: m[0] if sur(m[0]) else "(lien non vérifié, retiré)", x)
    return "".join(morceaux)


def titre_etape(nom: str, args: dict) -> tuple[str, str, str]:
    """(icône, texte pendant, texte une fois terminé)"""
    if nom == "web_search":
        q = str(args.get("query", ""))[:100]
        return "recherche", f"Recherche sur le web : {q}", f"Recherche terminée : {q}"
    if nom == "fetch_url":
        u = str(args.get("url", ""))
        u = (urlparse(u).netloc or u)[:80]
        return "page", f"Lecture de la page : {u}", f"Page lue : {u}"
    if nom == "create_image":
        return "image", "Création de l'image", "Image créée"
    if nom == "verify_code":
        f = str(args.get("filename") or args.get("language", "code"))[:60]
        return "commande", f"Exécution d'une commande : vérification de {f}", f"Commande exécutée : vérification de {f}"
    return "commande", nom, nom


async def run_tool(nom: str, args: dict) -> tuple[bool, str, str]:
    """Renvoie (réussite, texte pour le modèle, court détail affiché à l'utilisateur)."""
    try:
        if nom == "web_search":
            return True, *await tool_web_search(str(args.get("query", "")))
        if nom == "fetch_url":
            return True, *await tool_fetch_url(str(args.get("url", "")))
        if nom == "verify_code":
            return True, *await tool_verify_code(str(args.get("language", "")), str(args.get("code", "")))
        return False, f"Outil inconnu : {nom}", "Outil inconnu"
    except httpx.HTTPStatusError as e:
        detail = f"le site a répondu {e.response.status_code}"
    except httpx.HTTPError:
        detail = "site injoignable"
    except Exception as e:
        detail = str(e)[:120] or type(e).__name__
    return False, f"Échec de l'outil {nom} : {detail}", f"Échec : {detail}"


# ==================== VALIDATION DES MESSAGES (images oui, vidéos non) ====================
def validate_messages(messages: list[dict]) -> None:
    if not messages:
        raise HTTPException(status_code=400, detail="Aucun message.")
    for m in messages:
        if m.get("role") not in ("user", "assistant", "system"):
            raise HTTPException(status_code=400, detail="Rôle de message non autorisé.")
        content = m.get("content")
        if isinstance(content, str):
            continue
        if not isinstance(content, list):
            raise HTTPException(status_code=400, detail="Message invalide.")
        image_count = 0
        for part in content:
            ptype = part.get("type") if isinstance(part, dict) else None
            if ptype not in ("text", "image_url"):
                raise HTTPException(status_code=400, detail=f"Type de contenu non autorisé : {ptype}")
            if ptype == "image_url":
                image_count += 1
                if not str((part.get("image_url") or {}).get("url", "")).startswith("data:image/"):
                    raise HTTPException(status_code=400, detail="Seules les photos sont acceptées.")
        if image_count > MAX_IMAGES_PER_MESSAGE:
            raise HTTPException(status_code=400, detail=f"Maximum {MAX_IMAGES_PER_MESSAGE} images par message.")


# ==================== APPEL DES IA (en direct) ====================
class ErreurModele(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def expliquer(code: int, detail: str = "") -> str:
    """Transforme une erreur en phrase claire."""
    connues = {
        401: "clé API absente ou invalide",
        402: "crédits insuffisants",
        403: "accès refusé",
        404: "modèle introuvable ou incompatible avec la demande (photo ou outils)",
        408: "le modèle met trop de temps à répondre",
        413: "conversation trop longue pour ce modèle",
        429: "limite de messages gratuits atteinte, ou modèle surchargé",
        502: "modèle en panne", 503: "aucun serveur disponible pour ce modèle",
    }
    return connues.get(code) or f"erreur {code} {detail[:120]}".strip()


def client_ia() -> httpx.AsyncClient:
    """Une seule connexion gardée ouverte : chaque réponse démarre plus vite."""
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(SILENCE_MAX, connect=10))
    return _client


def outils_disponibles(outils: list[dict] | bool = True) -> list[dict]:
    """« outils » est une liste en mode plugins, sinon simplement vrai."""
    if isinstance(outils, list):
        return outils
    return [*TOOLS_SCHEMA, OUTIL_IMAGE] if IMAGES_ACTIVES else TOOLS_SCHEMA


def nb_photos(messages: list[dict]) -> int:
    return sum(x.get("type") == "image_url" for m in messages if isinstance(m.get("content"), list) for x in m["content"])


def demande_groq(messages: list[dict], model: str, outils: bool, reflechir: bool) -> dict:
    """Prépare la demande pour Groq, qui limite la taille totale (question + réponse) par minute."""
    propres = []
    for m in messages:
        m = {k: v for k, v in m.items() if k != "reasoning"}
        if m["role"] == "system":  # vérifier le code l'écrirait deux fois : trop long pour cette limite
            m["content"] = "\n".join(x for x in texte_seul(m["content"]).split("\n") if "verify_code" not in x)
        propres.append(m)
    caracteres = taille(propres) + sum(len(json.dumps(m["tool_calls"])) for m in propres if m.get("tool_calls"))
    reste = GROQ_TOKENS_MINUTE - caracteres // 3 - 1000 * nb_photos(propres) - (len(json.dumps(outils)) // 4 if isinstance(outils, list) else 300 if outils else 0)
    if reste < 1500:
        raise ErreurModele(413, "trop long pour Groq")
    payload = {"model": model, "messages": propres, "stream": True, "stream_options": {"include_usage": True},
               "max_completion_tokens": min(reste, 6000)}
    if "gpt-oss" in model:
        payload["reasoning_effort"] = "medium" if reflechir else "low"
    else:
        payload.update(reasoning_effort="none", reasoning_format="parsed")
    if outils:
        payload["tools"] = [t for t in outils_disponibles(outils) if t["function"]["name"] != "verify_code"]
    return payload


def demande_mistral(messages: list[dict], model: str, outils: bool, reflechir: bool) -> dict:
    """Mistral refuse les champs inconnus, et veut des numéros d'outil de 9 lettres ou chiffres."""
    def court(ident: str) -> str:
        return hashlib.sha256(ident.encode()).hexdigest()[:9]
    propres = []
    for m in messages:
        m = {k: v for k, v in m.items() if k in ("role", "content", "tool_calls", "tool_call_id")}
        if m.get("tool_calls"):
            m["tool_calls"] = [{**a, "id": court(a["id"])} for a in m["tool_calls"]]
            m["content"] = m.get("content") or ""
        if m.get("tool_call_id"):
            m["tool_call_id"] = court(m["tool_call_id"])
        propres.append(m)
    payload = {"model": model, "messages": propres, "stream": True, "max_tokens": 8000}
    if "small" in model:
        payload["reasoning_effort"] = "high" if reflechir and not nb_photos(propres) else "none"
    if outils:
        payload["tools"] = outils_disponibles(outils)
    return payload


def lire_contenu(contenu: Any) -> tuple[str, str]:
    """(réflexion, texte) : certains modèles envoient une liste de morceaux au lieu d'un texte."""
    if not isinstance(contenu, list):
        return "", contenu or ""
    pensee = "".join(t.get("text", "") for x in contenu if x.get("type") == "thinking" and isinstance(x.get("thinking"), list) for t in x["thinking"])
    return pensee, "".join(x.get("text", "") for x in contenu if x.get("type") == "text")


async def flux_modele(messages: list[dict], model: str, outils: bool, attente: float = SILENCE_MAX, reflechir: bool = True):
    """Lit la réponse au fil de l'eau : ("reflexion", texte), ("texte", texte), puis ("fin", infos)."""
    service = service_de(model)
    cle = cle_de(service)
    if not cle:
        raise ErreurModele(401, "clé absente")
    if service != "gemini":  # Gemini signe ses appels d'outils et veut revoir sa signature ; les autres la refusent
        messages = [{**m, "tool_calls": [{k: v for k, v in a.items() if k != "extra_content"} for a in m["tool_calls"]]} if m.get("tool_calls") else m for m in messages]
    if service == "groq":
        payload = demande_groq(messages, model.removeprefix("groq:"), outils, reflechir)
    elif service == "mistral":
        payload = demande_mistral(messages, model.removeprefix("mistral:"), outils, reflechir)
    elif service in AUTRES:
        propres = [{k: v for k, v in m.items() if k != "reasoning"} for m in messages]
        payload = {"model": sans_prefixe(model), "messages": propres, "stream": True, "stream_options": {"include_usage": True}}
        if service == "claude":
            payload["max_tokens"] = 16000
        if service == "gemini":
            payload["reasoning_effort"] = "medium" if reflechir else "low"
        if outils:
            payload["tools"] = outils_disponibles(outils)
    elif service in ("cloudflare", "nvidia"):
        propres = [{k: v for k, v in m.items() if k != "reasoning"} for m in messages]
        payload = {"model": sans_prefixe(model), "messages": propres, "stream": True,
                   **({"max_completion_tokens": 6000} if service == "cloudflare" else {"max_tokens": 16000, "stream_options": {"include_usage": True}})}
        if outils:
            payload["tools"] = outils_disponibles(outils)
    else:
        payload = {"model": model, "messages": messages, "stream": True, "usage": {"include": True}}
        if not reflechir:
            payload["reasoning"] = {"enabled": False}
        if outils:
            payload["tools"] = outils_disponibles(outils)
    entetes = {"Authorization": f"Bearer {cle}"}
    appels: dict[int, dict] = {}
    fin = {"raison": None, "tokens": 0, "modele": model, "reflexion": ""}
    client = client_ia()
    res = None
    limite = time.monotonic() + attente  # repoussée à chaque mot reçu
    try:
        requete = client.build_request("POST", adresse_de(service), headers=entetes, json=payload)
        res = await asyncio.wait_for(client.send(requete, stream=True), attente)
        if res.status_code != 200:
            corps = (await asyncio.wait_for(res.aread(), 10)).decode(errors="replace")
            raise ErreurModele(res.status_code, corps[:600])
        surveiller_limite(model, res.headers)
        lignes = res.aiter_lines()
        while True:
            try:
                ligne = await asyncio.wait_for(anext(lignes), max(0.1, limite - time.monotonic()))
            except StopAsyncIteration:
                break
            if not ligne.startswith("data:"):
                continue
            brut = ligne[5:].strip()
            if brut == "[DONE]":
                break
            try:
                data = json.loads(brut)
            except json.JSONDecodeError:
                continue
            if data.get("error"):
                err = data["error"]
                codes = [c for c in (err.get("code"), err.get("status_code")) if isinstance(c, int)]
                raise ErreurModele(codes[0] if codes else 502, str(err.get("message", "")))
            fin["modele"] = data.get("model") or fin["modele"]
            if data.get("usage"):
                fin["tokens"] = data["usage"].get("total_tokens") or 0
            for choix in data.get("choices") or []:
                delta = choix.get("delta") or {}
                if any(delta.get(k) for k in ("content", "reasoning", "reasoning_content", "tool_calls")):
                    limite = time.monotonic() + SILENCE_MAX
                fin["raison"] = choix.get("finish_reason") or fin["raison"]
                pensee, texte = lire_contenu(delta.get("content"))
                pensee = pensee or delta.get("reasoning") or delta.get("reasoning_content")
                if pensee:
                    fin["reflexion"] += pensee
                    yield "reflexion", pensee
                if texte:
                    yield "texte", texte
                for a in delta.get("tool_calls") or []:
                    nouveau = a.get("index", 0) not in appels
                    c = appels.setdefault(a.get("index", 0), {"id": "", "nom": "", "args": "", "extra": None})
                    c["id"] = a.get("id") or c["id"]
                    c["extra"] = a.get("extra_content") or c["extra"]
                    f = a.get("function") or {}
                    c["nom"] = c["nom"] or f.get("name") or ""
                    c["args"] += f.get("arguments") or ""
                    if nouveau:
                        yield "outil", c["nom"]
    except (asyncio.TimeoutError, httpx.TimeoutException):
        raise ErreurModele(408, "délai dépassé")
    except httpx.HTTPError as e:
        raise ErreurModele(502, type(e).__name__)
    finally:
        if res is not None:
            await res.aclose()
    if fin["raison"] is None and not appels:
        raise ErreurModele(502, "flux coupé avant la fin")
    if fin["raison"] == "error":
        raise ErreurModele(502, "erreur du fournisseur")
    fin["appels"] = [
        {"id": c["id"] or f"appel_{i}", "type": "function",
         "function": {"name": c["nom"], "arguments": c["args"] or "{}"}, **({"extra_content": c["extra"]} if c["extra"] else {})}
        for i, c in sorted(appels.items())
    ]
    yield "fin", fin


# ==================== COMPRESSION DE LA CONVERSATION ====================
MARQUE_RESUME = "[RÉSUMÉ DE LA CONVERSATION PRÉCÉDENTE]"


def texte_seul(contenu: Any) -> str:
    """Texte d'un message ; les photos deviennent « [photo] »."""
    if isinstance(contenu, list):
        return " ".join(x.get("text", "") if x.get("type") == "text" else "[photo]" for x in contenu)
    return contenu or ""


def taille(messages: list[dict]) -> int:
    return sum(len(texte_seul(m.get("content"))) for m in messages)


def point_de_coupe(messages: list[dict]) -> int:
    """Indice à partir duquel on garde les messages mot pour mot (toujours au début d'une question)."""
    dernier = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=0)
    coupe = dernier
    for i in range(dernier - 1, 0, -1):
        if taille(messages[i:]) > COMPRESSION_GARDE:
            break
        if messages[i]["role"] == "user":
            coupe = i
    return coupe


async def resumer(messages: list[dict]) -> str:
    dialogue = "\n\n".join(f"### {m['role']}\n{texte_seul(m.get('content'))}" for m in messages)
    demande = [{"role": "system", "content": PROMPT_RESUME}, {"role": "user", "content": dialogue[-600_000:]}]
    for model in ordre_modeles("rapide"):
        try:
            morceaux = [t async for genre, t in flux_modele(demande, model, False, 30) if genre == "texte"]
            if "".join(morceaux).strip():
                return "".join(morceaux).strip()
        except ErreurModele as e:
            log.warning("Résumé échoué avec %s : %s %s", model, e.code, e.message)
    raise RuntimeError("aucun modèle disponible pour le résumé")


# ==================== AGENT ====================
def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def sans_outils(messages: list[dict]) -> list[dict]:
    """Réécrit les échanges d'outils en texte simple, pour un modèle appelé sans outils."""
    propres = []
    for m in messages:
        if m["role"] == "tool":
            propres.append({"role": "user", "content": f"[Résultat d'un outil déjà exécuté]\n{m['content']}"})
        elif not m.get("tool_calls"):
            propres.append(m)
    return propres


CODE = re.compile(
    r"```|\b(code|coder|codes?|script|javascript|js|python|html|css|php|java|sql|api|bot|github|render|deplo\w*|déplo\w*|"
    r"bug|erreur|error|fonction|function|site|appli\w*|programme|node|json|serveur|server|terminal|commande|corrige\w*)\b", re.I)


def parle_de_code(messages: list[dict]) -> bool:
    """dark5 : regarde les deux dernières questions pour choisir entre discussion et code."""
    questions = [texte_seul(m.get("content")) for m in messages if m["role"] == "user"]
    return any(CODE.search(q) for q in questions[-2:])


def ordre_modeles(mode: str, photos: int = 0, forfait: str = "") -> list[str]:
    """Le plus adapté d'abord ; ceux qui viennent de tomber en panne passent à la fin."""
    if photos:
        liste = [*([GROQ_PHOTO] if photos <= GROQ_MAX_PHOTOS else []), MISTRAL, *MODELES_PHOTO[:2], CF_PHOTO, MODELES_PHOTO[2]]
        if mode == "plugins" and liste[0] == GROQ_PHOTO:  # capture d'une panne : la limite de Groq est trop petite pour lire du code
            liste = [*liste[1:], GROQ_PHOTO]
    elif mode in ("premium", "expert"):  # forfaits payants : les meilleures IA de code d'abord, GLM 5.3 en tête
        liste = [MODEL_FALLBACK, MODEL_PRIMARY, GROQ_TEXTE[0], MISTRAL, MODEL_RAPIDE, CF_TEXTE, GROQ_TEXTE[1]]
    elif mode == "plugins":  # projets entiers : Groq en dernier, sa limite gratuite est trop petite
        liste = [MODEL_FALLBACK, MODEL_PRIMARY, MISTRAL, MODEL_RAPIDE, CF_TEXTE, GROQ_TEXTE[0]]
    elif mode == "code":  # Groq commence ; si le projet est trop long, les autres continuent
        liste = [GROQ_TEXTE[0], MISTRAL, MODEL_PRIMARY, MODEL_FALLBACK, GROQ_TEXTE[1], MODEL_RAPIDE, CF_TEXTE]
    elif mode == "eclair":  # le petit modèle d'abord : il répond le plus vite
        liste = [GROQ_TEXTE[1], MISTRAL, "nvidia/nemotron-3.5-lightning:free", MODEL_RAPIDE, CF_TEXTE, GROQ_TEXTE[0]]
    else:
        liste = [*GROQ_TEXTE, MISTRAL, MODEL_RAPIDE, CF_TEXTE, "nvidia/nemotron-3.5-lightning:free"]
    liste.insert(2, GEMINI)  # lit aussi les photos
    if not photos and mode != "plugins":  # très rapide, mais peu de demandes par minute
        liste.insert(4, CEREBRAS)
    payantes = IA_A_PAYER if forfait == "admin" else IA_POUR_CLIENTS if IA_PAYANTES_CLIENTS and forfait in comptes.PAYANTS else ()
    if not photos and mode not in ("rapide", "eclair"):
        liste = [*(f"{s}:{AUTRES[s][2]}" for s in payantes), *liste]
    if forfait in comptes.PAYANTS and not photos:  # source avec crédits en premier, si elle est réglée dans Render
        liste = [*MODELES_CREDITS, *liste]
    if forfait == "admin" and not photos and mode not in ("rapide", "eclair"):
        liste = [*MODELES_NVIDIA, *liste]
    # Un service sans clé ne peut pas répondre : on ne perd pas de temps à l'essayer
    liste = [m for m in dict.fromkeys((*liste, MODEL_DERNIER_RECOURS)) if cle_de(service_de(m))]
    maintenant = time.monotonic()
    return sorted(liste, key=lambda m: en_panne.get(m, 0) > maintenant)


def insistance(messages: list[dict]) -> str:
    """Prévient l'IA quand la personne repose la même question, pour qu'elle explique autrement."""
    textes = [" ".join(re.findall(r"\w+", texte_seul(m["content"]).lower())) for m in messages if m["role"] == "user"][-12:]
    if not textes or len(textes[-1]) < 6:
        return ""
    fois = sum(SequenceMatcher(None, t[:400], textes[-1][:400]).ratio() > 0.85 for t in textes)
    return f"\nLa personne pose cette question pour la {fois}e fois : l'explication précédente n'a pas suffi. Explique autrement, plus simplement, avec un exemple." if fois > 1 else ""


def garder_photos_recentes(messages: list[dict]) -> list[dict]:
    """Seules les photos des deux dernières questions sont renvoyées à l'IA."""
    questions = [i for i, m in enumerate(messages) if m["role"] == "user"][-2:]
    return [m if i in questions else {**m, "content": texte_seul(m.get("content"))} for i, m in enumerate(messages)]


def energie_de(envoi: list[dict], tokens: int, texte: str) -> int:
    """Tokens à compter au client : ceux annoncés par l'IA, moins les consignes internes du site, qu'il n'a pas écrites."""
    consignes = sum(len(texte_seul(m.get("content"))) for m in envoi if m["role"] == "system") * 10 // 36
    visible = (len(texte_seul(envoi[-1].get("content"))) + len(texte)) // 4
    return max(visible, (tokens or 0) - consignes)


def marquer_panne(model: str, code: int, detail: str) -> bool:
    """Met une IA au repos après une erreur. Renvoie True si tout son service est inutilisable."""
    service = service_de(model)
    limite_jour = code == 429 and re.search(r"per[- ]day|daily", detail, re.I)
    if code in (401, 403) or (limite_jour and service != "groq"):
        en_panne[model] = time.monotonic() + PAUSE_PANNE
        return True
    if code == 429:  # chez Groq, la limite revient chaque minute
        en_panne[model] = time.monotonic() + (3600 if limite_jour else 60)
    elif code not in (400, 404, 413):  # ces erreurs viennent de la demande, pas du modèle
        en_panne[model] = time.monotonic() + PAUSE_PANNE
    return False


async def ecrire(messages: list[dict], modeles: list[str], depense: dict, duree: float = 60) -> tuple[str, str]:
    """Une réponse de travail, que la personne ne voit pas. Renvoie (texte, modèle), ou deux vides si personne ne répond à temps."""
    async def essayer(model: str) -> str:
        texte = ""
        async for genre, valeur in flux_modele(messages, model, False, ATTENTE_CODE, False):
            if genre == "texte":
                texte += valeur
            elif genre == "fin":
                depense["energie"] = depense.get("energie", 0) + energie_de(messages, valeur["tokens"], texte)
        return texte.strip()

    limite, epuises = time.monotonic() + duree, set()
    for model in modeles:
        if service_de(model) in epuises:
            continue
        reste = limite - time.monotonic()
        if reste < 3:
            break
        try:
            texte = await asyncio.wait_for(essayer(model), reste)
            if texte:
                return texte, model
        except asyncio.TimeoutError:
            break
        except ErreurModele as e:
            noter("IA sautée", f"{service_de(model)} · {nom_modele(model)} : {expliquer(e.code, e.message)}", False)
            if marquer_panne(model, e.code, e.message):
                epuises.add(service_de(model))
    return "", ""


RECHERCHES = {"dark5": 3, "pro": 1, "premium": 2, "kevin6": 2}


async def run_agent(messages: list[dict], choix: str, client: dict, perso: str = "", tache: str = "", depense: dict | None = None,
                    autorises: list[str] | None = None):
    """Ouvre les plugins si la discussion en a besoin, et ferme toujours leurs connexions."""
    boite = None
    if tache == "plugins":
        boite = await plugins.ouvrir(client)
        if not boite:
            yield sse("error", {"text": "Connecte d'abord GitHub, Render ou Railway dans « Plugins »." if plugins.permis(client)
                                else "Les plugins sont disponibles à partir de Dark Pro, et avec Kevin 6.0."})
            return
    try:
        async for evenement in _run_agent(messages, choix, client, perso, tache, {} if depense is None else depense, boite,
                                          set(autorises or ()) & plugins.TOUJOURS_POSSIBLE):
            yield evenement
    finally:
        if boite:
            await boite.fermer()


async def _run_agent(messages: list[dict], choix: str, client: dict, perso: str, tache: str, depense: dict, boite: plugins.Boite | None, autorises: set[str]):
    """Générateur d'événements SSE :
    etape (début/fin d'une action réelle), reflexion, texte, effacer, compressed, final, error."""
    debut = time.monotonic()
    compteur = 0
    # depense["energie"] : tokens à compter, lus par celui qui appelle
    connus = {u for m in messages if m["role"] == "user" for u in ADRESSES.findall(texte_seul(m.get("content")))}
    photos = nb_photos(garder_photos_recentes(messages))
    yield sse("activite", {"texte": "Analyse de ta photo" if photos else "Analyse de ton message"})

    if taille(messages) > COMPRESSION_SEUIL:
        coupe = point_de_coupe(messages)
        if coupe > 0:
            compteur += 1
            yield sse("etape", {"id": compteur, "etat": "en_cours", "icone": "compression",
                                "texte": "Compression de la conversation pour continuer à discuter"})
            try:
                resume = f"{MARQUE_RESUME}\n{await resumer(messages[:coupe])}"
                gardes = messages[coupe:]
                messages = [{"role": "system", "content": resume}, *gardes]
                yield sse("compressed", {"resume": resume, "gardes": len(gardes)})
                yield sse("etape", {"id": compteur, "etat": "ok", "icone": "compression", "texte": "Conversation compressée"})
            except Exception as e:
                log.warning("Compression échouée : %s", e)
                yield sse("etape", {"id": compteur, "etat": "echec", "icone": "compression",
                                    "texte": "Compression impossible, je continue sans"})

    maintenant = acces.heure_paris(forme="%Y-%m-%d, %H:%M")
    connus.update(ADRESSES.findall(perso))  # message fixé et préférences
    if tache == "prompt_image":
        perso += PROMPT_IMAGE_VERS_PROMPT
    if boite:
        perso += PROMPT_PLUGINS.replace("{services}", boite.services())
    if choix == "kevin6":
        perso += PROMPT_KEVIN
    if choix == "dark5":
        perso += PROMPT_RESUME_DETAILS
    messages = garder_photos_recentes(messages)

    # Recherches faites avant de répondre : 3 pour dark5.6, 1 pour Dark Pro, 2 pour Dark Premium et Kevin 6.0
    if RECHERCHES.get(choix) and not photos and not tache:
        yield sse("activite", {"texte": "Préparation des recherches"})
        requetes = await preparer_recherches(messages, RECHERCHES[choix])
        for i, q in enumerate(requetes, 1):
            yield sse("etape", {"id": compteur + i, "etat": "en_cours", "icone": "recherche", "texte": f"Recherche {i} sur {len(requetes)} : {q}"})
        trouves: dict[str, tuple[str, str]] = {}
        for i, res in enumerate(await asyncio.gather(*(chercher(q) for q in requetes), return_exceptions=True), 1):
            bons = [] if isinstance(res, BaseException) else res[0]
            trouves.update({lien: (titre, extrait) for titre, lien, extrait in bons[:5]})
            yield sse("etape", {"id": compteur + i, "etat": "ok" if bons else "echec", "icone": "recherche",
                                "texte": f"Recherche {i} sur {len(requetes)} : {requetes[i - 1]}",
                                "detail": f"{len(bons)} résultats ({res[1]})" if bons else "Aucun résultat"})
        compteur += len(requetes)
        if trouves:
            connus.update(trouves)
            perso += PROMPT_RESULTATS + "\n".join(f"- {t[:120]} | {u} | {x[:260]}" for u, (t, x) in list(trouves.items())[:9])
        yield sse("activite", {"texte": "Analyse des résultats" if trouves else "Analyse de ton message"})

    sans_brouillon = perso

    def consignes() -> dict:
        return {"role": "system", "content": f"{SYSTEM_PROMPT.replace('{nom}', comptes.NOM_IA)}{PROMPT_IMAGE if IMAGES_ACTIVES and tache != 'prompt_image' and not boite else ''}"
                                             f"\n\nDate et heure : {maintenant} (Paris).{perso}{insistance(messages)}"}

    # dark40 : toujours rapide. dark4 et dark5 : passent tout seuls en mode code. Les forfaits payants ont les meilleures IA
    est_code = parle_de_code(messages)
    mode = {"dark40": "eclair", "pro": "expert", "premium": "premium", "kevin6": "premium"}.get(choix) or ("code" if est_code else "rapide")
    if boite:
        mode = "plugins"
    modeles = ordre_modeles(mode, photos, client["forfait"])

    # Travail préparatoire, que la personne ne voit pas. Un simple « salut » n'en a pas besoin
    serieux = len(texte_seul(messages[-1].get("content")).strip()) >= 15 and not photos and not tache and bool(modeles)
    if serieux and (choix in ("dark4", "pro") or (choix == "premium" and est_code)):
        compteur += 1
        yield sse("etape", {"id": compteur, "etat": "en_cours", "icone": "modifier", "texte": "Première réponse, avant relecture"})
        brouillon, auteur = await ecrire([consignes(), *messages], modeles, depense)
        yield sse("etape", {"id": compteur, "etat": "ok" if brouillon else "echec", "icone": "modifier", "texte": "Première réponse, avant relecture",
                            "detail": nom_modele(auteur) if brouillon else "Aucune IA à temps, je réponds directement"})
        if brouillon:
            perso += PROMPT_RELECTURE + brouillon[:16000 if est_code else 6000] + "\n</brouillon>"
            controles = await verifier_blocs(brouillon) if choix == "premium" else []
            if controles:
                perso += PROMPT_CODE + "\n".join(f"- bloc {i} ({l}) : {x}" for i, (l, _, x) in enumerate(controles, 1))[:3000]
            # Une autre IA relit : elle voit mieux les erreurs, et aucune n'est utilisée à fond
            modeles = [*(m for m in modeles if service_de(m) != service_de(auteur)), *(m for m in modeles if service_de(m) == service_de(auteur))]
            if len({service_de(m) for m in modeles}) > 1 and modeles[0] == MODEL_DERNIER_RECOURS:
                modeles = [*modeles[1:], modeles[0]]
            modeles.sort(key=lambda m: en_panne.get(m, 0) > time.monotonic())
            yield sse("activite", {"texte": "Relecture et ajustements"})
    elif serieux and choix == "kevin6":
        compteur += 1
        yield sse("etape", {"id": compteur, "etat": "en_cours", "icone": "modele", "texte": "Deux IA répondent chacune de leur côté"})
        premier = service_de(modeles[0])
        autres = [m for m in modeles if service_de(m) != premier]
        demande = [consignes(), *messages]
        avis = [a for a in await asyncio.gather(ecrire(demande, [m for m in modeles if service_de(m) == premier], depense, 75), ecrire(demande, autres, depense, 75)) if a[0]]
        noms = [nom_modele(m) for _, m in avis]
        yield sse("etape", {"id": compteur, "etat": "ok" if len(avis) == 2 else "echec", "icone": "modele",
                            "texte": "Deux IA comparées" if len(avis) == 2 else "Comparaison de deux IA",
                            "detail": " et ".join(noms) if len(avis) == 2 else f"Une seule a répondu : {noms[0]}" if avis else "Aucune à temps, je réponds directement"})
        if avis:
            perso += PROMPT_SYNTHESE + "".join(f"<reponse_{i}>\n{t[:6000]}\n</reponse_{i}>\n" for i, (t, _) in enumerate(avis, 1))
            yield sse("activite", {"texte": "Synthèse"})
    working = [consignes(), *messages]
    completes = working[0]
    perso = sans_brouillon
    courtes = consignes()  # sans le travail préparatoire, pour une IA qui n'accepte pas les longues demandes

    max_tours = MAX_TOURS_PLUGINS if boite else MAX_TOURS_PRO if mode == "premium" else MAX_TOURS_OUTILS
    code = mode not in ("rapide", "eclair") and not photos
    image_faite = False
    if not (GROQ_API_KEY or MISTRAL_API_KEY or OPENROUTER_API_KEY or any(cle_de(s) for s in ("cloudflare", "nvidia", *AUTRES))):
        yield sse("error", {"text": "L'IA n'est pas encore branchée : ajoute GROQ_API_KEY, MISTRAL_API_KEY, OPENROUTER_API_KEY ou les deux clés Cloudflare dans Render > Environment."})
        return
    if not modeles:
        yield sse("error", {"text": "Aucune IA disponible pour cette demande. Ajoute OPENROUTER_API_KEY dans Render, ou envoie moins de photos."})
        return
    attente = ATTENTE_PHOTO if photos else ATTENTE_CODE if code else ATTENTE_RAPIDE
    echecs: list[tuple[str, int, str]] = []
    tokens = 0
    tours = 0
    acquis = ""        # début de réponse déjà terminé, qu'un autre modèle peut continuer
    continuations = 0
    epuises = set()    # services dont la clé ou la limite du jour ne permet plus rien
    # En mode plugins, l'IA ne lit pas de page web : une page piégée pourrait lui donner des ordres
    schema = [TOOLS_SCHEMA[0], *boite.schema] if boite else True

    for rang, model in enumerate(modeles):
        service = service_de(model)
        if service in epuises:
            continue
        outils = tache != "prompt_image"  # le prompt est pour un autre générateur : pas d'image créée ici
        reflechir = code
        working[0] = completes
        # Le dernier de la liste a plus de temps : il n'y a plus personne derrière
        delai = attente if rang + 1 < len(modeles) else SILENCE_MAX
        while True:
            reponse = acquis      # texte déjà montré à l'utilisateur
            try:
                while True:
                    avec_outils = outils and tours < max_tours and not reponse
                    envoi = working if avec_outils else sans_outils(working)
                    if reponse:
                        envoi = [*envoi, {"role": "assistant", "content": reponse}, {"role": "user", "content": PROMPT_CONTINUER}]
                    # Si on reprend au milieu d'un bloc de code, on retire un éventuel ``` rouvert par erreur
                    en_attente = "" if reponse.count("```") % 2 else None
                    fin = None
                    async for genre, valeur in flux_modele(envoi, model, schema if avec_outils else False, delai, reflechir):
                        if genre == "reflexion":
                            yield sse("reflexion", {"texte": valeur})
                        elif genre == "outil":
                            if valeur == "verify_code":
                                yield sse("activite", {"texte": "Écriture du code à vérifier"})
                            elif valeur in ("gh_ecrire", "gh_modifier"):
                                yield sse("activite", {"texte": "Écriture du fichier"})
                        elif genre == "texte":
                            if en_attente is not None:
                                en_attente += valeur
                                if "\n" not in en_attente:
                                    continue
                                valeur, en_attente = re.sub(r"^```[^\n]*\n", "", en_attente), None
                            reponse += valeur
                            yield sse("texte", {"texte": valeur})
                        else:
                            fin = valeur
                    if en_attente:
                        reponse += en_attente
                        yield sse("texte", {"texte": en_attente})
                    tokens += fin["tokens"]
                    depense["energie"] = depense.get("energie", 0) + energie_de(envoi, fin["tokens"], reponse)

                    if fin["appels"] and avec_outils:
                        tours += 1
                        if reponse:
                            yield sse("effacer", {})
                        message = {"role": "assistant", "content": reponse or None, "tool_calls": fin["appels"]}
                        if fin["reflexion"]:
                            message["reasoning"] = fin["reflexion"]
                        reponse = ""
                        nouveaux = [message]
                        for appel in fin["appels"]:
                            nom = appel["function"]["name"]
                            try:
                                args = json.loads(appel["function"]["arguments"])
                                if not isinstance(args, dict):
                                    raise ValueError
                            except ValueError:
                                args = {}
                                appel["function"]["arguments"] = "{}"
                            icone, pendant, termine = boite.titre(nom, args) if boite and nom in boite.noms else titre_etape(nom, args)
                            compteur += 1
                            yield sse("etape", {"id": compteur, "etat": "en_cours", "icone": icone, "texte": pendant})
                            if boite and nom in boite.noms:
                                decision, secret = "libre", ""
                                if nom not in plugins.LIBRES and nom not in autorises:
                                    demande, attente_accord = plugins.demander(client["id"])
                                    try:
                                        yield sse("permission", {"id": demande, "outil": nom, "titre": pendant, "apercu": plugins.apercu(nom, args),
                                                                 "toujours": nom in plugins.TOUJOURS_POSSIBLE, "valeur": nom in plugins.AVEC_VALEUR})
                                        decision, secret = await asyncio.wait_for(attente_accord, plugins.ATTENTE)
                                    except asyncio.TimeoutError:
                                        decision = "refuser"
                                    finally:
                                        plugins.oublier(demande)
                                    yield sse("permission_finie", {"id": demande})
                                    if decision == "toujours" and nom in plugins.TOUJOURS_POSSIBLE:
                                        autorises.add(nom)
                                if decision == "refuser":
                                    reussi, resultat, detail = False, "La personne a refusé cette action. Ne la relance pas.", "Refusé"
                                else:
                                    reussi, resultat, detail = await boite.executer(nom, args, secret)
                                    connus.update(ADRESSES.findall(resultat))
                            elif boite and nom != "web_search":
                                reussi, resultat, detail = False, f"Outil indisponible ici : {nom}", "Indisponible"
                            elif nom == "create_image":
                                try:
                                    yield sse("image", {"src": await creer_image(str(args.get("prompt", "")), client)})
                                    image_faite = True
                                    reussi, resultat, detail = True, "Image créée et déjà affichée au client.", ""
                                except ValueError as e:
                                    reussi, resultat, detail = False, f"Image non créée : {e}. Explique-le au client.", str(e)
                            else:
                                reussi, resultat, detail = await run_tool(nom, args)
                                if reussi and nom != "verify_code":
                                    connus.update([*ADRESSES.findall(resultat), str(args.get("url", ""))])
                            yield sse("etape", {"id": compteur, "etat": "ok" if reussi else "echec", "icone": icone,
                                                "texte": termine if reussi else pendant, "detail": detail})
                            nouveaux.append({"role": "tool", "tool_call_id": appel["id"], "content": resultat})
                        working.extend(nouveaux)
                        yield sse("activite", {"texte": "Analyse des résultats"})
                        continue

                    if fin["raison"] == "length" and reponse and continuations < MAX_CONTINUATIONS:
                        continuations += 1
                        acquis = reponse
                        continue
                    if not reponse.strip():
                        if not image_faite:
                            raise ErreurModele(502, "réponse vide")
                        reponse = "Voilà ton image."
                        yield sse("texte", {"texte": reponse})
                    if en_panne.get(model, 0) <= time.monotonic():
                        en_panne.pop(model, None)
                    reponse = nettoyer_liens(reponse, connus) + (await boite.proposer() if boite else "")
                    if choix in ("premium", "kevin6"):
                        controles = await verifier_blocs(reponse)
                        if controles:
                            rates = [l for l, bon, _ in controles if not bon]
                            compteur += 1
                            yield sse("etape", {"id": compteur, "etat": "echec" if rates else "ok", "icone": "commande",
                                                "texte": f"Syntaxe du code contrôlée : {len(controles)} bloc{'s' if len(controles) > 1 else ''}",
                                                "detail": f"Erreur trouvée ({', '.join(rates)}) : demande une correction" if rates else "Syntaxe valide. Le programme n'a pas été exécuté."})
                    noter("Réponse", f"{service} · {nom_modele(model)} · {time.monotonic() - debut:.1f} s")
                    yield sse("final", {"text": reponse, "model": nom_modele(fin["modele"]), "tokens": tokens or None,
                                        "seconds": round(time.monotonic() - debut, 1)})
                    return
            except ErreurModele as e:
                log.warning("Échec avec %s (outils=%s) : %s %s", model, outils, e.code, e.message)
                if reponse != acquis:
                    yield sse("effacer", {})
                    if acquis:
                        yield sse("texte", {"texte": acquis})
                if not reflechir and e.code == 400 and service == "openrouter":
                    reflechir = True  # certains modèles refusent qu'on coupe leur réflexion
                    continue
                if outils and not boite and e.code in (400, 404, 422):  # sans outils, le mode plugins ferait semblant d'agir
                    outils = False  # ce modèle n'accepte peut-être pas les outils : on réessaie sans
                    continue
                if e.code == 413 and working[0] is not courtes and courtes["content"] != completes["content"]:
                    working[0] = courtes
                    continue
                echecs.append((model, e.code, e.message))
                noter("IA sautée", f"{service} · {nom_modele(model)} : {expliquer(e.code, e.message)}", False)
                break
        code_erreur, detail = echecs[-1][1:]
        if marquer_panne(model, code_erreur, detail):
            epuises.add(service)  # la clé ne marche pas, ou le quota du jour de tout le service est fini
        if rang + 1 < len(modeles):
            yield sse("activite", {"texte": "Je passe à une autre IA"})

    if boite and boite.modifies() and not acquis:
        acquis = "Je n'ai pas pu finir : les IA sont occupées. Voici ce qui est déjà préparé." + await boite.proposer()
    if acquis:  # personne n'a pu continuer : on garde au moins ce qui est écrit
        texte = acquis + ("\n```" if acquis.count("```") % 2 else "") + "\n\n*Réponse coupée : écris « continue » pour la suite.*"
        yield sse("final", {"text": texte, "model": "", "tokens": tokens or None, "seconds": round(time.monotonic() - debut, 1)})
        return
    lignes = [f"- {nom_modele(m)} : {expliquer(c, d)}" for m, c, d in echecs]
    if "openrouter" in epuises and any("day" in d for _, _, d in echecs):
        lignes.append("\nLa limite gratuite d'OpenRouter pour aujourd'hui est atteinte. Elle revient à 01:00 en hiver, 02:00 en été, heure de Paris.")
    yield sse("error", {"text": "Aucune IA n'a pu répondre.\n" + "\n".join(lignes)})


async def avec_battements(source, intervalle: float = 10):
    """Envoie un signe de vie régulier pour que la connexion ne soit pas coupée pendant les attentes."""
    suivant = asyncio.ensure_future(anext(source))
    try:
        while True:
            faits, _ = await asyncio.wait({suivant}, timeout=intervalle)
            if not faits:
                yield ": attente\n\n"
                continue
            try:
                yield suivant.result()
            except StopAsyncIteration:
                return
            except Exception:
                log.exception("Erreur inattendue de l'agent")
                yield sse("error", {"text": "Erreur inattendue du serveur."})
                return
            suivant = asyncio.ensure_future(anext(source))
    finally:
        suivant.cancel()


# ==================== SITE ====================
app = FastAPI(lifespan=robot.cycle, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(comptes.Refus)
async def montrer_refus(request: Request, e: comptes.Refus):
    return JSONResponse({"detail": e.message}, status_code=e.code)


DOSSIER = Path(__file__).resolve().parent


def trouver_page() -> Path | None:
    """webapp/index.html normalement ; sinon n'importe quel dossier voisin, si GitHub l'a renommé."""
    for chemin in (DOSSIER / "webapp" / "index.html", DOSSIER / "index.html", *sorted(DOSSIER.glob("*/index.html"))):
        if chemin.is_file():
            return chemin
    return None


async def version_site() -> str:
    """Change à chaque nouvel index.html, et quand l'administrateur touche « Actualiser ». Vide si la base ne répond pas."""
    page = trouver_page()
    try:
        if comptes._cle is None:  # les réglages sont lus à la première connexion à la base
            await comptes.sql("SELECT 1")
        return hashlib.sha256(page.read_bytes()).hexdigest()[:12] + f"-{int(comptes.REGLAGES['actualise'])}" if page else ""
    except (comptes.Refus, OSError):
        return ""


@app.get("/api/version")
async def version():
    return JSONResponse({"version": await version_site()}, headers={"Cache-Control": "no-store"})


@app.api_route("/", methods=["GET", "HEAD"])  # la surveillance du site utilise HEAD
async def index():
    page = trouver_page()
    if page:
        texte = await asyncio.to_thread(page.read_text, "utf-8")
        return Response(texte.replace("__VERSION__", await version_site(), 1), media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})
    else:
        return JSONResponse({"detail": "index.html manque sur GitHub. Mets-le dans un dossier nommé webapp."}, status_code=500)


@app.api_route("/health", methods=["GET", "HEAD"])
async def health():
    return {"status": "ok"}


@app.get("/api/config")
async def config():
    """Ce que le site affiche avant la connexion."""
    return {"contact": comptes.CONTACT, "prix": comptes.PRIX, "paiement": comptes.PAIEMENT,
            "annonce": comptes.REGLAGES["annonce"], "liens": comptes.REGLAGES["liens"],
            "images": IMAGES_ACTIVES, "audio": AUDIO_ACTIF,
            "notifications": reponses.cle_publique(), "nom": comptes.NOM_IA, "voix_humaine": bool(voix.CLE), "telegram": bool(robot.JETON),
            "versions": [{"cle": cle, **v} for cle, v in comptes.VERSIONS.items()]}


def ip_de(request: Request) -> str:
    return request.client.host if request.client else "?"


def poser_cookie(response: Response, client: dict) -> None:
    response.set_cookie(comptes.COOKIE, comptes.creer_cookie(client), max_age=180 * 86400, httponly=True, secure=True, samesite="lax")


async def client_connecte(request: Request) -> dict:
    client = await comptes.client_du_cookie(request.cookies.get(comptes.COOKIE))
    if not client:
        raise comptes.Refus(401, "Connecte-toi pour continuer.")
    if client["suspendu"]:
        raise comptes.Refus(403, f"Ton compte est en pause. Contacte l'administrateur sur Telegram : @{comptes.CONTACT}")
    return client


async def administrateur(request: Request) -> dict:
    client = await client_connecte(request)
    if client["forfait"] != "admin":
        raise comptes.Refus(403, "Réservé à l'administrateur.")
    return client


class Inscription(BaseModel):
    nom: str = ""
    numero: str
    code: str


@app.post("/api/inscription")
async def inscription(req: Inscription, request: Request, response: Response):
    if comptes.depasse("inscription:" + ip_de(request), 20, 86400):  # les réseaux mobiles partagent une adresse
        raise comptes.Refus(429, "Trop de comptes créés depuis cette connexion aujourd'hui.")
    client = await comptes.inscrire(req.nom, req.numero, req.code)
    robot.annoncer_connexion(client, "Nouveau client")
    poser_cookie(response, client)
    return acces.resume(client)


@app.post("/api/connexion")
async def connexion(req: Inscription, request: Request, response: Response):
    if comptes.depasse("connexion:" + ip_de(request), 40, 3600):
        raise comptes.Refus(429, "Trop d'essais. Attends une heure.")
    client = await comptes.connecter(req.numero, req.code)
    robot.annoncer_connexion(client, "Client connecté")
    poser_cookie(response, client)
    return acces.resume(client)


class Telegram(BaseModel):
    donnees: str


@app.post("/api/telegram")
async def entrer_par_telegram(req: Telegram, request: Request, response: Response):
    """Mini-app : Telegram garantit qui est la personne, elle n'a pas besoin de créer un compte."""
    if comptes.depasse("telegram:" + ip_de(request), 200, 3600):
        raise comptes.Refus(429, "Trop d'essais. Attends une heure.")
    client = await robot.compte_mini_app(req.donnees)
    if client["suspendu"]:
        raise comptes.Refus(403, f"Ton compte est en pause. Contacte l'administrateur sur Telegram : @{comptes.CONTACT}")
    poser_cookie(response, client)
    return acces.resume(client)


@app.post("/api/deconnexion")
async def deconnexion(response: Response):
    response.delete_cookie(comptes.COOKIE)
    return {"ok": True}


@app.get("/api/moi")
async def moi(request: Request):
    client = await client_connecte(request)
    if client["retour"]:
        robot.annoncer_connexion(client, "Client de retour")
    return acces.resume(client)


@app.post("/api/supprimer-compte")
async def supprimer_compte(request: Request, response: Response):
    client = await client_connecte(request)
    await robot.delier(client)
    await comptes.sql("DELETE FROM dk_clients WHERE id = %s", client["id"])
    response.delete_cookie(comptes.COOKIE)
    return {"ok": True}


class Admin(BaseModel):
    code: str = ""
    recherche: str = ""
    id: int = 0
    action: str = ""
    valeur: str = ""


@app.post("/api/admin/activer")
async def admin_activer(req: Admin, request: Request):
    client = await client_connecte(request)
    if comptes.depasse("admin:" + ip_de(request), 10, 3600) or comptes.depasse("admin:tous", 100, 3600):
        raise comptes.Refus(429, "Trop d'essais. Attends une heure.")
    return acces.resume(await comptes.devenir_admin(client, req.code))


class Reglages(BaseModel):
    valeurs: dict[str, str] = {}


@app.post("/api/admin/reglages")
async def admin_reglages(req: Reglages, request: Request):
    """Sans valeur : renvoie les réglages. Avec : les enregistre d'abord."""
    await administrateur(request)
    for cle, valeur in req.valeurs.items():
        await comptes.modifier_reglage(cle, valeur)
    return {"reglages": comptes.REGLAGES, "prix": comptes.PRIX}


def services_en_plus() -> dict[str, bool]:
    qui = lambda s: "clients payants et toi" if IA_PAYANTES_CLIENTS and s in IA_POUR_CLIENTS else "toi seulement"
    noms = {"gemini": "Gemini", "cerebras": "Cerebras", "claude": "Claude", "openai": "ChatGPT", "deepseek": "DeepSeek", "kimi": "Kimi"}
    return {f"{n} ({qui(s)})" if s in IA_A_PAYER else n: bool(AUTRES[s][0]) for s, n in noms.items()}


@app.get("/api/admin/etat")
async def admin_etat(request: Request):
    """Clés présentes et derniers événements, pour comprendre une panne sans ouvrir Render."""
    await administrateur(request)
    return {"services": {"Groq": bool(GROQ_API_KEY), "Mistral": bool(MISTRAL_API_KEY), "OpenRouter": bool(OPENROUTER_API_KEY), "Cloudflare": CLOUDFLARE, "NVIDIA (toi seulement)": bool(NVIDIA_API_KEY), **services_en_plus(), "Recherche Google": bool(SERPER_API_KEY), "Recherche Tavily": bool(TAVILY_API_KEY), "Voix Gemini": bool(voix.CLE), "Telegram": bool(robot.JETON)},
            "journal": list(journal)}


async def tester_ia() -> list[dict]:
    """Pose une toute petite question à chaque clé. Montre le nom de la clé, jamais sa valeur."""
    async def essai(cle: str, model: str, presente: bool) -> dict:
        if not presente:
            return {"cle": cle, "ok": None, "detail": "clé absente"}
        debut = time.monotonic()
        try:
            async for _ in flux_modele([{"role": "user", "content": "Réponds seulement : ok"}], model, False, 25, False):
                pass
            return {"cle": cle, "ok": True, "detail": f"{nom_modele(model)} · {time.monotonic() - debut:.1f} s"}
        except ErreurModele as e:
            return {"cle": cle, "ok": False, "detail": f"{nom_modele(model)} : {expliquer(e.code, e.message)}"}

    async def recherche(cle: str, presente: bool, fonction) -> dict:
        if not presente:
            return {"cle": cle, "ok": None, "detail": "clé absente"}
        en_panne.pop("serper" if fonction is chercher_google else "tavily", None)
        nombre = len(await fonction("Haïti"))
        return {"cle": cle, "ok": bool(nombre), "detail": f"{nombre} résultats" if nombre else "aucun résultat : clé refusée ou quota fini"}

    ia = [("GROQ_API_KEY", m, bool(GROQ_API_KEY)) for m in GROQ_TEXTE]
    ia += [("MISTRAL_API_KEY", MISTRAL, bool(MISTRAL_API_KEY))]
    ia += [("OPENROUTER_API_KEY", m, bool(OPENROUTER_API_KEY)) for m in dict.fromkeys((*MODELES_CREDITS, MODEL_FALLBACK, MODEL_PRIMARY, MODEL_RAPIDE))]
    ia += [("CLOUDFLARE_API_TOKEN et CLOUDFLARE_ACCOUNT_ID (textes et images)", CF_TEXTE, CLOUDFLARE)]
    ia += [(CLES_AUTRES[s] + (" (payante)" if s in IA_A_PAYER else ""), f"{s}:{AUTRES[s][2]}", bool(AUTRES[s][0])) for s in AUTRES]
    ia += [("NVIDIA_API_KEY (toi seulement)", m, bool(NVIDIA_API_KEY)) for m in MODELES_NVIDIA]
    lignes = await asyncio.gather(*(essai(*x) for x in ia), recherche("SERPER_API_KEY (recherche Google)", bool(SERPER_API_KEY), chercher_google),
                                  recherche("TAVILY_API_KEY (recherche)", bool(TAVILY_API_KEY), chercher_tavily))
    vus, uniques = set(), []
    for ligne in [*lignes, {"cle": "GEMINI_API_KEY (voix humaine)", "ok": None if not voix.CLE else True, "detail": "clé présente, testée à la première lecture" if voix.CLE else "clé absente"}]:
        if ligne["ok"] is None and ligne["cle"] in vus:
            continue
        vus.add(ligne["cle"])
        uniques.append(ligne)
    return uniques


@app.post("/api/admin/clients")
async def admin_clients(req: Admin, request: Request):
    await administrateur(request)
    d = await comptes.liste_clients(req.recherche)
    return {**d, "clients": [{**{k: v for k, v in c.items() if k not in ("energie_prise", "energie_quand")}, "energie": acces.energie(c)} for c in d["clients"]]}


@app.post("/api/admin/modifier")
async def admin_modifier(req: Admin, request: Request):
    await administrateur(request)
    if req.action == "deconnecter":
        await robot.deconnecter_client(req.id)
        return {"ok": True}
    return await comptes.modifier_client(req.id, req.action, req.valeur)


# ==================== ACCÈS ACHETÉS ET DEMANDES ====================
@app.get("/api/acces")
async def mes_acces(request: Request):
    return await acces.etat(await client_connecte(request))


class Demande(BaseModel):
    objet: str
    message: str = ""
    numero: str = ""
    image: str = ""


def lire_image(source: str) -> bytes | None:
    """Image jointe à une demande : contrôlée, transmise à Telegram, jamais enregistrée ici."""
    if not source:
        return None
    if not source.startswith("data:image/jpeg;base64,") or len(source) > 6_000_000:
        raise comptes.Refus(400, "Image refusée. Choisis une photo plus légère.")
    try:
        return base64.b64decode(source.split(",", 1)[1], validate=True)
    except ValueError:
        raise comptes.Refus(400, "Image illisible.")


@app.post("/api/demande")
async def envoyer_demande(req: Demande, request: Request):
    """Transmet au bot Telegram de l'administrateur une fiche propre : nom, numéro, message et image."""
    client = await client_connecte(request)
    return await transmettre(client, req.objet, req.message, req.numero, lire_image(req.image))


async def transmettre(client: dict, objet: str, message: str, numero: str, image: bytes | None) -> dict:
    if comptes.depasse(f"demande:{client['id']}", 6, 3600):
        raise comptes.Refus(429, "Tu as déjà envoyé plusieurs demandes. Réessaie dans une heure.")
    if not await robot.chats_admin():
        raise comptes.Refus(503, f"L'administrateur n'est pas connecté au bot. Écris-lui sur Telegram : @{comptes.CONTACT}")
    demande = await acces.creer_demande(client, objet, message, numero)
    if not await robot.annoncer_demande(demande, client, image):
        await comptes.sql("DELETE FROM dk_commandes WHERE id = %s", demande["id"])
        raise comptes.Refus(502, f"Telegram n'a pas transmis la demande. Écris à @{comptes.CONTACT}.")
    noter("Demande transmise", acces.OBJETS[objet])
    return await acces.etat(client)


# ==================== COMMANDE ET PAIEMENT ====================
@app.get("/api/paiement")
async def infos_paiement(request: Request):
    await client_connecte(request)
    return await paiement.infos()


@app.get("/api/paiement/qr")
async def qr_paiement(request: Request, moyen: str = "natcash"):
    await client_connecte(request)
    image = await paiement.image_qr(moyen) if paiement.moyen(moyen) else None
    if not image:
        raise comptes.Refus(404, "QR code absent.")
    return Response(image[0], media_type=image[1], headers={"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"})


class Commande(BaseModel):
    forfait: str
    moyen: str
    nom: str
    numero: str
    image: str


@app.post("/api/commande")
async def envoyer_commande(req: Commande, request: Request):
    """Preuve de paiement : envoyée à l'administrateur sur Telegram, jamais enregistrée ici."""
    client = await client_connecte(request)
    if req.forfait not in paiement.NOMS or not paiement.moyen(req.moyen):
        raise comptes.Refus(400, "Choisis un forfait et un moyen de paiement.")
    if not paiement.montant(req.forfait)[0] or req.forfait not in acces.OBJETS:
        raise comptes.Refus(400, f"{paiement.NOMS[req.forfait]} n'est pas encore en vente.")
    nom, numero = " ".join(req.nom.split())[:60], " ".join(req.numero.split())[:60]
    if len(nom) < 2:
        raise comptes.Refus(400, "Écris le nom de la personne qui a payé.")
    telephone = re.sub(r"[^\d+ ]", "", numero).strip()[:20] if re.fullmatch(r"[\d+ ().-]{8,}", numero) else ""
    if req.moyen in ("natcash", "meru"):
        numero = telephone
        if len(re.sub(r"\D", "", numero)) < 8:
            raise comptes.Refus(400, "Écris le numéro qui a servi à payer.")
    elif len(numero) < 3:  # Binance, Zelle… : le payeur a un identifiant ou un e-mail
        raise comptes.Refus(400, "Écris le numéro ou le compte qui a servi à payer.")
    image = lire_image(req.image)
    if not image:
        raise comptes.Refus(400, "Ajoute la capture du paiement.")
    # Un compte ouvert par Telegram n'a pas de numéro : on le donne aussi à la demande
    contact = telephone if str(client.get("numero", "")).startswith("tg") else ""
    return await transmettre(client, req.forfait, paiement.message_admin(req.forfait, req.moyen, nom, numero), contact, image)


# ==================== DICTÉE ====================
# Mots que les clients disent souvent : Whisper les écrit mieux quand on les lui montre
MOTS_DICTEE = {"fr": "Dark Kevin, NatCash, MonCash, Telegram, WhatsApp, GitHub, Render, Railway, Binance, gourdes, Haïti, intelligence artificielle.",
               "ht": "Dark Kevin, NatCash, MonCash, Telegram, WhatsApp, goud, Ayiti, entèlijans atifisyèl.",
               "": "Dark Kevin, NatCash, MonCash, Telegram, WhatsApp, GitHub, Render."}
# Phrases que Whisper invente quand il n'entend que du silence ou du bruit
INVENTIONS = re.compile(r"(sous-titr\w+ (réalis\w+|par|fait|st)|amara\.org|merci d'avoir regardé|thanks? (you )?for watching|subtitles by|abonnez-vous)", re.I)


def nettoyer_dictee(reponse: dict, mots: str) -> str:
    """Enlève ce que Whisper a inventé : passages sans voix, faux sous-titres, liste de mots répétée."""
    morceaux = reponse.get("segments")
    if isinstance(morceaux, list) and morceaux:
        gardes = [str(s.get("text", "")) for s in morceaux
                  if not ((s.get("no_speech_prob") or 0) > 0.6 and (s.get("avg_logprob") or 0) < -0.7)
                  and not (INVENTIONS.search(str(s.get("text", ""))) and len(str(s.get("text", ""))) < 90)]
        texte = "".join(gardes)
    else:
        texte = str(reponse.get("text") or "")
        if INVENTIONS.search(texte) and len(texte) < 90:
            texte = ""
    texte = " ".join(texte.split())
    return "" if len(texte) > 20 and texte.strip(" .").lower() in mots.lower() else texte


async def transcrire(audio: bytes, genre: str, langue: str = "", rapide: bool = False) -> str:
    """Audio vers texte, avec Groq puis Cloudflare. « rapide » : aperçu pendant que la personne parle.
    Le texte final passe d'abord par le grand modèle, qui se trompe moins. Lève Refus si aucun ne répond."""
    langue = langue if langue in LANGUES_AUDIO else ""
    mots = MOTS_DICTEE.get(langue, MOTS_DICTEE[""])
    extension = {"audio/mp4": "m4a", "audio/ogg": "ogg", "audio/mpeg": "mp3", "audio/wav": "wav"}.get(genre, "webm")
    code = 0
    for modele in (("whisper-large-v3-turbo",) if rapide else ("whisper-large-v3", "whisper-large-v3-turbo")) if GROQ_API_KEY else ():
        try:
            res = await client_ia().post(GROQ_AUDIO_URL, headers={"Authorization": f"Bearer {GROQ_API_KEY}"}, timeout=60,
                                         data={"model": modele, "temperature": "0", "response_format": "verbose_json", "prompt": mots, **({"language": langue} if langue else {})},
                                         files={"file": (f"voix.{extension}", audio, genre)})
            code = res.status_code
            if code == 200:
                return nettoyer_dictee(res.json(), mots)
        except (httpx.HTTPError, ValueError):
            code = 502
        noter("Dictée", f"Groq ({modele}) a répondu {code}", False)
    if CLOUDFLARE and not (rapide and code == 429):  # un aperçu peut attendre : on garde Cloudflare pour le texte final
        try:
            res = await client_ia().post(CLOUDFLARE_AUDIO_URL.format(compte=CLOUDFLARE_ACCOUNT_ID), timeout=60,
                                         headers={"Authorization": f"Bearer {CLOUDFLARE_API_TOKEN}"},
                                         json={"audio": base64.b64encode(audio).decode(), **({"language": langue} if langue else {})})
            code = res.status_code
            if code == 200:
                return nettoyer_dictee({"text": (res.json().get("result") or {}).get("text", "")}, mots)
        except (httpx.HTTPError, ValueError):
            code = 502
        noter("Dictée", f"Cloudflare a répondu {code}", False)
    if not AUDIO_ACTIF:
        raise comptes.Refus(503, "La dictée n'est pas activée sur ce site.")
    raise comptes.Refus(429 if code == 429 else 502, "Limite de dictée atteinte, réessaie plus tard." if code == 429 else "La dictée a échoué. Réessaie.")


@app.post("/api/dictee")
async def dictee(request: Request, langue: str = "fr", apercu: int = 0):
    """Transforme un enregistrement en texte. « apercu » : texte provisoire demandé pendant l'enregistrement."""
    client = await client_connecte(request)
    if not comptes.dictee_permise(client):
        raise comptes.Refus(402, "La dictée vocale n'est pas dans tes accès.")
    if comptes.depasse(f"audio{apercu and 1}:{client['id']}", 600 if apercu else 100, 86400):
        raise comptes.Refus(429, "Limite d'enregistrements du jour atteinte.")
    audio = bytearray()
    async for bout in request.stream():
        audio += bout
        if len(audio) > MAX_AUDIO:
            raise comptes.Refus(413, "Enregistrement trop long.")
    if len(audio) < 1000:
        raise comptes.Refus(400, "Je n'ai rien entendu.")
    genre = request.headers.get("content-type", "audio/webm").split(";")[0]
    return {"texte": await transcrire(bytes(audio), genre, langue, bool(apercu))}


class Lecture(BaseModel):
    texte: str
    voix: str = "homme2"


@app.post("/api/voix")
async def lire_texte(req: Lecture, request: Request):
    """Voix humaine de Gemini. Si elle n'est pas disponible, la page utilise la voix du téléphone."""
    client = await client_connecte(request)
    if comptes.depasse(f"voix:{client['id']}", 40 if client["forfait"] in comptes.PAYANTS else 6, 86400):
        raise comptes.Refus(429, "Limite de voix du jour atteinte.")
    try:
        son = await voix.parler(client_ia(), req.texte, req.voix)
    except voix.VoixIndisponible as e:
        noter("Voix Gemini", str(e), False)
        raise comptes.Refus(503, "Voix humaine indisponible pour le moment.")
    return Response(son, media_type="audio/wav")


class ChatRequest(BaseModel):
    messages: list[dict]
    model: str = "dark5"
    consignes: str = ""
    tache: str = ""
    fixe: str = ""   # message que la personne a fixé en haut de la discussion
    reponse: str = ""      # numéro choisi par la page, pour retrouver la réponse après l'avoir quittée
    autorises: list[str] = []  # actions de plugins acceptées pour toute la discussion
    notification: str = ""  # adresse à prévenir quand la réponse est prête


async def suivre_reponse(source, client: dict, depense: dict):
    """Compte l'énergie quand la réponse est finie. Une réponse qui échoue ne coûte rien ; une réponse arrêtée coûte ce qui a été écrit."""
    ecrit, compte = 0, False
    try:
        async for evenement in source:
            if evenement.startswith("event: texte"):
                ecrit += len(evenement) - 35
            if evenement.startswith("event: error"):
                compte = True
            if evenement.startswith("event: final"):
                compte = True
                if await acces.consommer(client, depense.get("energie", 0)):
                    robot.annoncer_fin(client)
            yield evenement
    except asyncio.CancelledError:
        if not compte:
            compte = True
            await acces.consommer(client, depense.get("energie", 0) + ecrit // 4)
        raise


@app.post("/api/chat/stream")
async def chat_stream(req: ChatRequest, request: Request):
    client = await client_connecte(request)
    ident = reponses.nettoyer_ident(req.reponse) or secrets.token_urlsafe(24).replace("_", "-")
    if deja := reponses.trouver(ident, client["id"]):  # même question envoyée deux fois : une seule réponse
        return flux_reponse(deja)
    if ident in reponses.reponses:
        raise comptes.Refus(409, "Réessaie.")
    validate_messages(req.messages)
    forfait = comptes.FORFAITS[client["forfait"]]
    if req.model not in forfait["versions"]:
        raise comptes.Refus(402, "Passe ta commande d'abord : cette version n'est pas dans ton forfait.")
    if req.tache == "plugins":
        plugins.exiger(client)
    if comptes.depasse(f"chat:{client['id']}", forfait["minute"], 60):
        raise comptes.Refus(429, "Trop de messages d'un coup. Attends une minute.")
    if reponses.trop_en_cours(client["id"]):
        raise comptes.Refus(429, "Plusieurs réponses sont déjà en cours. Attends qu'une d'elles se termine.")
    await acces.prendre_message(client)
    perso = f"\nL'utilisateur s'appelle : {client['nom']}."
    if req.consignes.strip():
        perso += f"\nPréférences de l'utilisateur pour tes réponses : {req.consignes.strip()[:900]}"
    if req.fixe.strip():
        perso += f"\nMessage que l'utilisateur a fixé, à garder en tête pendant toute la discussion :\n« {req.fixe.strip()[:1500]} »"
    depense: dict = {}
    source = run_agent(req.messages, req.model, client, perso, req.tache, depense, req.autorises)
    return flux_reponse(reponses.demarrer(ident, client["id"], suivre_reponse(source, client, depense), client_ia(), req.notification))


def flux_reponse(reponse: reponses.Reponse) -> StreamingResponse:
    return StreamingResponse(reponses.suivre(reponse), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def reponse_de(ident: str, request: Request) -> reponses.Reponse:
    reponse = reponses.trouver(ident, (await client_connecte(request))["id"])
    if not reponse:
        raise comptes.Refus(404, "Cette réponse n'est plus sur le serveur.")
    return reponse


@app.get("/api/chat/reprendre/{ident}")
async def reprendre(ident: str, request: Request):
    return flux_reponse(await reponse_de(ident, request))


@app.post("/api/chat/arreter/{ident}")
async def arreter(ident: str, request: Request):
    reponses.arreter(await reponse_de(ident, request))
    return {"ok": True}


@app.post("/api/chat/ecran/{ident}")
async def ecran(ident: str, request: Request, cache: int = 0):
    """La page dit si elle est encore à l'écran : on ne sonne pas quelqu'un qui lit déjà."""
    (await reponse_de(ident, request)).cachee = bool(cache)
    return {"ok": True}


# ==================== PLUGINS ====================
class Plugin(BaseModel):
    service: str
    jeton: str = ""


@app.get("/api/plugins")
async def mes_plugins(request: Request):
    return await plugins.etat(await client_connecte(request))


@app.post("/api/plugins/connecter")
async def connecter_plugin(req: Plugin, request: Request):
    client = await client_connecte(request)
    if comptes.depasse(f"plugin:{client['id']}", 20, 3600):
        raise comptes.Refus(429, "Trop d'essais. Attends une heure.")
    return await plugins.connecter(client, req.service, req.jeton)


@app.post("/api/plugins/retirer")
async def retirer_plugin(req: Plugin, request: Request):
    return await plugins.retirer(await client_connecte(request), req.service)


@app.post("/api/plugins/github/debut")
async def github_debut(request: Request):
    client = await client_connecte(request)
    if comptes.depasse(f"plugin:{client['id']}", 20, 3600):
        raise comptes.Refus(429, "Trop d'essais. Attends une heure.")
    return await plugins.github_debut(client, client_ia())


@app.post("/api/plugins/github/suite")
async def github_suite(request: Request):
    return await plugins.github_suite(await client_connecte(request), client_ia())


class FichierRecu(BaseModel):
    chemin: str
    contenu: str  # en base64, donc envoyé sans aucune modification


class Televersement(BaseModel):
    depot: str
    fichiers: list[FichierRecu] = []
    quand_meme: bool = False


@app.get("/api/plugins/github/depots")
async def github_depots(request: Request):
    return await plugins.github_depots(await client_connecte(request))


@app.post("/api/plugins/github/arbre")
async def github_arbre(req: Televersement, request: Request):
    return await plugins.github_arbre(await client_connecte(request), req.depot)


@app.post("/api/plugins/github/televerser")
async def github_televerser(request: Request):
    client = await client_connecte(request)
    plugins.exiger(client)
    if int(request.headers.get("content-length") or 10**9) > 15_000_000:  # avant de lire, pour protéger la mémoire
        raise comptes.Refus(413, "C'est trop lourd : 10 Mo au maximum en une fois.")
    if comptes.depasse(f"televerser:{client['id']}", 40, 3600):
        raise comptes.Refus(429, "Trop d'envois. Attends une heure.")
    try:
        req = Televersement(**await request.json())
    except (ValueError, TypeError):
        raise comptes.Refus(400, "Les fichiers sont mal arrivés. Réessaie.")
    return await plugins.github_televerser(client, req.depot, req.fichiers, req.quand_meme)


class Permission(BaseModel):
    id: str
    choix: str
    valeur: str = ""


@app.post("/api/permission")
async def repondre_permission(req: Permission, request: Request):
    plugins.repondre(await client_connecte(request), req.id, req.choix, req.valeur)
    return {"ok": True}


class EnPdf(BaseModel):
    titre: str = ""
    texte: str


@app.post("/api/pdf")
async def en_pdf(req: EnPdf, request: Request):
    client = await client_connecte(request)
    if comptes.depasse(f"pdf:{client['id']}", 30, 3600):
        raise comptes.Refus(429, "Beaucoup de PDF d'un coup. Réessaie dans une heure.")
    if not req.texte.strip():
        raise comptes.Refus(400, "Il n'y a pas de texte à mettre en PDF.")
    try:
        contenu = await asyncio.to_thread(fichiers.pdf, req.titre.strip()[:120], req.texte, comptes.NOM_IA)
    except ImportError:
        raise comptes.Refus(503, "Ajoute « reportlab » dans requirements.txt pour créer des PDF.")
    return Response(contenu, media_type="application/pdf", headers={"Content-Disposition": 'attachment; filename="reponse.pdf"'})


reponses.preparer_cle(str(robot.JETON or ""))
robot.installer(app, run_agent, avec_battements, transcrire, tester_ia)
application.installer(app)
