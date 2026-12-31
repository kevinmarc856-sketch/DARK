# DARK KEVIN ★ : installation

## 1. GitHub
1. Dans ton dépôt, supprime les anciens fichiers : `modules/`, `web-app/`, `server.py`, `config.py`, `migrations_init.py`, `telegram_runner.py`, `requirements.txt`, `render.yaml`.
2. Ajoute tous les fichiers de ce dossier, à la racine. `index.html` doit rester dans `webapp/`.
   Vérifie que `.python-version` est bien envoyé (les téléphones cachent les fichiers qui commencent par un point). Sinon, ajoute dans Render la variable `PYTHON_VERSION` = `3.12.8`.

## 2. Render > Settings
- Build Command : `pip install -r requirements.txt`
- Start Command : `uvicorn server:app --host 0.0.0.0 --port $PORT`

L'ancienne commande `gunicorn ...` ne marche plus.

## 3. Render > Environment
Obligatoires :

| Nom | Valeur |
|---|---|
| `DATABASE_URL` | l'Internal Database URL (tu l'as déjà mise) |
| `GROQ_API_KEY` | console.groq.com > API Keys (gratuit) |
| `ADMIN_CODE` | un code secret que tu inventes, 12 caractères minimum |
| `WHATSAPP_ADMIN` | ton numéro WhatsApp avec l'indicatif, ex. `509XXXXXXXX` |

Recommandées :

| Nom | À quoi ça sert |
|---|---|
| `OPENROUTER_API_KEY` | prend le relais quand Groq est plein (openrouter.ai > Keys) |
| `CLOUDFLARE_ACCOUNT_ID` et `CLOUDFLARE_API_TOKEN` | créer des images (dash.cloudflare.com > Workers AI > Use REST API) |
| `PRIX_PRO`, `PRIX_PREMIUM` | ex. `2 $` et `5 $` |
| `PAIEMENT` | ex. `NatCash 509XXXXXXXX, nom : ...` |
| `SUPPORT_TELEGRAM` | le nom de ta chaîne, sans le @ |
| `ESSAIS` | messages gratuits par compte, 10 si tu ne mets rien |

Tu peux supprimer : `XAI_*`, `GOOGLE_*`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ADMIN_ID`, `MASTER_ACCESS_CODE`, `SECRET_KEY`, `HISTORY_*`, `AI_*`, `LOGIN_*`, `FLASK_ENV`.

## 4. Devenir administrateur
1. Ouvre le site et crée ton compte (nom, numéro, code à 6 chiffres).
2. Paramètres > À propos > Code administrateur : entre `ADMIN_CODE`.
3. La liste « Clients » apparaît dans Paramètres. Tu peux y changer un forfait, suspendre un compte, écrire au client sur WhatsApp ou lui donner un nouveau code s'il l'a oublié.

## 5. Vérifier
- `https://ton-site.onrender.com/health` affiche `{"status":"ok"}`
- Crée un compte, envoie « salut », envoie une photo, enregistre un audio, demande une image.

## À savoir
- **La base PostgreSQL gratuite de Render expire après 30 jours.** Ensuite, les comptes et les forfaits sont perdus si tu ne passes pas à une base payante ou si tu ne la déplaces pas. Note la date.
- Les IA gratuites ont des limites par jour, partagées entre tous tes clients.
- WhatsApp ne permet pas à un site d'envoyer un message tout seul. Le client touche un bouton et envoie lui-même son nom et son numéro. Tu les vois de toute façon dans la liste « Clients ».
- Pour changer le caractère de Dark Kevin, modifie `prompts.py`.
