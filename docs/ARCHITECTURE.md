# Architecture

```
iPhone (PWA) ──HTTPS/WebSocket──▶ Render : API + moteur + flux Binance ──▶ Supabase (PostgreSQL)
                                       ▲                                        ▲
Cloudflare, toutes les 5 min ──────────┘                                        │
GitHub Actions : secours (20 min), apprentissage (semaine), sauvegarde (nuit) ──┘
```

Le serveur web et GitHub Actions exécutent le même code. Un **bail** en base de données garantit qu'un seul moteur travaille à la fois.

## Dossiers

| Chemin | Contenu |
| --- | --- |
| `backend/app/data` | Fournisseurs, cache, secours, taux de change, découverte des actifs |
| `backend/app/brain` | Indicateurs, stratégies, score, apprentissage, modèles, mémoire |
| `backend/app/trading` | Courtier virtuel, Risk Manager, Auto Trader, valorisation |
| `backend/app/courtier` | Seul accès à un vrai courtier (Trading 212) : envoi, rapprochement, verrous, reprise des décisions de l'IA |
| `backend/app/brain/dialogue.py` | Compréhension des consignes écrites à l'IA |
| `backend/app/backtest` | Simulateur et laboratoire |
| `backend/app/engine` | Cycle, bail, boucle, flux en direct, sauvegardes |
| `backend/app/api` | Routes HTTP |
| `frontend/src` | Application React |

## Un cycle

1. Prendre le bail, signaler les cycles coupés.
2. Découvrir de nouveaux actifs (une fois par heure).
3. Vérifier stops et objectifs depuis le dernier contrôle.
4. Vérifier les prédictions arrivées à échéance.
5. Analyser un lot d'actifs : positions, favoris, puis les moins récemment analysés.
6. Vendre les positions dont le signal a pris fin, puis proposer des achats au Risk Manager.
7. Enregistrer le capital et contrôler le coupe-circuit.

## Score et décision

Un achat automatique exige un signal récent d'une stratégie dont l'historique n'est pas perdant, un score suffisant, un avis non défavorable du modèle s'il en existe un de validé, puis l'accord de **tous** les contrôles du Risk Manager. La taille est calculée pour que la perte au stop reste sous la limite, et réduite de moitié tant que la stratégie a moins de 30 trades mesurés.

## Apprentissage

Stratégies : les réglages sont choisis sur les 70 % les plus anciens de l'historique, puis jugés sur les 30 % récents, avec une zone tampon. Une nouvelle version n'est activée que si elle réunit au moins 30 trades, gagne après frais, bat la version actuelle, ne perd pas beaucoup plus au pire moment, **et** montre un avantage statistique sur la simple détention de l'actif (t ≥ 1,64, calculé par semaine d'entrée). Un candidat refusé n'est pas retesté pendant 45 jours.

Modèle : régression logistique, gradient boosting, forêt aléatoire, et XGBoost si activé. Choix par validation croisée chronologique avec embargo, décision sur les 20 % les plus récents. Il doit battre la moyenne historique de façon démontrable et le modèle en place. **Aucun modèle validé est un résultat normal** : les décisions reposent alors sur les stratégies seules.

Retour en arrière : automatique si la version active perd alors que la précédente aurait fait mieux, ou si les prédictions réelles du modèle deviennent pires que la moyenne historique.

Limite à connaître : répéter la recherche chaque semaine finit par user les données de contrôle. Les seuils réduisent ce risque sans l'annuler. Les prédictions enregistrées en direct, visibles dans NEXTRADE BRAIN, restent la seule preuve vraiment neuve.

## Sécurité

Argon2id pour le mot de passe, sessions aléatoires stockées hachées, cookie `HttpOnly`, `Secure` et `SameSite`, contrôle d'origine contre le CSRF, limite de 6 essais par 15 minutes, politique de contenu stricte, entrées validées, requêtes SQL paramétrées, modèles signés avant chargement, sauvegardes chiffrées, RLS activé sur Supabase, journal des actions.

## Ajouter un fournisseur ou une stratégie

Fournisseur : une classe avec `candles` et `quote` (voir `data/base.py`), à déclarer dans `MarketData`. Stratégie : une fonction et une entrée dans `STRATEGIES` ; les tests vérifient d'eux-mêmes qu'elle ne regarde pas le futur.
