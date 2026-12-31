"""
DARK KEVIN ★ — Modèles PostgreSQL (SQLAlchemy)

IMPORTANT :
- Aucune donnée n'est jamais supprimée ou réinitialisée automatiquement
  au démarrage de l'application (voir server.py : on utilise des
  migrations Alembic, jamais db.drop_all() / db.create_all() en prod).
"""

import uuid
import secrets
import hashlib
from datetime import datetime, timedelta

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def _uuid():
    return str(uuid.uuid4())


def hash_code(raw_code: str) -> str:
    """Empreinte sécurisée (SHA-256) d'un code d'accès. Le code brut n'est
    jamais stocké en base, seulement son empreinte."""
    return hashlib.sha256(raw_code.encode("utf-8")).hexdigest()


def generate_raw_code() -> str:
    """Génère un code d'accès lisible et difficile à deviner,
    ex: DK-7F3K-9QZP-XR2M"""
    chunk = lambda: secrets.token_hex(2).upper()
    return f"DK-{chunk()}-{chunk()}-{chunk()}"


# ---------------------------------------------------------------------------
# Codes d'accès
# ---------------------------------------------------------------------------
class AccessCode(db.Model):
    __tablename__ = "access_codes"

    id = db.Column(db.String(36), primary_key=True, default=_uuid)
    code_hash = db.Column(db.String(64), unique=True, nullable=False, index=True)
    label = db.Column(db.String(120), nullable=True)  # note libre admin

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)

    status = db.Column(db.String(20), default="active", nullable=False)
    # status: active | revoked | expired (recalculé dynamiquement aussi)

    max_sessions = db.Column(db.Integer, default=1, nullable=False)

    created_by_admin_id = db.Column(db.String(64), nullable=True)

    # Palier d'accès : dark (Dark 5.6, défaut) | pro (Dark Pro) | pro_max (Dark Pro Max)
    tier = db.Column(db.String(20), default="dark", nullable=False)

    sessions = db.relationship("UserSession", backref="access_code",
                                cascade="all, delete-orphan")
    usage_events = db.relationship("UsageEvent", backref="access_code",
                                    cascade="all, delete-orphan")

    def is_valid(self) -> bool:
        if self.status != "active":
            return False
        if self.expires_at and self.expires_at < datetime.utcnow():
            return False
        return True

    def active_session_count(self) -> int:
        return sum(1 for s in self.sessions if s.occupies_slot())

    def to_admin_dict(self):
        return {
            "id": self.id,
            "code_hash_preview": self.code_hash[:10] + "…",
            "label": self.label,
            "created_at": self.created_at.isoformat(),
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "status": self.effective_status(),
            "max_sessions": self.max_sessions,
            "active_sessions": self.active_session_count(),
            "tier": self.tier,
        }

    def effective_status(self):
        if self.status == "revoked":
            return "revoked"
        if self.expires_at and self.expires_at < datetime.utcnow():
            return "expired"
        return "active"


# ---------------------------------------------------------------------------
# Sessions utilisateur (une session = un appareil/navigateur connecté via un code)
# ---------------------------------------------------------------------------
class UserSession(db.Model):
    __tablename__ = "user_sessions"

    id = db.Column(db.String(36), primary_key=True, default=_uuid)
    access_code_id = db.Column(db.String(36), db.ForeignKey("access_codes.id"),
                                nullable=False, index=True)

    session_token_hash = db.Column(db.String(64), unique=True, nullable=False, index=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    last_seen_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=True)

    revoked_at = db.Column(db.DateTime, nullable=True)
    revoked_reason = db.Column(db.String(120), nullable=True)

    ip_address = db.Column(db.String(64), nullable=True)
    user_agent = db.Column(db.String(255), nullable=True)

    # --- Flux d'approbation Google + admin ---
    # awaiting_google  : code validé, en attente de connexion Google
    # awaiting_approval: Google connecté, en attente d'approbation admin (Telegram)
    # approved         : accès complet au chat
    # rejected         : refusé par l'admin
    approval_status = db.Column(db.String(20), default="awaiting_google", nullable=False)

    google_email = db.Column(db.String(255), nullable=True)
    google_name = db.Column(db.String(255), nullable=True)

    # --- Suspension temporaire (décidée depuis Telegram) ---
    suspended_until = db.Column(db.DateTime, nullable=True)
    suspension_reason = db.Column(db.String(255), nullable=True)

    conversations = db.relationship("Conversation", backref="session",
                                     cascade="all, delete-orphan")

    def is_suspended(self) -> bool:
        return bool(self.suspended_until and self.suspended_until > datetime.utcnow())

    def is_valid(self) -> bool:
        """Session utilisable pour discuter avec DARK KEVIN (approuvée, non
        suspendue, non révoquée, non expirée)."""
        if self.revoked_at is not None:
            return False
        if self.expires_at and self.expires_at < datetime.utcnow():
            return False
        if self.approval_status != "approved":
            return False
        if self.is_suspended():
            return False
        return True

    def occupies_slot(self) -> bool:
        """Compte comme une session active pour la limite max_sessions du
        code, qu'elle soit déjà approuvée ou encore en attente."""
        if self.revoked_at is not None:
            return False
        if self.approval_status == "rejected":
            return False
        if self.expires_at and self.expires_at < datetime.utcnow():
            return False
        return True


