# Mise en ligne gratuite

Coût : 0 €. Les quatre services ci-dessous s'ouvrent sans carte bancaire pour cet usage. Si l'un vous en demande une, arrêtez-vous : vous avez choisi une offre payante.

| Service | Rôle |
| --- | --- |
| GitHub | Garde le code, surveille le moteur, l'entraîne et le sauvegarde |
| Supabase | Base de données permanente |
| Render | Fait tourner l'application et le moteur |
| Cloudflare | Réveille le moteur toutes les 5 minutes |

## 1. Créer vos secrets

Ouvrez `outils/generer-secrets.html` dans un navigateur. Copiez le résultat dans un gestionnaire de mots de passe et remplacez `VOTRE_ADRESSE` par votre e-mail. Tout est créé sur votre appareil.

Gardez surtout `BACKUP_KEY` : sans elle, aucune sauvegarde ne peut être relue.

## 2. Envoyer le code sur GitHub

1. Créez un compte sur github.com, puis un dépôt `nextrade-ai`.
2. Choisissez **Public**. Le code ne contient aucun secret, et GitHub Actions y est gratuit sans quota de minutes. Sur un dépôt privé d'un compte gratuit, le quota est limité et les tâches planifiées peuvent ne pas se déclencher.
3. Envoyez le **contenu** du dossier (pas le dossier lui-même) avec GitHub Desktop, ou :

```bash
git init -b main && git add . && git commit -m "NEXTRADE AI 2.0"
git remote add origin https://github.com/VOTRE_COMPTE/nextrade-ai.git
git push -u origin main
```

N'utilisez pas le glisser-déposer du site : il oublie le dossier caché `.github`, donc le secours, l'apprentissage et les sauvegardes. Vérifiez qu'il apparaît bien sur la page du dépôt.

## 3. Créer la base Supabase

1. Sur supabase.com, créez un projet. Région : **Frankfurt**. Mot de passe de base : lettres et chiffres uniquement, pour éviter d'avoir à l'encoder.
2. Cliquez sur **Connect**, puis choisissez **Session pooler** (port 5432). N'utilisez pas « Direct connection » : elle passe par IPv6, que Render ne prend pas en charge.
3. Copiez l'adresse et remplacez `[YOUR-PASSWORD]`. C'est votre `DATABASE_URL`.

Vous n'avez aucune table à créer : le premier démarrage s'en charge et les protège.

## 4. Démarrer l'application sur Render

1. Sur render.com, inscrivez-vous avec GitHub.
2. **New > Blueprint**, choisissez votre dépôt. Render lit `render.yaml`.
3. Remplissez les valeurs demandées avec vos secrets et `DATABASE_URL`.
4. Lancez. La première construction prend plusieurs minutes.
5. Notez l'adresse obtenue, par exemple `https://nextrade-ai-xxxx.onrender.com`, et ouvrez-la.
6. Créez votre accès avec `SETUP_TOKEN`. Faites-le tout de suite : ensuite, plus personne ne peut créer de compte.

N'ajoutez pas d'autre service gratuit dans cet espace Render : le quota de 750 heures par mois est partagé, et celui-ci en consomme jusqu'à 744.

## 5. Activer le réveil Cloudflare

Sans lui, Render endort l'application après 15 minutes sans visite.

1. Sur dash.cloudflare.com : **Workers & Pages > Create > Worker**, nommez-le `nextrade-reveil`, puis **Deploy**.
2. **Edit code** : remplacez tout par le contenu de `cloud/cloudflare-worker/worker.js`, puis **Deploy**.
3. **Settings > Variables and Secrets** : ajoutez `APP_URL` (votre adresse Render) et `ENGINE_TOKEN` (type *Secret*).
4. **Settings > Triggers > Cron Triggers** : ajoutez `*/5 * * * *`.

Autre solution, sans code : sur cron-job.org, créez une tâche toutes les 5 minutes vers `https://VOTRE-ADRESSE/api/engine/tick`, méthode **POST**, avec l'en-tête `Authorization: Bearer VOTRE_ENGINE_TOKEN`.

## 6. Activer le secours, l'apprentissage et les sauvegardes

Dans votre dépôt GitHub, **Settings > Secrets and variables > Actions** :

- onglet **Secrets** : `DATABASE_URL`, `SECRET_KEY`, `ENGINE_TOKEN`, `BACKUP_KEY`, `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT`, avec **exactement** les mêmes valeurs que sur Render ;
- onglet **Variables** : `APP_URL`, votre adresse Render.

Puis, dans **Actions**, lancez à la main avec **Run workflow**, dans cet ordre :

1. **Diagnostic** : il teste la base et chaque fournisseur de données. C'est la vérification la plus importante.
2. **Sauvegarde** : un fichier chiffré doit apparaître en bas de la page d'exécution.
3. **Apprentissage** : compte plusieurs minutes. Les stratégies affichent ensuite leurs mesures.

| Tâche | Fréquence |
| --- | --- |
| Moteur de secours | Toutes les 20 minutes |
| Sauvegarde | Chaque nuit, conservée 30 jours |
| Apprentissage | Chaque dimanche |

## 7. Vérifier

Dans l'application, ouvrez **Menu > Statut du serveur** :

- Moteur « En marche », dernier cycle de moins de 10 minutes ;
- Binance et Yahoo « Opérationnel » ;
- base « PostgreSQL » ;
- sauvegarde et apprentissage présents dans les tâches planifiées.

Fermez tout, revenez une heure plus tard : les cycles de la dernière heure doivent figurer dans la liste.

Passez ensuite à [IPHONE.md](IPHONE.md).

## Dépannage

| Symptôme | Cause et solution |
| --- | --- |
| Render : « Secrets absents ou trop courts » | Une valeur manque ou fait moins de 24 caractères |
| Render : connexion à la base impossible | Vous avez l'adresse directe. Prenez **Session pooler** |
| Yahoo « En pause » | Yahoo limite l'adresse partagée de Render. Reprise automatique ; la crypto continue |
| Cloudflare : « réponse 401 » | `ENGINE_TOKEN` diffère de celui de Render |
| « Signature du modèle invalide » | `SECRET_KEY` diffère entre GitHub et Render |
| Application suspendue en fin de mois | Quota Render de 750 heures épuisé ; le secours GitHub continue |
| Projet Supabase en pause | Aucune activité pendant 7 jours. Cliquez sur **Restore** |

## Restaurer une sauvegarde

Téléchargez le fichier depuis **Actions > Sauvegarde**, décompressez-le, puis sur votre ordinateur, avec `DATABASE_URL`, `SECRET_KEY` et `BACKUP_KEY` dans `backend/.env` :

```bash
alembic upgrade head
python -m app.cli restore nextrade-AAAAMMJJ-HHMMSS.bak
```

## Mettre à jour

Envoyez vos changements sur `main` : Render reconstruit l'application et met la base à jour. L'iPhone affiche « Une nouvelle version est prête ».
