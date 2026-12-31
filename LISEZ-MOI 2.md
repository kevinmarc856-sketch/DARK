# DARK KEVIN 3.0

Site, bot Telegram et mini-app dans un seul service Render.

## Fichiers à mettre sur GitHub

```
server.py   robot.py   comptes.py   prompts.py
requirements.txt   .python-version   LISEZ-MOI.md
webapp/index.html
```

Supprime l'ancien dossier `application webapp` : le bon nom est `webapp`.

## Render

- Build : `pip install -r requirements.txt`
- Start : `uvicorn server:app --host 0.0.0.0 --port $PORT`

### Variables obligatoires

| Nom | Valeur |
|---|---|
| `DATABASE_URL` | « Internal Database URL » de ta base Render |
| `BOT_TOKEN` | le token donné par @BotFather |
| `ADMIN_CODE` | ton mot de passe admin, **12 caractères minimum** |
| `GROQ_API_KEY` | clé gratuite de console.groq.com |

### Variables conseillées

| Nom | À quoi ça sert |
|---|---|
| `OPENROUTER_API_KEY` | IA de secours, plus les photos nombreuses |
| `CLOUDFLARE_ACCOUNT_ID` et `CLOUDFLARE_API_TOKEN` | création d'images |

### Valeurs de départ (facultatif)

`PRIX_PRO`, `PRIX_PREMIUM`, `TAUX`, `ESSAIS`, `PAIEMENT`, `TELEGRAM_CONTACT`.
Elles se changent ensuite depuis Telegram ou la mini-app, et la valeur changée là-bas passe avant celle de Render.

`GARDER_EVEILLE` = `0` laisse le service s'endormir (par défaut il reste réveillé).

### À supprimer

`PYTON_VERSION`, `WATTSAPP_ADMIN`, `TELEGRAM_ADMIN_ID`, `GROQ_ID_KEY` (remplacée par `GROQ_API_KEY`).

## Le bot

1. `/start` : il demande le mot de passe. Un client touche « Continuer comme client ».
2. Bon mot de passe : espace admin (prix, taux du dollar, essais, paiement, contact, clients).
3. « 🤖 Dark Kevin IA » : il répond comme l'IA. « ⬅️ Quitter l'IA » : il s'arrête.
4. « 📱 Mini App » : le site s'ouvre dans Telegram, sans créer de compte.

Le menu et le bouton Mini App sont installés tout seuls au démarrage.
En cas de souci, ouvre `/telegram/set_webhook` sur ton site : il dit ce qui ne va pas.

## À savoir

- La base gratuite de Render expire après 30 jours. Comptes, forfaits et prix sont dedans.
- Ne mets jamais une clé ou un mot de passe sur GitHub ni dans une discussion.
