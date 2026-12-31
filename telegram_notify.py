"""
DARK KEVIN ★ — Notifications Telegram envoyées depuis le serveur web.

Le serveur web (server.py) et le bot administrateur (telegram_runner.py)
tournent dans deux processus séparés sur Render. Pour notifier l'admin
d'un évènement (nouvelle connexion Google, demande d'upgrade...), le
serveur web envoie directement un message via l'API HTTP de Telegram,
avec des boutons inline. Quand l'admin clique sur un bouton, Telegram
livre le callback au worker qui, lui, est en polling (telegram_bot.py) et
sait comment le traiter — les deux partagent la même base PostgreSQL.
"""

import logging
import requests

logger = logging.getLogger("dark_kevin.telegram_notify")

TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"


def send_admin_message(bot_token, admin_id, text, buttons=None, timeout=10):
    """buttons: liste de listes de tuples (label, callback_data)."""
    if not bot_token or not admin_id:
        logger.warning("Notification Telegram ignorée : bot/admin non configuré.")
        return False

    payload = {
        "chat_id": admin_id,
        "text": text,
        "parse_mode": "Markdown",
    }
    if buttons:
        payload["reply_markup"] = {
            "inline_keyboard": [
                [{"text": label, "callback_data": cb} for (label, cb) in row]
                for row in buttons
            ]
        }

    url = TELEGRAM_API.format(token=bot_token, method="sendMessage")
    try:
        resp = requests.post(url, json=payload, timeout=timeout)
        if resp.status_code != 200:
            logger.warning(f"Échec notification Telegram: {resp.status_code} {resp.text}")
            return False
        return True
    except requests.exceptions.RequestException as e:
        logger.warning(f"Erreur réseau notification Telegram: {e}")
        return False
