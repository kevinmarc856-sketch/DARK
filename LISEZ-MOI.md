# Dark Kevin, version 5

| Fichier | Rôle |
|---|---|
| `server.py` | Le site, les réponses de l'IA, la double recherche, les images, la dictée |
| `robot.py` | Le bot Telegram : menus, clients, demandes |
| `voix.py` | **Nouveau.** La voix humaine de Gemini, facultative |
| `acces.py` | Quotas du jour, heures, demandes et accès achetés |
| `comptes.py` | Comptes, forfaits, versions, prix et limites |
| `prompts.py` | La personnalité de l'IA |
| `requirements.txt` | Les bibliothèques Python |
| `index.html` | La page du site |

## Render

- Build Command : `pip install -r requirements.txt`
- Start Command : `uvicorn server:app --host 0.0.0.0 --port $PORT`

### Variables indispensables

| Nom | Valeur |
|---|---|
| `DATABASE_URL` | L'adresse interne de la base PostgreSQL |
| `ADMIN_CODE` | Le mot de passe administrateur, 12 caractères minimum |
| `TELEGRAM_BOT_TOKEN` | Le token donné par @BotFather |
| `PYTHON_VERSION` | `3.12.8` |
| `GROQ_API_KEY` | Réponses rapides, photos, dictée |
| `OPENROUTER_API_KEY` | Deuxième service d'IA |
| `CLOUDFLARE_ACCOUNT_ID` et `CLOUDFLARE_API_TOKEN` | Création d'images, troisième service d'IA, dictée de secours |

Une des trois IA suffit pour démarrer. Si une clé manque ou tombe en panne, la suivante répond.

### Variables facultatives

| Nom | Effet |
|---|---|
| `GEMINI_API_KEY` | Voix humaine grave, avec respiration. Sans elle, la voix du téléphone est utilisée |
| `SERPER_API_KEY` | Vrais résultats de Google (serper.dev). Sans elle : DuckDuckGo, puis Wikipédia |
| `NOM_IA` | Nom affiché partout, ex. `Dark Kevin` |
| `NOMS_VERSIONS` | Ex. `dark4=dark4.4, dark5=dark5.6, kevin6=Kevin 6.0` |
| `TELEGRAM_CONTACT` | Compte Telegram à contacter, ex. `inocsene` |
| `PRIX_PRO`, `PRIX_PREMIUM`, `PRIX_DICTEE` | Prix de départ en dollars |
| `LIMITE_PRO`, `LIMITE_PREMIUM`, `LIMITE_BASE` | Messages par jour, 0 = sans limite (base : 20) |
| `ESSAIS`, `TAUX`, `PAIEMENT` | Essais gratuits, gourdes pour 1 $, texte de paiement |
| `FUSEAU_QUOTA`, `DECALAGE_QUOTA` | `Europe/Istanbul` et `5` par défaut |

Le nom, les prix, les limites et le contact se changent ensuite depuis le bot, et passent avant ces variables.

## Repères dans la page

- `#bloc-fixe` : message fixé en haut de la discussion (bouton épingle sous chaque message)
- `#modele` : choix de la version, dans la barre d'envoi
- `#onde` : barres du rythme de la voix ; `#direct-audio` : texte entendu
- `#offre` : Facturation et Accès acheté
