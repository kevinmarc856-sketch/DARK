"""
DARK KEVIN ★ — Serveur principal (Flask)

Routes :
- GET  /                      -> page de connexion par code
- GET  /chat                  -> interface de conversation (si authentifié)
- POST /api/login             -> vérification du code d'accès
- POST /api/logout            -> déconnexion de la session courante
- GET  /api/me                -> état de la session courante
- GET  /api/conversations     -> liste des conversations de l'utilisateur
- POST /api/conversations     -> nouvelle conversation
- DELETE /api/conversations/<id> -> suppression (logique) d'une conversation
- GET  /api/conversations/<id>/messages -> historique des messages
- POST /api/chat              -> envoie un message et stream la réponse Grok
- GET  /api/status            -> disponibilité du moteur IA (pour l'UI)
"""

import os
import sys
import secrets
import logging
from datetime import datetime, timedelta

from flask import Flask, request, jsonify, render_template, session, Response, g, redirect

from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from config import Config, DARK_KEVIN_SYSTEM_PROMPT, TIERS, tier_settings
from modules.db import db, Conversation, Message, UserSession, UpgradeRequest
from modules.auth import (
    validate_code_and_create_session, get_current_session, get_current_session_any,
    login_required, logout_current_session,
)
from modules.ai_grok import (
    stream_chat_completion, GrokError, check_rate_limits, is_configured,
    summarize_messages,
)
from modules import google_oauth
from modules.telegram_notify import send_admin_message

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("dark_kevin")


