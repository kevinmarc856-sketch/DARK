"""
DARK KEVIN ★ — Bot Telegram administrateur.

Utilise python-telegram-bot (v20+, API asynchrone).
Seul TELEGRAM_ADMIN_ID peut utiliser les commandes : toute autre personne
est ignorée silencieusement (avec journalisation de la tentative).

Ce fichier est lancé comme un PROCESSUS SÉPARÉ (voir telegram_runner.py),
indépendant du serveur web Flask, mais partage la même base PostgreSQL.
"""

from datetime import datetime, timedelta

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    ContextTypes, ConversationHandler, MessageHandler, filters,
)

from modules.db import (
    db, AccessCode, UserSession, Conversation, Message,
    LoginEvent, AdminAction, UsageEvent,
    generate_raw_code, hash_code,
)
from config import TIERS, tier_settings

# États de la conversation pour la création de code
ASK_DURATION, ASK_CUSTOM_DAYS, ASK_SESSIONS, ASK_LABEL = range(4)
# États pour la déconnexion
CHOOSE_SESSION_TO_REVOKE = range(1)


def admin_only(func):
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        admin_id = context.application.bot_data.get("admin_id")
        sender_id = str(update.effective_user.id) if update.effective_user else None
        if sender_id != str(admin_id):
            # Ignoré silencieusement vis-à-vis de l'utilisateur, mais journalisé
            print(f"[DARK KEVIN][Telegram] Tentative non autorisée: {sender_id}")
            return
        return await func(update, context)
    return wrapper


def _log_admin_action(admin_id, action, target=None, details=None):
    db.session.add(AdminAction(
        admin_id=str(admin_id), action=action, target=target, details=details,
    ))
    db.session.commit()


def main_menu_keyboard():
    buttons = [
        [InlineKeyboardButton("📊 Statistiques", callback_data="menu_stats")],
        [InlineKeyboardButton("🔑 Créer un code", callback_data="menu_create_code")],
        [InlineKeyboardButton("📋 Liste des codes", callback_data="menu_list_codes")],
        [InlineKeyboardButton("🚫 Révoquer un code", callback_data="menu_revoke_code")],
        [InlineKeyboardButton("🔌 Déconnecter un utilisateur", callback_data="menu_disconnect")],
        [InlineKeyboardButton("👥 Utilisateurs connectés", callback_data="menu_connected")],
        [InlineKeyboardButton("📈 Utilisation clients", callback_data="menu_usage")],
        [InlineKeyboardButton("⛔ Suspendre un utilisateur", callback_data="menu_suspend")],
        [InlineKeyboardButton("📜 Historique", callback_data="menu_history")],
        [InlineKeyboardButton("⚙️ Paramètres", callback_data="menu_settings")],
        [InlineKeyboardButton("🔄 Actualiser", callback_data="menu_refresh")],
    ]
    return InlineKeyboardMarkup(buttons)


@admin_only
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "DARK KEVIN ★ — Panneau d'administration\n"
        "Choisis une action :",
        reply_markup=main_menu_keyboard(),
    )


