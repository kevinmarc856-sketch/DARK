"""
DARK KEVIN ★ — Lanceur du bot Telegram administrateur.

Ce script est destiné à tourner comme un "Background Worker" séparé sur
Render (voir render.yaml), en parallèle du service web. Il partage la même
base PostgreSQL que serveur.py via modules/db.py.

Démarrage local : python telegram_runner.py
"""

import os
import sys

from flask import Flask

from config import Config
from modules.db import db
from modules.telegram_bot import build_telegram_application


def create_flask_context_app():
    """Une app Flask minimale, uniquement pour fournir un contexte SQLAlchemy
    au bot Telegram (qui a besoin d'accéder à la même base)."""
    app = Flask(__name__)
    app.config.from_object(Config)
    db.init_app(app)
    return app


def main():
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN")
    admin_id = os.environ.get("TELEGRAM_ADMIN_ID")

    if not bot_token or not admin_id:
        print("[DARK KEVIN] TELEGRAM_BOT_TOKEN ou TELEGRAM_ADMIN_ID manquant. "
              "Le bot Telegram ne démarre pas.")
        sys.exit(1)

    flask_app = create_flask_context_app()

    flask_config = {
        "XAI_API_KEY": Config.XAI_API_KEY,
        "XAI_MODEL": Config.XAI_MODEL,
        "AI_DAILY_REQUEST_LIMIT": Config.AI_DAILY_REQUEST_LIMIT,
        "AI_MINUTE_REQUEST_LIMIT": Config.AI_MINUTE_REQUEST_LIMIT,
    }

    application = build_telegram_application(bot_token, admin_id, flask_app, flask_config)

    print("[DARK KEVIN] Bot Telegram administrateur démarré.")
    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