# ---------------------------------------------------------------------------
# Conversations & messages
# ---------------------------------------------------------------------------
class Conversation(db.Model):
    __tablename__ = "conversations"

    id = db.Column(db.String(36), primary_key=True, default=_uuid)
    session_id = db.Column(db.String(36), db.ForeignKey("user_sessions.id"),
                            nullable=False, index=True)
    title = db.Column(db.String(200), default="Nouvelle conversation")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    deleted_at = db.Column(db.DateTime, nullable=True)  # suppression logique

    # Résumé compressé de la partie "ancienne" de la conversation, utilisé
    # quand l'historique devient trop long pour tenir dans le contexte de
    # Grok. Régénéré uniquement quand nécessaire (voir modules/ai_grok.py).
    summary = db.Column(db.Text, nullable=True)
    summary_covers_up_to = db.Column(db.DateTime, nullable=True)

    messages = db.relationship("Message", backref="conversation",
                                cascade="all, delete-orphan",
                                order_by="Message.created_at")

    def to_dict(self, with_messages=False):
        data = {
            "id": self.id,
            "title": self.title,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }
        if with_messages:
            data["messages"] = [m.to_dict() for m in self.messages]
        return data


class Message(db.Model):
    __tablename__ = "messages"

    id = db.Column(db.String(36), primary_key=True, default=_uuid)
    conversation_id = db.Column(db.String(36), db.ForeignKey("conversations.id"),
                                 nullable=False, index=True)
    role = db.Column(db.String(20), nullable=False)  # user | assistant | system
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "role": self.role,
            "content": self.content,
            "created_at": self.created_at.isoformat(),
        }


# ---------------------------------------------------------------------------
# Journal des événements de connexion
# ---------------------------------------------------------------------------
class LoginEvent(db.Model):
    __tablename__ = "login_events"

    id = db.Column(db.String(36), primary_key=True, default=_uuid)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    ip_address = db.Column(db.String(64), nullable=True)
    success = db.Column(db.Boolean, nullable=False)
    reason = db.Column(db.String(120), nullable=True)  # invalid_code, expired, revoked, ok...
    access_code_id = db.Column(db.String(36), nullable=True)


# ---------------------------------------------------------------------------
# Journal des actions administrateur (Telegram)
# ---------------------------------------------------------------------------
class AdminAction(db.Model):
    __tablename__ = "admin_actions"

    id = db.Column(db.String(36), primary_key=True, default=_uuid)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    admin_id = db.Column(db.String(64), nullable=False)
    action = db.Column(db.String(80), nullable=False)
    target = db.Column(db.String(120), nullable=True)
    details = db.Column(db.Text, nullable=True)


# ---------------------------------------------------------------------------
# Suivi des appels à l'API Grok (statistiques + quotas)
# ---------------------------------------------------------------------------
class UpgradeRequest(db.Model):
    """Demande d'un utilisateur pour passer à Dark Pro / Dark Pro Max.
    Aucun paiement n'est traité ici : ceci notifie simplement l'admin par
    Telegram, qui gère la suite manuellement (contact direct, puis création
    d'un nouveau code avec le bon palier)."""
    __tablename__ = "upgrade_requests"

    id = db.Column(db.String(36), primary_key=True, default=_uuid)
    session_id = db.Column(db.String(36), db.ForeignKey("user_sessions.id"), nullable=False)
    requested_tier = db.Column(db.String(20), nullable=False)  # pro | pro_max
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    status = db.Column(db.String(20), default="pending", nullable=False)  # pending|handled


class UsageEvent(db.Model):
    __tablename__ = "usage_events"

    id = db.Column(db.String(36), primary_key=True, default=_uuid)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    access_code_id = db.Column(db.String(36), db.ForeignKey("access_codes.id"),
                                nullable=True, index=True)
    session_id = db.Column(db.String(36), nullable=True)
    status = db.Column(db.String(20), nullable=False)  # success | error | rate_limited
    error_type = db.Column(db.String(80), nullable=True)
    model = db.Column(db.String(80), nullable=True)
    prompt_tokens = db.Column(db.Integer, nullable=True)
    completion_tokens = db.Column(db.Integer, nullable=True)