@admin_only
async def on_menu_click(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    with context.application.bot_data["flask_app"].app_context():
        if data == "menu_stats":
            await show_stats(query)
        elif data == "menu_list_codes":
            await show_codes_list(query)
        elif data == "menu_connected":
            await show_connected_users(query)
        elif data == "menu_history":
            await show_history(query)
        elif data == "menu_settings":
            await show_settings(query, context)
        elif data == "menu_refresh":
            await query.edit_message_text(
                "DARK KEVIN ★ — Panneau d'administration\nChoisis une action :",
                reply_markup=main_menu_keyboard(),
            )
        elif data == "menu_create_code":
            await ask_duration(query)
        elif data.startswith("duration_"):
            await handle_duration_choice(query, context, data)
        elif data.startswith("sessions_"):
            await handle_sessions_choice(query, context, data)
        elif data == "menu_revoke_code":
            await show_revocable_codes(query)
        elif data.startswith("revoke_code_"):
            await handle_revoke_code(query, context, data)
        elif data == "menu_disconnect":
            await show_active_sessions_for_disconnect(query)
        elif data.startswith("disconnect_session_"):
            await ask_disconnect_confirmation(query, data)
        elif data.startswith("confirm_disconnect_"):
            await handle_disconnect(query, context, data)
        elif data.startswith("revoke_all_"):
            await handle_revoke_all_sessions(query, context, data)
        elif data.startswith("approve_login_"):
            await handle_login_decision(query, context, data, approve=True)
        elif data.startswith("reject_login_"):
            await handle_login_decision(query, context, data, approve=False)
        elif data == "menu_usage":
            await show_usage_stats(query)
        elif data == "menu_suspend":
            await show_sessions_for_suspend(query)
        elif data.startswith("suspend_pick_"):
            await ask_suspend_duration(query, data)
        elif data.startswith("suspend_days_"):
            await handle_suspend(query, context, data)
        elif data.startswith("tier_"):
            await handle_tier_choice(query, context, data)


async def show_stats(query):
    total_codes = AccessCode.query.count()
    active_codes = sum(1 for c in AccessCode.query.all() if c.effective_status() == "active")
    expired_codes = sum(1 for c in AccessCode.query.all() if c.effective_status() == "expired")
    revoked_codes = sum(1 for c in AccessCode.query.all() if c.effective_status() == "revoked")
    active_sessions = sum(1 for s in UserSession.query.all() if s.is_valid())
    total_conversations = Conversation.query.filter_by(deleted_at=None).count()
    total_requests = UsageEvent.query.filter_by(status="success").count()
    total_errors = UsageEvent.query.filter(UsageEvent.status == "error").count()

    text = (
        "📊 *Statistiques DARK KEVIN ★*\n\n"
        f"Codes créés : {total_codes}\n"
        f"Codes actifs : {active_codes}\n"
        f"Codes expirés : {expired_codes}\n"
        f"Codes révoqués : {revoked_codes}\n"
        f"Sessions actives : {active_sessions}\n"
        f"Conversations : {total_conversations}\n"
        f"Requêtes Grok réussies : {total_requests}\n"
        f"Erreurs API : {total_errors}\n"
    )
    await query.edit_message_text(text, parse_mode="Markdown",
                                   reply_markup=back_keyboard())


def back_keyboard():
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Retour", callback_data="menu_refresh")]])


async def show_codes_list(query):
    codes = AccessCode.query.order_by(AccessCode.created_at.desc()).limit(15).all()
    if not codes:
        await query.edit_message_text("Aucun code créé pour l'instant.",
                                        reply_markup=back_keyboard())
        return
    lines = ["📋 *Codes récents (15 max)*\n"]
    for c in codes:
        lines.append(
            f"• `{c.id[:8]}` — {c.effective_status()} — "
            f"expire {c.expires_at.strftime('%Y-%m-%d')} — "
            f"sessions {c.active_session_count()}/{c.max_sessions}"
        )
    await query.edit_message_text("\n".join(lines), parse_mode="Markdown",
                                   reply_markup=back_keyboard())


async def show_connected_users(query):
    sessions = [s for s in UserSession.query.all() if s.is_valid()]
    if not sessions:
        await query.edit_message_text("Aucun utilisateur connecté actuellement.",
                                        reply_markup=back_keyboard())
        return
    lines = ["👥 *Sessions actives*\n"]
    for s in sessions:
        lines.append(
            f"• `{s.id[:8]}` — code `{s.access_code_id[:8]}` — "
            f"vu {s.last_seen_at.strftime('%Y-%m-%d %H:%M')} UTC"
        )
    await query.edit_message_text("\n".join(lines), parse_mode="Markdown",
                                   reply_markup=back_keyboard())


async def show_history(query):
    events = AdminAction.query.order_by(AdminAction.created_at.desc()).limit(10).all()
    if not events:
        await query.edit_message_text("Aucune action administrateur enregistrée.",
                                        reply_markup=back_keyboard())
        return
    lines = ["📜 *Historique des actions admin (10 dernières)*\n"]
    for e in events:
        lines.append(f"• {e.created_at.strftime('%Y-%m-%d %H:%M')} — {e.action} — {e.target or ''}")
    await query.edit_message_text("\n".join(lines), parse_mode="Markdown",
                                   reply_markup=back_keyboard())


async def show_settings(query, context):
    cfg = context.application.bot_data["flask_config"]
    configured = "✅ configurée" if cfg.get("XAI_API_KEY") else "❌ absente"
    text = (
        "⚙️ *Paramètres actuels*\n\n"
        f"Modèle Grok : `{cfg.get('XAI_MODEL')}`\n"
        f"Clé xAI : {configured}\n"
        f"Limite IA/jour par code : {cfg.get('AI_DAILY_REQUEST_LIMIT')}\n"
        f"Limite IA/minute par code : {cfg.get('AI_MINUTE_REQUEST_LIMIT')}\n"
    )
    await query.edit_message_text(text, parse_mode="Markdown", reply_markup=back_keyboard())


# --- Création de code -------------------------------------------------------

def duration_keyboard():
    buttons = [
        [InlineKeyboardButton("30 jours", callback_data="duration_30")],
        [InlineKeyboardButton("90 jours", callback_data="duration_90")],
        [InlineKeyboardButton("180 jours", callback_data="duration_180")],
        [InlineKeyboardButton("Personnalisé (répondre en jours)", callback_data="duration_custom")],
        [InlineKeyboardButton("⬅️ Annuler", callback_data="menu_refresh")],
    ]
    return InlineKeyboardMarkup(buttons)


async def ask_duration(query):
    await query.edit_message_text(
        "🔑 *Création d'un code d'accès*\n\nChoisis la durée de validité :",
        parse_mode="Markdown", reply_markup=duration_keyboard(),
    )


async def handle_duration_choice(query, context, data):
    if data == "duration_custom":
        context.user_data["awaiting_custom_days"] = True
        await query.edit_message_text(
            "Réponds directement dans le chat avec le nombre de jours souhaité "
            "(ex: 45)."
        )
        return
    days = int(data.split("_")[1])
    context.user_data["new_code_days"] = days
    await query.edit_message_text(
        "Combien de sessions simultanées ce code autorise-t-il ?",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("1", callback_data="sessions_1")],
            [InlineKeyboardButton("3", callback_data="sessions_3")],
            [InlineKeyboardButton("5", callback_data="sessions_5")],
            [InlineKeyboardButton("10", callback_data="sessions_10")],
        ]),
    )