def create_app():
    app = Flask(
        __name__,
        template_folder="web-app",
        static_folder="web-app/static",
    )
    app.config.from_object(Config)

    # En production, exiger un vrai SECRET_KEY (sinon les sessions ne sont
    # pas fiables entre redémarrages / plusieurs instances).
    if os.environ.get("FLASK_ENV") != "development" and \
            app.config["SECRET_KEY"] == "dev-insecure-key-change-me":
        logger.warning(
            "⚠️ SECRET_KEY n'est pas défini en production ! "
            "Définis la variable d'environnement SECRET_KEY sur Render."
        )

    db.init_app(app)

    limiter = Limiter(
        get_remote_address,
        app=app,
        default_limits=["200 per hour"],
        storage_uri="memory://",
    )

    # -------------------------------------------------------------------
    # Pages
    # -------------------------------------------------------------------
    @app.route("/")
    def login_page():
        pending = get_current_session_any()
        if pending:
            if pending.approval_status == "approved" and pending.is_valid():
                return render_template("chat.html")
            if pending.is_suspended():
                return render_template("waiting.html")
            if pending.approval_status in ("awaiting_google", "awaiting_approval", "rejected"):
                return render_template("waiting.html")
        return render_template("index.html")

    @app.route("/chat")
    def chat_page():
        existing = get_current_session()
        if not existing:
            return redirect("/")
        return render_template("chat.html")

    # -------------------------------------------------------------------
    # Connexion Google (étape 2, après le code d'accès)
    # -------------------------------------------------------------------
    @app.route("/auth/google/start")
    def google_start():
        pending = get_current_session_any()
        if not pending or pending.approval_status not in ("awaiting_google",):
            return redirect("/")

        google_cfg = {
            "GOOGLE_CLIENT_ID": app.config["GOOGLE_CLIENT_ID"],
            "GOOGLE_CLIENT_SECRET": app.config["GOOGLE_CLIENT_SECRET"],
            "GOOGLE_REDIRECT_URI": app.config["GOOGLE_REDIRECT_URI"],
        }
        if not google_oauth.is_configured(google_cfg):
            return "Connexion Google non configurée côté serveur (GOOGLE_CLIENT_ID/SECRET/REDIRECT_URI manquants).", 503

        state = secrets.token_urlsafe(24)
        session["google_oauth_state"] = state
        return redirect(google_oauth.build_auth_url(google_cfg, state))

    @app.route("/auth/google/callback")
    def google_callback():
        pending = get_current_session_any()
        if not pending or pending.approval_status not in ("awaiting_google",):
            return redirect("/")

        expected_state = session.pop("google_oauth_state", None)
        received_state = request.args.get("state")
        if not expected_state or expected_state != received_state:
            return "État OAuth invalide. Recommence la connexion.", 400

        code = request.args.get("code")
        if not code:
            return redirect("/")

        google_cfg = {
            "GOOGLE_CLIENT_ID": app.config["GOOGLE_CLIENT_ID"],
            "GOOGLE_CLIENT_SECRET": app.config["GOOGLE_CLIENT_SECRET"],
            "GOOGLE_REDIRECT_URI": app.config["GOOGLE_REDIRECT_URI"],
        }
        try:
            userinfo = google_oauth.exchange_code_for_userinfo(google_cfg, code)
        except google_oauth.GoogleAuthError as e:
            logger.warning(f"Échec connexion Google: {e}")
            return "Échec de la connexion Google. Réessaie.", 502

        pending.google_email = userinfo.get("email")
        pending.google_name = userinfo.get("name")
        pending.approval_status = "awaiting_approval"
        db.session.commit()

        tier_label = tier_settings(pending.access_code.tier)["label"]
        text = (
            "🔔 *Nouvelle demande d'accès à DARK KEVIN ★*\n\n"
            f"Compte Google : `{pending.google_email}`\n"
            f"Nom : {pending.google_name}\n"
            f"Palier du code : {tier_label}\n"
            f"Code (id) : `{pending.access_code_id[:8]}`\n"
            f"Session : `{pending.id[:8]}`\n\n"
            "Approuves-tu cet accès ?"
        )
        buttons = [[
            ("✅ Approuver", f"approve_login_{pending.id}"),
            ("❌ Refuser", f"reject_login_{pending.id}"),
        ]]
        send_admin_message(app.config["TELEGRAM_BOT_TOKEN"], app.config["TELEGRAM_ADMIN_ID"],
                            text, buttons=buttons)

        return redirect("/")

    # -------------------------------------------------------------------
    # Demande de passage vers un palier supérieur (notification admin only)
    # -------------------------------------------------------------------
    @app.route("/api/upgrade-request", methods=["POST"])
    @login_required
    def api_upgrade_request():
        data = request.get_json(silent=True) or {}
        requested_tier = data.get("tier")
        if requested_tier not in ("pro", "pro_max"):
            return jsonify({"error": "invalid_tier"}), 400

        req = UpgradeRequest(session_id=g.user_session.id, requested_tier=requested_tier)
        db.session.add(req)
        db.session.commit()

        tier_label = TIERS[requested_tier]["label"]
        text = (
            "💳 *Demande de passage de palier*\n\n"
            f"Compte Google : `{g.user_session.google_email}`\n"
            f"Palier demandé : *{tier_label}*\n"
            f"Session : `{g.user_session.id[:8]}`\n\n"
            "Contacte le client pour organiser le paiement, puis crée-lui un "
            "nouveau code avec le palier correspondant depuis le menu "
            "🔑 Créer un code."
        )
        send_admin_message(app.config["TELEGRAM_BOT_TOKEN"], app.config["TELEGRAM_ADMIN_ID"], text)

        return jsonify({"ok": True, "message":
                         "Demande envoyée à l'administrateur. Il te contactera pour la suite."})

    # -------------------------------------------------------------------
    # Auth API
    # -------------------------------------------------------------------
    @app.route("/api/login", methods=["POST"])
    @limiter.limit("10 per minute")
    def api_login():
        data = request.get_json(silent=True) or {}
        raw_code = (data.get("code") or "").strip()
        if not raw_code:
            return jsonify({"ok": False, "message": "Code requis."}), 400

        cfg = {
            "LOGIN_MAX_ATTEMPTS": app.config["LOGIN_MAX_ATTEMPTS"],
            "LOGIN_LOCKOUT_MINUTES": app.config["LOGIN_LOCKOUT_MINUTES"],
        }
        ok, message, token = validate_code_and_create_session(raw_code, cfg)
        if not ok:
            return jsonify({"ok": False, "message": message}), 401

        session.permanent = True
        session["dk_session_token"] = token
        return jsonify({"ok": True, "message": message})

    @app.route("/api/logout", methods=["POST"])
    def api_logout():
        logout_current_session()
        return jsonify({"ok": True})

    @app.route("/api/me")
    def api_me():
        pending = get_current_session_any()
        if not pending:
            return jsonify({"authenticated": False, "status": "none"})

        if pending.approval_status == "approved" and pending.is_valid():
            return jsonify({
                "authenticated": True,
                "status": "approved",
                "session_id": pending.id[:8],
                "tier": pending.access_code.tier,
                "tier_label": tier_settings(pending.access_code.tier)["label"],
                "expires_at": pending.access_code.expires_at.isoformat()
                if pending.access_code.expires_at else None,
            })

        status = pending.approval_status
        if pending.is_suspended():
            status = "suspended"

        return jsonify({
            "authenticated": False,
            "status": status,
            "google_email": pending.google_email,
            "suspended_until": pending.suspended_until.isoformat()
            if pending.is_suspended() else None,
        })

    @app.route("/api/status")
    def api_status():
        return jsonify({
            "ai_configured": is_configured({"XAI_API_KEY": app.config["XAI_API_KEY"]}),
            "model": app.config["XAI_MODEL"] if app.config["XAI_API_KEY"] else None,
        })

    # -------------------------------------------------------------------
    # Conversations API
    # -------------------------------------------------------------------
    @app.route("/api/conversations", methods=["GET"])
    @login_required
    def list_conversations():
        convs = Conversation.query.filter_by(
            session_id=g.user_session.id, deleted_at=None,
        ).order_by(Conversation.updated_at.desc()).all()
        return jsonify([c.to_dict() for c in convs])

    @app.route("/api/conversations", methods=["POST"])
    @login_required
    def create_conversation():
        conv = Conversation(session_id=g.user_session.id, title="Nouvelle conversation")
        db.session.add(conv)
        db.session.commit()
        return jsonify(conv.to_dict())

    @app.route("/api/conversations/<conv_id>", methods=["DELETE"])
    @login_required
    def delete_conversation(conv_id):
        from datetime import datetime
        conv = Conversation.query.filter_by(
            id=conv_id, session_id=g.user_session.id,
        ).first()
        if not conv:
            return jsonify({"error": "not_found"}), 404
        conv.deleted_at = datetime.utcnow()
        db.session.commit()
        return jsonify({"ok": True})

    @app.route("/api/conversations/<conv_id>/messages", methods=["GET"])
    @login_required
    def get_messages(conv_id):
        conv = Conversation.query.filter_by(
            id=conv_id, session_id=g.user_session.id,
        ).first()
        if not conv:
            return jsonify({"error": "not_found"}), 404
        return jsonify([m.to_dict() for m in conv.messages])

    # -------------------------------------------------------------------
    # Chat API (streaming)
    # -------------------------------------------------------------------
    @app.route("/api/chat", methods=["POST"])
    @login_required
    @limiter.limit("20 per minute")
    def api_chat():
        data = request.get_json(silent=True) or {}
        conv_id = data.get("conversation_id")
        user_message = (data.get("message") or "").strip()

        if not user_message:
            return jsonify({"error": "empty_message"}), 400
        if len(user_message) > 8000:
            return jsonify({"error": "message_too_long",
                             "message": "Message trop long (8000 caractères max)."}), 400

        conv = Conversation.query.filter_by(
            id=conv_id, session_id=g.user_session.id,
        ).first()
        if not conv:
            conv = Conversation(session_id=g.user_session.id, title=user_message[:60])
            db.session.add(conv)
            db.session.commit()

        user_msg = Message(conversation_id=conv.id, role="user", content=user_message)
        db.session.add(user_msg)
        db.session.commit()

        tier = tier_settings(g.user_session.access_code.tier)

        # --- Compression de l'historique long -----------------------------
        all_messages = Message.query.filter_by(conversation_id=conv.id) \
            .order_by(Message.created_at.asc()).all()

        if len(all_messages) > app.config["HISTORY_COMPRESS_TRIGGER_MESSAGES"]:
            keep_raw = app.config["HISTORY_MAX_RAW_MESSAGES"]
            to_compress = all_messages[:-keep_raw]
            recent = all_messages[-keep_raw:]
            # On ne recompresse que les messages pas encore couverts par un résumé.
            already_covered = conv.summary_covers_up_to
            new_to_compress = [m for m in to_compress
                                if not already_covered or m.created_at > already_covered]
            if new_to_compress:
                try:
                    compress_cfg = {
                        "XAI_API_KEY": app.config["XAI_API_KEY"],
                        "XAI_MODEL": app.config["XAI_MODEL"],
                        "XAI_API_BASE": app.config["XAI_API_BASE"],
                        "XAI_TIMEOUT_SECONDS": app.config["XAI_TIMEOUT_SECONDS"],
                    }
                    new_summary = summarize_messages(
                        [{"role": m.role, "content": m.content} for m in new_to_compress],
                        conv.summary, compress_cfg,
                    )
                    conv.summary = new_summary
                    conv.summary_covers_up_to = new_to_compress[-1].created_at
                    db.session.commit()
                except GrokError as e:
                    logger.warning(f"Compression d'historique échouée ({e.error_type}), "
                                    f"on retombe sur un historique brut tronqué.")
            history = recent
        else:
            history = all_messages

        messages_payload = [{"role": "system", "content": DARK_KEVIN_SYSTEM_PROMPT}]
        if conv.summary:
            messages_payload.append({
                "role": "system",
                "content": f"Résumé de la conversation précédente :\n{conv.summary}",
            })
        messages_payload += [{"role": m.role, "content": m.content} for m in history]

        cfg = {
            "XAI_API_KEY": app.config["XAI_API_KEY"],
            "XAI_MODEL": app.config["XAI_MODEL"],
            "XAI_API_BASE": app.config["XAI_API_BASE"],
            "XAI_TIMEOUT_SECONDS": app.config["XAI_TIMEOUT_SECONDS"],
            "XAI_MAX_TOKENS": tier["max_tokens"],
            "XAI_TEMPERATURE": app.config["XAI_TEMPERATURE"],
            "AI_DAILY_REQUEST_LIMIT": tier["daily_limit"],
            "AI_MINUTE_REQUEST_LIMIT": tier["minute_limit"],
        }

        access_code_id = g.user_session.access_code_id
        session_id = g.user_session.id

        def generate():
            full_response = []
            try:
                check_rate_limits(access_code_id, cfg)
                for piece in stream_chat_completion(
                    messages_payload, cfg,
                    access_code_id=access_code_id, session_id=session_id,
                ):
                    full_response.append(piece)
                    yield f"data: {_sse_json({'type': 'chunk', 'content': piece})}\n\n"
            except GrokError as e:
                logger.warning(f"GrokError: {e.error_type} — {e.message}")
                yield f"data: {_sse_json({'type': 'error', 'message': e.message, 'error_type': e.error_type})}\n\n"
                yield f"data: {_sse_json({'type': 'done'})}\n\n"
                return
            except Exception as e:
                logger.exception("Erreur inattendue pendant le streaming")
                yield f"data: {_sse_json({'type': 'error', 'message': 'Erreur interne inattendue.', 'error_type': 'internal'})}\n\n"
                yield f"data: {_sse_json({'type': 'done'})}\n\n"
                return

            final_text = "".join(full_response).strip()
            if final_text:
                with app.app_context():
                    assistant_msg = Message(
                        conversation_id=conv.id, role="assistant", content=final_text,
                    )
                    db.session.add(assistant_msg)
                    conv.title = conv.title or user_message[:60]
                    from datetime import datetime
                    conv.updated_at = datetime.utcnow()
                    db.session.commit()

            yield f"data: {_sse_json({'type': 'done', 'conversation_id': conv.id})}\n\n"

        return Response(generate(), mimetype="text/event-stream", headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        })

    # -------------------------------------------------------------------
    # Erreurs génériques — ne jamais exposer de détails internes
    # -------------------------------------------------------------------
    @app.errorhandler(404)
    def not_found(e):
        return jsonify({"error": "not_found"}), 404

    @app.errorhandler(500)
    def internal_error(e):
        logger.exception("Erreur serveur non gérée")
        return jsonify({"error": "internal_server_error",
                         "message": "Une erreur interne est survenue."}), 500

    return app


def _sse_json(obj):
    import json
    return json.dumps(obj, ensure_ascii=False)


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=(os.environ.get("FLASK_ENV") == "development"))
