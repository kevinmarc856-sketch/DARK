# Dark Kevin, version 6

| Fichier | Rôle |
|---|---|
| `server.py` | Le site, les réponses, les recherches, les images, la dictée, le relais entre les IA |
| `robot.py` | Le bot Telegram : menus, prix, énergie, clients, demandes |
| `comptes.py` | Comptes, forfaits, versions, réglages |
| `acces.py` | Énergie (tokens), recharges, demandes |
| `paiement.py` | Montants, NatCash, QR code, Meru |
| `reponses.py` | Réponses qui continuent sans la page, notifications |
| `plugins.py`, `plugin_github.py`, `plugin_render.py`, `plugin_railway.py` | Plugins des clients payants |
| `fichiers.py` | Création des PDF |
| `application.py` | Installation du site, mode hors ligne, icône |
| `voix.py` | Voix humaine de Gemini, facultative |
| `prompts.py` | La personnalité de l'IA |
| `requirements.txt` | Les bibliothèques Python |
| `webapp/index.html` | La page du site |

## Render

- Build Command : `pip install -r requirements.txt`
- Start Command : `uvicorn server:app --host 0.0.0.0 --port $PORT`

### Variables indispensables

| Nom | Valeur |
|---|---|
| `DATABASE_URL` | L'adresse interne de la base PostgreSQL |
| `ADMIN_CODE` | Le mot de passe administrateur, 12 caractères minimum. Le changer oblige chacun à reconnecter ses plugins |
| `TELEGRAM_BOT_TOKEN` | Le token donné par @BotFather |
| `PYTHON_VERSION` | `3.12.8` |

### Clés des IA gratuites (au moins une, le mieux est de toutes les mettre)

| Nom | Où la créer |
|---|---|
| `GROQ_API_KEY` | https://console.groq.com/keys |
| `OPENROUTER_API_KEY` | https://openrouter.ai/keys |
| `GEMINI_API_KEY` | https://aistudio.google.com/apikey |
| `MISTRAL_API_KEY` | https://console.mistral.ai/api-keys |
| `CEREBRAS_API_KEY` | https://cloud.cerebras.ai |
| `CLOUDFLARE_ACCOUNT_ID` et `CLOUDFLARE_API_TOKEN` | https://dash.cloudflare.com, puis Workers AI, puis « Use REST API ». Crée aussi les images |
| `TAVILY_API_KEY` | https://app.tavily.com (recherche web) |
| `NVIDIA_API_KEY` | https://build.nvidia.com/settings/api-keys (essais : répond seulement à l'administrateur) |

### Clés payantes, facultatives

Elles répondent seulement à l'administrateur, sauf avec `IA_PAYANTES=clients` (Claude, ChatGPT et DeepSeek servent alors aussi les forfaits payants).

| Nom | Où la créer | Modèle, et variable pour en changer |
|---|---|---|
| `ANTHROPIC_API_KEY` | https://platform.claude.com/settings/keys | `claude-haiku-5-5`, `MODEL_CLAUDE` |
| `OPENAI_API_KEY` | https://platform.openai.com/api-keys | `gpt-6-luna`, `MODEL_OPENAI` (ex. `gpt-6.3-astra`, très cher) |
| `DEEPSEEK_API_KEY` | https://platform.deepseek.com | `deepseek-flash`, `MODEL_DEEPSEEK` |
| `MOONSHOT_API_KEY` | https://platform.kimi.ai | `kimi-k3.1-pro`, `MODEL_KIMI` |
| `MODELES_CREDITS` | Modèles payants d'OpenRouter, pour les forfaits payants | Vide = aucune dépense |

Mets toujours un plafond de dépense sur le site du fournisseur. Ne mets jamais une clé dans GitHub ni dans une discussion.

### Autres variables facultatives

| Nom | Effet |
|---|---|
| `SERPER_API_KEY` | Résultats de Google (serper.dev) |
| `NOM_IA`, `NOMS_VERSIONS`, `TELEGRAM_CONTACT` | Noms affichés et contact |
| `FUSEAU_ENERGIE`, `FUSEAU_AFFICHAGE` | `America/Port-au-Prince` et `Europe/Paris` par défaut |

Les prix, le taux, l'énergie, les heures de recharge, NatCash, le QR code et Meru se changent dans le bot Telegram.
Les anciennes variables `LIMITE_...`, `ESSAIS`, `FUSEAU_QUOTA` et `DECALAGE_QUOTA` ne servent plus.
