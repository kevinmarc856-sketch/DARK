# DARK KEVIN ★ — THINK DIFFERENT. ANSWER WITH AUTHORITY.

Plateforme conversationnelle privée, propulsée par Grok (xAI), accessible
par code d'accès + connexion Google + approbation administrateur,
administrable depuis Telegram, hébergée sur Render avec PostgreSQL.

---

## 1. Architecture du projet

```
darkkevin/
├── server.py                 # App Flask principale (routes web + API)
├── config.py                 # Configuration centrale + prompt système + paliers
├── migrations_init.py        # Création des tables + code maître (sûr, non destructif)
├── telegram_runner.py        # Lance le bot Telegram (process séparé)
├── requirements.txt
├── render.yaml                # Déploiement Render (web + worker + Postgres)
├── .env.example
├── modules/
│   ├── db.py                  # Modèles PostgreSQL (SQLAlchemy)
│   ├── auth.py                # Vérification du code, sessions, verrouillage
│   ├── ai_grok.py              # Client xAI/Grok (streaming, erreurs, quotas, compression)
│   ├── google_oauth.py        # Connexion Google (OAuth2 manuel)
│   ├── telegram_bot.py         # Bot Telegram (menus, approbation, suspension...)
│   └── telegram_notify.py      # Envoi de notifications Telegram depuis le serveur web
└── web-app/
    ├── index.html              # Page de connexion par code
    ├── waiting.html             # Connexion Google / attente d'approbation / suspension
    ├── chat.html                 # Interface de conversation
    └── static/
        ├── css/style.css
        └── js/app.js
```

## 2. Flux d'accès complet

1. L'utilisateur arrive sur `/`, saisit son **code d'accès**.
2. Code valide → redirigé vers l'écran "Connexion Google".
3. Il clique sur **Se connecter avec Google** → OAuth2 Google → retour sur le site.
4. Son email Google est enregistré, et **toi** (admin) reçois une notification
   Telegram : *"Nouvelle demande d'accès — email, palier, Approuver/Refuser"*.
5. Tu cliques **Approuver** → l'utilisateur peut discuter avec DARK KEVIN.
   Tu cliques **Refuser** → il voit un message de refus.
6. À tout moment, tu peux le **suspendre** (1/3/7/30 jours) ou **déconnecter**
   sa session depuis Telegram.

## 3. Paliers (Dark 5.6 / Dark Pro / Dark Pro Max)

Même modèle Grok pour les trois, mais limites différentes (voir `config.py`
→ `TIERS`). Un code d'accès a un palier fixé à la création (menu Telegram
🔑 Créer un code). Si un utilisateur clique sur **"Passer à Dark Pro / Pro
Max"** dans l'interface, **aucun paiement n'est traité automatiquement** :
cela t'envoie juste une notification Telegram pour que tu le contactes et
lui crées ensuite un nouveau code du bon palier une fois payé.

## 4. Variables d'environnement à configurer sur Render

| Variable | Description |
|---|---|
| `SECRET_KEY` | Génère une valeur aléatoire longue (Render peut la générer automatiquement) |
| `DATABASE_URL` | Fournie automatiquement par la base Postgres Render |
| `XAI_API_KEY` | Ta clé API xAI (jamais dans le code) |
| `XAI_MODEL` | ex: `grok-4-latest` — vérifie le nom exact sur https://docs.x.ai |
| `TELEGRAM_BOT_TOKEN` | Token de ton bot (@BotFather) |
| `TELEGRAM_ADMIN_ID` | Ton ID Telegram numérique (via @userinfobot) |
| `GOOGLE_CLIENT_ID` | Depuis Google Cloud Console |
| `GOOGLE_CLIENT_SECRET` | Depuis Google Cloud Console |
| `GOOGLE_REDIRECT_URI` | `https://TON-APP.onrender.com/auth/google/callback` |
| `MASTER_ACCESS_CODE` | Code créé automatiquement au 1er démarrage (défaut `DARK_VIP`) |

Variables déjà pré-réglées avec des valeurs raisonnables dans `render.yaml`
(limites, modèle par défaut...).

