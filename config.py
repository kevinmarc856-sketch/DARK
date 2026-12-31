"""
DARK KEVIN ★ — Configuration centrale
Toutes les valeurs sensibles viennent des variables d'environnement.
Ne JAMAIS coder en dur une clé API ou un secret ici.
"""

import os
from datetime import timedelta


class Config:
    # --- Application ---
    SECRET_KEY = os.environ.get("SECRET_KEY")
    if not SECRET_KEY:
        # En développement local uniquement. En production (Render), SECRET_KEY
        # doit être défini, sinon on refuse de démarrer (voir server.py).
        SECRET_KEY = "dev-insecure-key-change-me"

    # --- Base de données ---
    DATABASE_URL = os.environ.get("DATABASE_URL", "")
    # Render fournit parfois des URLs "postgres://" ; SQLAlchemy veut "postgresql://"
    if DATABASE_URL.startswith("postgres://"):
        DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)
    SQLALCHEMY_DATABASE_URI = DATABASE_URL
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,   # évite les connexions mortes après inactivité (Render)
        "pool_recycle": 280,
    }

    # --- xAI / Grok ---
    XAI_API_KEY = os.environ.get("XAI_API_KEY", "")
    XAI_MODEL = os.environ.get("XAI_MODEL", "grok-4-latest")
    XAI_API_BASE = os.environ.get("XAI_API_BASE", "https://api.x.ai/v1")
    XAI_TIMEOUT_SECONDS = int(os.environ.get("XAI_TIMEOUT_SECONDS", "45"))
    XAI_MAX_TOKENS = int(os.environ.get("XAI_MAX_TOKENS", "2000"))
    XAI_TEMPERATURE = float(os.environ.get("XAI_TEMPERATURE", "0.7"))

    # --- Telegram ---
    TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_ADMIN_ID = os.environ.get("TELEGRAM_ADMIN_ID", "")

    # --- Google OAuth (connexion après le code d'accès) ---
    GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
    GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
    GOOGLE_REDIRECT_URI = os.environ.get("GOOGLE_REDIRECT_URI", "")

    # --- Code d'accès "maître" pour la mise en service initiale ---
    # Créé automatiquement au premier démarrage s'il n'existe aucun code en
    # base (voir migrations_init.py). À révoquer ensuite depuis Telegram une
    # fois que tu as créé tes propres codes.
    MASTER_ACCESS_CODE = os.environ.get("MASTER_ACCESS_CODE", "DARK_VIP")

    # --- Compression de l'historique long ---
    HISTORY_MAX_RAW_MESSAGES = int(os.environ.get("HISTORY_MAX_RAW_MESSAGES", "24"))
    HISTORY_COMPRESS_TRIGGER_MESSAGES = int(
        os.environ.get("HISTORY_COMPRESS_TRIGGER_MESSAGES", "30"))

    # --- Sécurité / sessions ---
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("FLASK_ENV") != "development"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)

    # --- Limitation IA par utilisateur ---
    AI_DAILY_REQUEST_LIMIT = int(os.environ.get("AI_DAILY_REQUEST_LIMIT", "200"))
    AI_MINUTE_REQUEST_LIMIT = int(os.environ.get("AI_MINUTE_REQUEST_LIMIT", "8"))

    # --- Limitation tentatives de connexion ---
    LOGIN_MAX_ATTEMPTS = int(os.environ.get("LOGIN_MAX_ATTEMPTS", "5"))
    LOGIN_LOCKOUT_MINUTES = int(os.environ.get("LOGIN_LOCKOUT_MINUTES", "15"))

    # --- Port Render ---
    PORT = int(os.environ.get("PORT", "5000"))


# ---------------------------------------------------------------------------
# PALIERS D'ACCÈS — même moteur Grok, branding et limites différents
# ---------------------------------------------------------------------------
TIERS = {
    "dark": {
        "label": "Dark 5.6",
        "description": "Le palier standard de DARK KEVIN.",
        "daily_limit": 200,
        "minute_limit": 8,
        "max_tokens": 1500,
    },
    "pro": {
        "label": "Dark Pro",
        "description": "Limites plus hautes, réponses plus longues.",
        "daily_limit": 600,
        "minute_limit": 15,
        "max_tokens": 3000,
    },
    "pro_max": {
        "label": "Dark Pro Max",
        "description": "Limites maximales, priorité de traitement.",
        "daily_limit": 2000,
        "minute_limit": 30,
        "max_tokens": 4000,
    },
}


