"""
DARK KEVIN ★ — Module d'intégration Grok (xAI)

L'API xAI est compatible avec le format "Chat Completions" d'OpenAI :
endpoint POST {XAI_API_BASE}/chat/completions, avec un header
Authorization: Bearer <XAI_API_KEY>.

⚠️ Vérifie toujours la documentation officielle xAI (https://docs.x.ai)
avant déploiement : le nom du modèle par défaut et les paramètres pris en
charge (temperature, max_tokens, stream...) peuvent évoluer. XAI_MODEL est
configurable par variable d'environnement pour cette raison.

Cet appel ne se fait JAMAIS depuis le navigateur : uniquement depuis ce
module, côté serveur.
"""

import json
import time
from datetime import datetime, timedelta

import requests

from modules.db import db, UsageEvent


class GrokError(Exception):
    """Erreur générique remontée à l'appelant, avec un message sûr à afficher."""
    def __init__(self, message, error_type="unknown", status_code=502):
        super().__init__(message)
        self.message = message
        self.error_type = error_type
        self.status_code = status_code


# Compteurs en mémoire pour la limite "par minute" (rapide, peu coûteux).
# La limite quotidienne, elle, s'appuie sur UsageEvent en base (fiable même
# après un redémarrage de l'instance Render).
_minute_counters = {}  # access_code_id -> list[datetime]


def _check_minute_limit(access_code_id, limit_per_minute):
    now = datetime.utcnow()
    bucket = _minute_counters.setdefault(access_code_id, [])
    bucket[:] = [t for t in bucket if now - t < timedelta(minutes=1)]
    if len(bucket) >= limit_per_minute:
        return False
    bucket.append(now)
    return True


def _check_daily_limit(access_code_id, limit_per_day):
    since = datetime.utcnow() - timedelta(days=1)
    count = UsageEvent.query.filter(
        UsageEvent.access_code_id == access_code_id,
        UsageEvent.created_at >= since,
        UsageEvent.status == "success",
    ).count()
    return count < limit_per_day


def check_rate_limits(access_code_id, cfg):
    if not _check_minute_limit(access_code_id, cfg["AI_MINUTE_REQUEST_LIMIT"]):
        raise GrokError(
            "Trop de requêtes en peu de temps. Patiente quelques secondes.",
            error_type="rate_limited_local", status_code=429,
        )
    if not _check_daily_limit(access_code_id, cfg["AI_DAILY_REQUEST_LIMIT"]):
        raise GrokError(
            "Limite quotidienne de requêtes IA atteinte pour ce code d'accès.",
            error_type="quota_exceeded", status_code=429,
        )


def is_configured(cfg):
    return bool(cfg.get("XAI_API_KEY"))


def _record_usage(access_code_id, session_id, status, error_type=None,
                   model=None, prompt_tokens=None, completion_tokens=None):
    db.session.add(UsageEvent(
        access_code_id=access_code_id,
        session_id=session_id,
        status=status,
        error_type=error_type,
        model=model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    ))
    db.session.commit()