### Créer les identifiants Google OAuth
1. https://console.cloud.google.com → nouveau projet (ou existant).
2. "APIs & Services" → "Identifiants" → "Créer des identifiants" →
   "ID client OAuth" → type **Application Web**.
3. URI de redirection autorisée : `https://TON-APP.onrender.com/auth/google/callback`
4. Copie le Client ID et le Client Secret dans les variables Render.

### Créer le bot Telegram
1. Parle à **@BotFather** sur Telegram → `/newbot` → récupère le token.
2. Parle à **@userinfobot** pour obtenir ton ID numérique → `TELEGRAM_ADMIN_ID`.
3. Mets ces deux valeurs dans les variables d'environnement Render
   (jamais dans le code, jamais dans un message).

## 5. Déploiement sur Render

1. Pousse ce projet sur un dépôt GitHub (privé de préférence).
2. Sur Render : **New** → **Blueprint** → connecte le dépôt → Render lit
   `render.yaml` et crée automatiquement : la base Postgres, le service web,
   et le worker Telegram.
3. Renseigne les variables marquées `sync: false` (clé xAI, token Telegram,
   identifiants Google) dans le tableau de bord Render.
4. Render exécute `pip install -r requirements.txt && python migrations_init.py`
   puis démarre `gunicorn server:app`.
5. Le worker Telegram démarre séparément avec `python telegram_runner.py`.

### Commande de démarrage (si tu ne passes pas par le Blueprint)
- Web : `gunicorn server:app --bind 0.0.0.0:$PORT --workers 2 --timeout 120`
- Worker Telegram : `python telegram_runner.py`
- Build : `pip install -r requirements.txt && python migrations_init.py`

## 6. Mode démonstration (sans clé xAI)

Si `XAI_API_KEY` est absente, l'interface reste utilisable (connexion,
historique, navigation) mais toute tentative de chat renvoie clairement :
*"Le moteur IA n'est pas configuré..."* — jamais de fausse réponse simulée.

## 7. Checklist de tests à faire toi-même après déploiement

Je n'ai pas pu exécuter ces tests moi-même (pas d'accès réseau dans mon
environnement de développement). Voici la liste à vérifier dans l'ordre :

- [ ] Connexion avec le code maître `DARK_VIP`
- [ ] Code invalide → message d'erreur clair
- [ ] Code expiré (crée-en un avec 0 jour pour tester) → refusé
- [ ] Code révoqué depuis Telegram → refusé immédiatement
- [ ] Connexion Google → notification Telegram reçue
- [ ] Clique "Approuver" → accès au chat débloqué
- [ ] Clique "Refuser" → message de refus affiché
- [ ] Création de code depuis Telegram (durée + sessions + palier)
- [ ] Déconnexion réelle d'une session depuis Telegram → la session cesse de fonctionner
- [ ] Suspension d'un utilisateur → accès bloqué pendant la durée choisie
- [ ] Réponse réelle de Grok (avec ta clé XAI_API_KEY configurée)
- [ ] Personnalité DARK KEVIN cohérente sur plusieurs échanges
- [ ] Historique : anciennes conversations accessibles, suppression fonctionnelle
- [ ] Compression : une conversation de 40+ messages continue de répondre avec cohérence
- [ ] Isolation : deux sessions différentes ne voient pas les conversations l'une de l'autre
- [ ] Limitation de requêtes (dépasser la limite/minute → message clair)
- [ ] Redémarrage du service Render → les données (codes, historique) sont toujours là
- [ ] Interface sur Android et iPhone (responsive)

**Ne déclare jamais une fonctionnalité "opérationnelle" avant de l'avoir
testée toi-même** — ce README donne la checklist, pas le résultat des tests.

## 8. Sécurité — rappels

- Aucune clé API n'est jamais exposée au navigateur.
- Les codes d'accès sont stockés sous forme d'empreinte SHA-256, jamais en clair.
- `migrations_init.py` ne supprime jamais de données existantes (`create_all`
  uniquement, jamais `drop_all`).
- Le token Telegram et les secrets Google ne doivent **jamais** être collés
  dans un chat (y compris avec moi) : uniquement dans les variables
  d'environnement Render.