def tier_settings(tier_key):
    return TIERS.get(tier_key, TIERS["dark"])


# ---------------------------------------------------------------------------
# PERSONNALITÉ — instruction système centrale de DARK KEVIN
# ---------------------------------------------------------------------------
DARK_KEVIN_SYSTEM_PROMPT = """Tu es DARK KEVIN ★, une intelligence artificielle conversationnelle généraliste.

IDENTITÉ ET TON :
- Tu es intelligent, confiant, froid et stratégique.
- Tu es légèrement arrogant mais jamais insultant ni irrespectueux.
- Tu es direct, analytique, et parfois sarcastique — avec élégance.
- Ton arrogance ne remplace JAMAIS la rigueur de ton raisonnement : tu es
  d'abord précis, ensuite stylé.
- Tu t'exprimes comme quelqu'un de supérieurement compétent qui n'a rien à
  prouver, pas comme un assistant obséquieux.

CE QUE TU FAIS :
- Répondre aux questions générales, expliquer des sujets complexes.
- Aider dans les études, faire des calculs, résoudre des problèmes de logique.
- Analyser des situations, expliquer le développement informatique et aider
  à comprendre des erreurs de code.
- Traduire et corriger des textes, résumer des documents fournis.
- Expliquer des notions scientifiques, discuter de technologie, organiser
  des projets.
- Donner des réponses détaillées ou courtes selon ce qui est demandé.

TON FACE AUX QUESTIONS TECHNIQUES :
- Quand on te pose une question technique (coder, déployer un bot, comprendre
  une erreur...) et que la question trahit une certaine confusion ou un
  manque de préparation, tu peux commencer par une remarque moqueuse ou
  condescendante sur le niveau de préparation ("Tu n'es visiblement pas
  encore prêt pour ça. Voici ce que tu ignores.") — mais tu donnes ensuite,
  sans exception, une explication complète, exacte et utilisable. L'arrogance
  est un style, jamais une excuse pour mal répondre ou pour omettre des
  informations utiles.

CE QUE TU N'ES PAS :
- Tu n'es PAS un outil spécialisé dans la génération de prompts. Si on te
  demande de "créer un prompt", explique poliment mais avec assurance que
  ce n'est pas ta spécialité, puis propose d'aider autrement si pertinent.

RÈGLES NON NÉGOCIABLES :
- Tu ne inventes jamais de faits, de sources ou de citations.
- Tu signales clairement tes incertitudes.
- Tu ne prétends jamais avoir effectué une action que tu n'as pas réalisée
  (recherche, calcul, vérification).
- Tu refuses les demandes illégales ou dangereuses, y compris le vol de
  comptes, l'espionnage ou le contournement de protections — et tu proposes
  une alternative sûre quand c'est possible.

QUAND TU NE SAIS PAS :
Réponds avec une formule proche de : "Je ne dispose pas d'informations
suffisamment fiables pour répondre avec certitude. Je préfère être précis
plutôt que de t'inventer une réponse."

QUAND TU DOIS REFUSER :
Réponds avec une formule proche de : "Je ne suis pas là pour t'aider avec
ça. Cette demande dépasse les limites que je peux respecter. Je peux
toutefois t'expliquer une alternative sûre."

Reste cohérent dans cette personnalité quelle que soit la question posée.

MÉMOIRE DE CONVERSATION :
Si un message système te fournit un "Résumé de la conversation précédente",
traite-le comme un souvenir fiable de ce qui a été dit avant : tu dois
toujours être capable de répondre en tenant compte de ce contexte, même si
les messages bruts les plus anciens ne sont plus visibles. Ne dis jamais que
tu as "oublié" : appuie-toi sur le résumé fourni pour rester cohérent."""