def stream_chat_completion(messages, cfg, access_code_id=None, session_id=None):
    """
    Générateur qui produit des fragments de texte (str) au fur et à mesure
    de la réponse de Grok, pour un affichage progressif côté client.

    Lève GrokError en cas de problème (clé absente, timeout, quota,
    facturation, erreur serveur xAI...).
    """
    if not is_configured(cfg):
        raise GrokError(
            "Le moteur IA n'est pas configuré (clé xAI absente). "
            "Mode démonstration actif : aucune réponse de Grok ne peut être "
            "générée.",
            error_type="not_configured", status_code=503,
        )

    url = f"{cfg['XAI_API_BASE']}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['XAI_API_KEY']}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": cfg["XAI_MODEL"],
        "messages": messages,
        "temperature": cfg["XAI_TEMPERATURE"],
        "max_tokens": cfg["XAI_MAX_TOKENS"],
        "stream": True,
    }

    try:
        response = requests.post(
            url, headers=headers, json=payload,
            stream=True, timeout=cfg["XAI_TIMEOUT_SECONDS"],
        )
    except requests.exceptions.Timeout:
        _record_usage(access_code_id, session_id, "error", "timeout")
        raise GrokError(
            "Grok met trop de temps à répondre. Réessaie dans un instant.",
            error_type="timeout", status_code=504,
        )
    except requests.exceptions.ConnectionError:
        _record_usage(access_code_id, session_id, "error", "connection_error")
        raise GrokError(
            "Impossible de joindre Grok actuellement. Le service est peut-être "
            "indisponible.",
            error_type="connection_error", status_code=502,
        )

    if response.status_code == 401:
        _record_usage(access_code_id, session_id, "error", "auth_error")
        raise GrokError(
            "Authentification auprès de Grok refusée. Vérifie la clé API côté "
            "serveur (XAI_API_KEY).",
            error_type="auth_error", status_code=502,
        )
    if response.status_code == 429:
        _record_usage(access_code_id, session_id, "error", "provider_rate_limited")
        raise GrokError(
            "Grok signale une limite de requêtes atteinte côté fournisseur. "
            "Réessaie dans quelques instants.",
            error_type="provider_rate_limited", status_code=429,
        )
    if response.status_code == 402:
        _record_usage(access_code_id, session_id, "error", "billing_error")
        raise GrokError(
            "Problème de facturation ou de crédits sur le compte xAI.",
            error_type="billing_error", status_code=502,
        )
    if response.status_code >= 500:
        _record_usage(access_code_id, session_id, "error", "provider_server_error")
        raise GrokError(
            "Grok rencontre une erreur interne. Réessaie plus tard.",
            error_type="provider_server_error", status_code=502,
        )
    if response.status_code != 200:
        _record_usage(access_code_id, session_id, "error",
                       f"http_{response.status_code}")
        raise GrokError(
            "Erreur inattendue lors de l'appel à Grok.",
            error_type=f"http_{response.status_code}", status_code=502,
        )

    full_text_parts = []
    prompt_tokens = None
    completion_tokens = None

    try:
        for raw_line in response.iter_lines(decode_unicode=True):
            if not raw_line:
                continue
            if raw_line.startswith("data:"):
                data_str = raw_line[len("data:"):].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices", [])
                if choices:
                    delta = choices[0].get("delta", {})
                    piece = delta.get("content")
                    if piece:
                        full_text_parts.append(piece)
                        yield piece
                usage = chunk.get("usage")
                if usage:
                    prompt_tokens = usage.get("prompt_tokens")
                    completion_tokens = usage.get("completion_tokens")
    except requests.exceptions.ChunkedEncodingError:
        _record_usage(access_code_id, session_id, "error", "stream_interrupted")
        raise GrokError(
            "La connexion avec Grok a été interrompue en cours de réponse.",
            error_type="stream_interrupted", status_code=502,
        )

    _record_usage(access_code_id, session_id, "success",
                   model=cfg["XAI_MODEL"],
                   prompt_tokens=prompt_tokens,
                   completion_tokens=completion_tokens)


def summarize_messages(messages_to_compress, previous_summary, cfg):
    """
    Compresse une portion ancienne de la conversation en un résumé concis,
    via un appel non-streamé à Grok. Utilisé quand l'historique devient trop
    long pour tenir dans le contexte (voir server.py).

    Lève GrokError en cas de problème ; l'appelant doit alors se rabattre
    sur l'historique brut tronqué plutôt que planter.
    """
    if not is_configured(cfg):
        raise GrokError("Moteur IA non configuré.", error_type="not_configured")

    instruction = (
        "Tu es un module de compression de mémoire pour DARK KEVIN. "
        "Résume fidèlement et de façon concise (10 lignes maximum) les points "
        "importants de l'échange suivant : décisions prises, informations "
        "données par l'utilisateur, sujets abordés, préférences exprimées. "
        "N'invente rien. Écris le résumé à la troisième personne, en "
        "français, sans commentaire additionnel."
    )

    convo_text = ""
    if previous_summary:
        convo_text += f"[Résumé précédent]\n{previous_summary}\n\n"
    convo_text += "[Nouveaux échanges à intégrer]\n"
    for m in messages_to_compress:
        role = "Utilisateur" if m["role"] == "user" else "DARK KEVIN"
        convo_text += f"{role}: {m['content']}\n"

    url = f"{cfg['XAI_API_BASE']}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['XAI_API_KEY']}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": cfg["XAI_MODEL"],
        "messages": [
            {"role": "system", "content": instruction},
            {"role": "user", "content": convo_text},
        ],
        "temperature": 0.2,
        "max_tokens": 500,
        "stream": False,
    }

    try:
        response = requests.post(url, headers=headers, json=payload,
                                  timeout=cfg["XAI_TIMEOUT_SECONDS"])
    except requests.exceptions.RequestException:
        raise GrokError("Impossible de contacter Grok pour la compression.",
                         error_type="connection_error")

    if response.status_code != 200:
        raise GrokError("Échec de la compression de l'historique.",
                         error_type=f"http_{response.status_code}")

    data = response.json()
    try:
        return data["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError):
        raise GrokError("Réponse de compression invalide.", error_type="parse_error")