async def on_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Capture la réponse texte pour une durée personnalisée (jours)."""
    admin_id = context.application.bot_data.get("admin_id")
    if str(update.effective_user.id) != str(admin_id):
        return
    if context.user_data.get("awaiting_custom_days"):
        text = update.message.text.strip()
        if not text.isdigit() or int(text) <= 0:
            await update.message.reply_text("Merci d'indiquer un nombre de jours valide (ex: 45).")
            return
        context.user_data["new_code_days"] = int(text)
        context.user_data["awaiting_custom_days"] = False
        await update.message.reply_text(
            "Combien de sessions simultanées ce code autorise-t-il ?",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("1", callback_data="sessions_1")],
                [InlineKeyboardButton("3", callback_data="sessions_3")],
                [InlineKeyboardButton("5", callback_data="sessions_5")],
                [InlineKeyboardButton("10", callback_data="sessions_10")],
            ]),
        )


async def handle_sessions_choice(query, context, data):
    sessions_limit = int(data.split("_")[1])
    context.user_data["new_code_sessions"] = sessions_limit

    buttons = [[InlineKeyboardButton(info["label"], callback_data=f"tier_{key}")]
               for key, info in TIERS.items()]
    await query.edit_message_text(
        "Quel palier pour ce code ?",
        reply_markup=InlineKeyboardMarkup(buttons),
    )


async def handle_tier_choice(query, context, data):
    tier_key = data[len("tier_"):]
    if tier_key not in TIERS:
        tier_key = "dark"

    days = context.user_data.get("new_code_days", 30)
    sessions_limit = context.user_data.get("new_code_sessions", 1)

    raw_code = generate_raw_code()
    access_code = AccessCode(
        code_hash=hash_code(raw_code),
        created_at=datetime.utcnow(),
        expires_at=datetime.utcnow() + timedelta(days=days),
        status="active",
        max_sessions=sessions_limit,
        tier=tier_key,
        created_by_admin_id=str(query.from_user.id),
    )
    db.session.add(access_code)
    db.session.commit()

    _log_admin_action(query.from_user.id, "create_code", target=access_code.id,
                       details=f"days={days}, sessions={sessions_limit}, tier={tier_key}")

    await query.edit_message_text(
        "✅ *Code créé avec succès.*\n\n"
        f"Code (à transmettre, non récupérable ensuite) :\n`{raw_code}`\n\n"
        f"Valide {days} jours, {sessions_limit} session(s) max, "
        f"palier *{TIERS[tier_key]['label']}*.\n\n"
        "⚠️ Ce code ne sera plus jamais affiché : note-le maintenant.\n"
        "Rappel : l'utilisateur devra ensuite se connecter avec Google, et "
        "tu devras approuver sa demande ici même.",
        parse_mode="Markdown", reply_markup=back_keyboard(),
    )


# --- Révocation de code -------------------------------------------------------

async def show_revocable_codes(query):
    codes = [c for c in AccessCode.query.all() if c.effective_status() == "active"]
    if not codes:
        await query.edit_message_text("Aucun code actif à révoquer.", reply_markup=back_keyboard())
        return
    buttons = [[InlineKeyboardButton(f"{c.id[:8]} (exp. {c.expires_at.strftime('%Y-%m-%d')})",
                                      callback_data=f"revoke_code_{c.id}")] for c in codes[:20]]
    buttons.append([InlineKeyboardButton("⬅️ Annuler", callback_data="menu_refresh")])
    await query.edit_message_text("🚫 Sélectionne le code à révoquer :",
                                   reply_markup=InlineKeyboardMarkup(buttons))


async def handle_revoke_code(query, context, data):
    code_id = data[len("revoke_code_"):]
    access_code = AccessCode.query.get(code_id)
    if not access_code:
        await query.edit_message_text("Code introuvable.", reply_markup=back_keyboard())
        return
    access_code.status = "revoked"
    for s in access_code.sessions:
        if s.revoked_at is None:
            s.revoked_at = datetime.utcnow()
            s.revoked_reason = "code_revoked_by_admin"
    db.session.commit()
    _log_admin_action(query.from_user.id, "revoke_code", target=code_id)
    await query.edit_message_text(
        f"✅ Code `{code_id[:8]}` révoqué. Toutes ses sessions sont désormais invalides.",
        parse_mode="Markdown", reply_markup=back_keyboard(),
    )


# --- Déconnexion réelle d'une session -----------------------------------------

async def show_active_sessions_for_disconnect(query):
    sessions = [s for s in UserSession.query.all() if s.is_valid()]
    if not sessions:
        await query.edit_message_text("Aucune session active à déconnecter.",
                                        reply_markup=back_keyboard())
        return
    buttons = [[InlineKeyboardButton(
        f"{s.id[:8]} — code {s.access_code_id[:8]}",
        callback_data=f"disconnect_session_{s.id}")] for s in sessions[:20]]
    buttons.append([InlineKeyboardButton(
        "🚫 Révoquer TOUTES les sessions d'un code", callback_data="menu_revoke_all_prompt")])
    buttons.append([InlineKeyboardButton("⬅️ Annuler", callback_data="menu_refresh")])
    await query.edit_message_text("🔌 Sélectionne la session à déconnecter :",
                                   reply_markup=InlineKeyboardMarkup(buttons))


async def ask_disconnect_confirmation(query, data):
    session_id = data[len("disconnect_session_"):]
    await query.edit_message_text(
        f"⚠️ Confirmer la déconnexion de la session `{session_id[:8]}` ?\n"
        "Cette action est immédiate et irréversible.",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ Confirmer", callback_data=f"confirm_disconnect_{session_id}")],
            [InlineKeyboardButton("❌ Annuler", callback_data="menu_disconnect")],
        ]),
    )


async def handle_disconnect(query, context, data):
    session_id = data[len("confirm_disconnect_"):]
    user_session = UserSession.query.get(session_id)
    if not user_session:
        await query.edit_message_text("Session introuvable (peut-être déjà expirée).",
                                        reply_markup=back_keyboard())
        return
    user_session.revoked_at = datetime.utcnow()
    user_session.revoked_reason = "admin_disconnect"
    db.session.commit()
    _log_admin_action(query.from_user.id, "disconnect_session", target=session_id)
    await query.edit_message_text(
        f"✅ Session `{session_id[:8]}` déconnectée. Les prochaines requêtes de "
        "cet utilisateur seront refusées.",
        parse_mode="Markdown", reply_markup=back_keyboard(),
    )


async def handle_revoke_all_sessions(query, context, data):
    code_id = data[len("revoke_all_"):]
    access_code = AccessCode.query.get(code_id)
    if not access_code:
        await query.edit_message_text("Code introuvable.", reply_markup=back_keyboard())
        return
    count = 0
    for s in access_code.sessions:
        if s.revoked_at is None:
            s.revoked_at = datetime.utcnow()
            s.revoked_reason = "admin_revoke_all"
            count += 1
    db.session.commit()
    _log_admin_action(query.from_user.id, "revoke_all_sessions", target=code_id,
                       details=f"count={count}")
    await query.edit_message_text(
        f"✅ {count} session(s) révoquée(s) pour le code `{code_id[:8]}`.",
        parse_mode="Markdown", reply_markup=back_keyboard(),
    )


# --- Approbation / refus d'une connexion Google ------------------------------

async def handle_login_decision(query, context, data, approve: bool):
    prefix_len = len("approve_login_") if approve else len("reject_login_")
    session_id = data[prefix_len:]
    user_session = UserSession.query.get(session_id)
    if not user_session:
        await query.edit_message_text("Session introuvable (peut-être expirée).")
        return

    if approve:
        user_session.approval_status = "approved"
        _log_admin_action(query.from_user.id, "approve_login", target=session_id)
        await query.edit_message_text(
            f"✅ Connexion approuvée pour `{user_session.google_email}`. "
            "Il peut maintenant discuter avec DARK KEVIN.",
            parse_mode="Markdown",
        )
    else:
        user_session.approval_status = "rejected"
        _log_admin_action(query.from_user.id, "reject_login", target=session_id)
        await query.edit_message_text(
            f"❌ Connexion refusée pour `{user_session.google_email}`.",
            parse_mode="Markdown",
        )
    db.session.commit()


# --- Statistiques d'utilisation par client ------------------------------------

async def show_usage_stats(query):
    sessions = [s for s in UserSession.query.all()
                if s.approval_status == "approved" and s.revoked_at is None]
    if not sessions:
        await query.edit_message_text("Aucun utilisateur approuvé pour l'instant.",
                                        reply_markup=back_keyboard())
        return

    lines = ["📈 *Utilisation par client*\n"]
    for s in sessions[:20]:
        tier = s.access_code.tier if s.access_code else "dark"
        limit = tier_settings(tier)["daily_limit"]
        since = datetime.utcnow() - timedelta(days=1)
        used = UsageEvent.query.filter(
            UsageEvent.session_id == s.id,
            UsageEvent.created_at >= since,
            UsageEvent.status == "success",
        ).count()
        total_messages = Message.query.join(Conversation).filter(
            Conversation.session_id == s.id, Message.role == "user",
        ).count()
        pct = min(100, round((used / limit) * 100)) if limit else 0
        label = s.google_email or f"session {s.id[:8]}"
        lines.append(
            f"• {label} — {used}/{limit} req. (24h, {pct}%) — "
            f"{total_messages} messages au total — palier {tier_settings(tier)['label']}"
        )
    await query.edit_message_text("\n".join(lines), parse_mode="Markdown",
                                   reply_markup=back_keyboard())


# --- Suspension temporaire -----------------------------------------------------

def suspend_duration_keyboard(session_id):
    options = [1, 3, 7, 30]
    buttons = [[InlineKeyboardButton(f"{d} jour(s)", callback_data=f"suspend_days_{d}_{session_id}")]
               for d in options]
    buttons.append([InlineKeyboardButton("⬅️ Annuler", callback_data="menu_refresh")])
    return InlineKeyboardMarkup(buttons)


async def show_sessions_for_suspend(query):
    sessions = [s for s in UserSession.query.all()
                if s.approval_status == "approved" and s.revoked_at is None]
    if not sessions:
        await query.edit_message_text("Aucun utilisateur à suspendre.",
                                        reply_markup=back_keyboard())
        return
    buttons = [[InlineKeyboardButton(
        s.google_email or s.id[:8], callback_data=f"suspend_pick_{s.id}")] for s in sessions[:20]]
    buttons.append([InlineKeyboardButton("⬅️ Annuler", callback_data="menu_refresh")])
    await query.edit_message_text(
        "⛔ Sélectionne l'utilisateur à suspendre (ex : contenu non autorisé demandé) :",
        reply_markup=InlineKeyboardMarkup(buttons),
    )


async def ask_suspend_duration(query, data):
    session_id = data[len("suspend_pick_"):]
    await query.edit_message_text(
        "Pour combien de temps suspendre cet utilisateur ?",
        reply_markup=suspend_duration_keyboard(session_id),
    )


async def handle_suspend(query, context, data):
    # format: suspend_days_<d>_<session_id>
    rest = data[len("suspend_days_"):]
    days_str, session_id = rest.split("_", 1)
    days = int(days_str)

    user_session = UserSession.query.get(session_id)
    if not user_session:
        await query.edit_message_text("Session introuvable.", reply_markup=back_keyboard())
        return

    user_session.suspended_until = datetime.utcnow() + timedelta(days=days)
    user_session.suspension_reason = "Suspendu par l'administrateur (contenu non autorisé ou abus)."
    db.session.commit()

    _log_admin_action(query.from_user.id, "suspend_session", target=session_id,
                       details=f"days={days}")

    await query.edit_message_text(
        f"⛔ Utilisateur `{user_session.google_email or session_id[:8]}` suspendu "
        f"pour {days} jour(s).",
        parse_mode="Markdown", reply_markup=back_keyboard(),
    )


def build_telegram_application(bot_token, admin_id, flask_app, flask_config):
    application = Application.builder().token(bot_token).build()
    application.bot_data["admin_id"] = admin_id
    application.bot_data["flask_app"] = flask_app
    application.bot_data["flask_config"] = flask_config

    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("menu", cmd_start))
    application.add_handler(CallbackQueryHandler(on_menu_click))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text_message))

    return application
