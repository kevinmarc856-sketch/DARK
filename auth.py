"""
DARK KEVIN ★ — Authentification par code d'accès privé.

Flux :
1. L'utilisateur saisit un code sur la page de connexion.
2. Le serveur calcule l'empreinte SHA-256 du code et cherche l'AccessCode.
3. Si le code est valide (actif, non expiré, non révoqué) et que la limite
   de sessions n'est pas atteinte, une UserSession est créée et un jeton de
   session (différent du code) est stocké côté client dans un cookie Flask
   signé (httponly, secure).
4. Chaque requête au chat vérifie que la session existe toujours et n'a
   pas été révoquée par l'administrateur (déconnexion forcée via Telegram).
"""

import secrets
import hashlib
from datetime import datetime, timedelta
from functools import wraps

from flask import session, jsonify, request, g

from modules.db import db, AccessCode, UserSession, LoginEvent

# Tentatives de connexion par IP (en mémoire ; suffisant pour une seule
# instance Render ; pour plusieurs instances, déplacer vers Redis/DB).
_login_attempts = {}  # ip -> list[datetime]


def _client_ip():
    # Render passe par un proxy : on regarde X-Forwarded-For en priorité.
    fwd = request.headers.get("X-Forwarded-For", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.remote_addr or "unknown"


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def is_ip_locked_out(ip: str, max_attempts: int, lockout_minutes: int) -> bool:
    now = datetime.utcnow()
    attempts = _login_attempts.get(ip, [])
    attempts = [t for t in attempts if now - t < timedelta(minutes=lockout_minutes)]
    _login_attempts[ip] = attempts
    return len(attempts) >= max_attempts


def register_failed_attempt(ip: str):
    _login_attempts.setdefault(ip, []).append(datetime.utcnow())


def clear_attempts(ip: str):
    _login_attempts.pop(ip, None)


def validate_code_and_create_session(raw_code: str, app_config):
    """Retourne (ok: bool, message: str, session_token: str|None)."""
    from modules.db import hash_code

    ip = _client_ip()

    if is_ip_locked_out(ip, app_config["LOGIN_MAX_ATTEMPTS"],
                         app_config["LOGIN_LOCKOUT_MINUTES"]):
        return False, "Trop de tentatives. Réessaie plus tard.", None

    code_hash = hash_code(raw_code.strip())
    access_code = AccessCode.query.filter_by(code_hash=code_hash).first()

    def _log(success, reason):
        db.session.add(LoginEvent(
            ip_address=ip, success=success, reason=reason,
            access_code_id=access_code.id if access_code else None,
        ))
        db.session.commit()

    if not access_code:
        register_failed_attempt(ip)
        _log(False, "invalid_code")
        return False, "Code invalide.", None

    if access_code.status == "revoked":
        register_failed_attempt(ip)
        _log(False, "revoked")
        return False, "Ce code a été révoqué.", None

    if access_code.expires_at and access_code.expires_at < datetime.utcnow():
        register_failed_attempt(ip)
        _log(False, "expired")
        return False, "Ce code a expiré.", None

    if access_code.active_session_count() >= access_code.max_sessions:
        register_failed_attempt(ip)
        _log(False, "session_limit_reached")
        return False, "Limite de sessions atteinte pour ce code.", None

    # Code valide : on crée une session "en attente de connexion Google".
    # L'accès complet au chat ne sera accordé qu'après connexion Google
    # ET approbation de l'administrateur sur Telegram.
    raw_token = secrets.token_urlsafe(48)
    user_session = UserSession(
        access_code_id=access_code.id,
        session_token_hash=hash_session_token(raw_token),
        expires_at=datetime.utcnow() + timedelta(hours=12),
        ip_address=ip,
        user_agent=request.headers.get("User-Agent", "")[:255],
        approval_status="awaiting_google",
    )
    db.session.add(user_session)
    db.session.commit()

    clear_attempts(ip)
    _log(True, "ok")

    return True, "Code valide. Connecte-toi maintenant avec Google.", raw_token


def get_current_session_any():
    """Récupère la UserSession associée au cookie, quel que soit son statut
    d'approbation (utile pour piloter l'écran d'attente / Google / etc.)."""
    raw_token = session.get("dk_session_token")
    if not raw_token:
        return None
    token_hash = hash_session_token(raw_token)
    user_session = UserSession.query.filter_by(session_token_hash=token_hash).first()
    if not user_session:
        return None
    if user_session.revoked_at is not None:
        return None
    if not user_session.access_code or user_session.access_code.status == "revoked":
        return None
    return user_session


def get_current_session():
    """Récupère la UserSession uniquement si elle est pleinement approuvée
    et utilisable pour discuter avec DARK KEVIN."""
    user_session = get_current_session_any()
    if not user_session or not user_session.is_valid():
        return None
    if not user_session.access_code or not user_session.access_code.is_valid():
        return None
    return user_session


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        user_session = get_current_session()
        if not user_session:
            return jsonify({"error": "unauthenticated",
                             "message": "Session invalide ou expirée."}), 401
        user_session.last_seen_at = datetime.utcnow()
        db.session.commit()
        g.user_session = user_session
        return f(*args, **kwargs)
    return wrapper


def logout_current_session():
    user_session = get_current_session()
    if user_session:
        user_session.revoked_at = datetime.utcnow()
        user_session.revoked_reason = "user_logout"
        db.session.commit()
    session.pop("dk_session_token", None)
