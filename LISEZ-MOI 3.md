# Dark Kevin, version 4

| Fichier | Rôle |
|---|---|
| `server.py` | Le site, les réponses de l'IA, les images, la dictée |
| `robot.py` | Le bot Telegram : menus, administration, demandes |
| `acces.py` | **Nouveau.** Quotas du jour, heures, demandes et accès achetés |
| `comptes.py` | Comptes, forfaits, prix et limites, base de données |
| `prompts.py` | Le ton et les consignes de l'IA |
| `requirements.txt` | Les bibliothèques Python |
| `index.html` | La page du site (à la racine ou dans `webapp`) |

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

| Nom | Exemple | Effet |
|---|---|---|
| `NOM_IA` | `Da Vinci` | Nom affiché partout |
| `NOMS_VERSIONS` | `dark4=dark4.4, dark5=dark5.6, beau=dark beau` | Noms dans l'onglet ovale |
| `TELEGRAM_CONTACT` | `inocsene` | Compte Telegram à contacter |
| `PRIX_PRO`, `PRIX_PREMIUM`, `PRIX_DICTEE` | `5` | Prix de départ en dollars |
| `LIMITE_PRO`, `LIMITE_PREMIUM` | `100` | Messages par jour, 0 = sans limite |
| `ESSAIS`, `TAUX`, `PAIEMENT` | `10` | Essais gratuits, gourdes pour 1 $, texte de paiement |
| `FUSEAU_QUOTA`, `DECALAGE_QUOTA` | `Europe/Istanbul`, `5` | Heure de remise à zéro du compteur |
| `MODEL_CLOUDFLARE` | `@cf/zai-org/glm-4.7-flash` | Modèle de secours |

Le nom, les prix, les limites et le contact se changent ensuite depuis le bot. Ce choix est gardé dans la base et passe avant les variables.

## Ce qui n'est pas possible

- La dictée n'est pas mot à mot : le texte provisoire est mis à jour toutes les 5 secondes environ.
- Les voix françaises viennent du téléphone. Certaines versions de Telegram n'ont aucune voix : ouvrir le site dans Safari ou Chrome.
- La page elle-même reste en français. Les réponses et la dictée existent en 15 langues.
- Telegram interdit à un bot d'effacer un message de plus de 48 heures.
- Une base PostgreSQL gratuite de Render expire 30 jours après sa création.
