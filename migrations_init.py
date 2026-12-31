"""
DARK KEVIN ★ — Initialisation / migration de la base PostgreSQL.

⚠️ Ce script utilise `db.create_all()`, qui est SÛR : il crée uniquement
les tables qui n'existent pas encore, et ne touche JAMAIS aux tables ou
données déjà présentes. Il ne fait JAMAIS de `drop_all()`.

Pour des migrations plus avancées (ajout de colonnes sur une table déjà en
production, par exemple), utilise Alembic (flask-migrate) à la place :

    pip install Flask-Migrate
    flask db init
    flask db migrate -m "description"
    flask db upgrade

Ce script simple suffit pour le premier déploiement et les évolutions qui
n'ajoutent que de nouvelles tables.

Usage : python migrations_init.py
"""

from datetime import datetime, timedelta

from server import create_app
from config import Config
from modules.db import db, AccessCode, hash_code

app = create_app()

with app.app_context():
    db.create_all()
    print("[DARK KEVIN] Tables vérifiées/créées avec succès (aucune donnée existante touchée).")

    # Crée le code d'accès "maître" UNIQUEMENT s'il n'existe aucun code en
    # base — ne touche jamais aux codes déjà créés par l'administrateur.
    if AccessCode.query.count() == 0:
        master_code = Config.MASTER_ACCESS_CODE
        access_code = AccessCode(
            code_hash=hash_code(master_code),
            label="Code maître initial",
            created_at=datetime.utcnow(),
            expires_at=datetime.utcnow() + timedelta(days=365),
            status="active",
            max_sessions=5,
            tier="dark",
        )
        db.session.add(access_code)
        db.session.commit()
        print(f"[DARK KEVIN] Code d'accès maître créé : {master_code} "
              f"(à révoquer depuis Telegram une fois tes propres codes créés).")
    else:
        print("[DARK KEVIN] Des codes existent déjà, aucun code maître créé.")
