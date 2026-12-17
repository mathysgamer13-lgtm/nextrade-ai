# NEXTRADE AI 2.0

Laboratoire de trading algorithmique avec portefeuille **virtuel** : un moteur cloud analyse les marchés, simule des ordres, mesure ses résultats et ne change ses réglages qu'après validation. L'iPhone sert à consulter et à commander ; il peut être éteint.

**Par défaut, tout est virtuel.** Le propriétaire peut relier son propre compte Trading 212 : d'abord le compte d'entraînement, puis, sous conditions, de l'argent réel, avec une confirmation pour chaque ordre. Voir [docs/COURTIER.md](docs/COURTIER.md). Les résultats simulés ne garantissent rien : la plupart des stratégies techniques ne battent pas un simple achat conservé, et l'application vous le montrera quand ce sera le cas.

## Par où commencer

| Vous voulez | Lisez |
| --- | --- |
| Mettre l'application en ligne gratuitement (environ 45 minutes) | [docs/DEPLOIEMENT.md](docs/DEPLOIEMENT.md) |
| L'installer sur votre iPhone | [docs/IPHONE.md](docs/IPHONE.md) |
| Parler à l'IA et lui donner des consignes | [docs/PARLER.md](docs/PARLER.md) |
| Relier un vrai courtier, et connaître les garde-fous | [docs/COURTIER.md](docs/COURTIER.md) |
| Vendre des abonnements, offrir des mois | [docs/ABONNEMENTS.md](docs/ABONNEMENTS.md) |
| Savoir ce que le gratuit ne permet pas | [docs/LIMITES.md](docs/LIMITES.md) |
| Comprendre ou modifier le code | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |

## Essayer sur votre ordinateur

Il faut Python 3.12 ou plus récent et Node.js 22.

```bash
./scripts/install.sh      # macOS, Linux
./scripts/start.sh
```
```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1   # Windows
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

Ouvrez http://localhost:8000 et créez votre accès avec le code d'installation affiché à la fin de l'installation.

## Commandes utiles

À lancer depuis `backend/`, avec l'environnement Python activé.

| Commande | Effet |
| --- | --- |
| `python -m app.cli doctor` | Vérifie la base et chaque fournisseur de données en conditions réelles |
| `python -m app.cli tick` | Exécute un cycle du moteur |
| `python -m app.cli learn` | Lance une séance d'apprentissage |
| `python -m app.cli backup` | Crée une sauvegarde chiffrée |
| `python -m app.cli restore FICHIER` | Restaure une sauvegarde (`--force` pour remplacer des données) |
| `python -m app.cli secrets` | Génère de nouveaux secrets |
| `python -m pytest` | Lance les tests (dont `TEST_DATABASE_URL=postgresql://...` pour PostgreSQL, dans une base vide : elle est effacée) |

## Données utilisées

| Marché | Fournisseur | Secours | Fraîcheur |
| --- | --- | --- | --- |
| Crypto | Binance, API publique sans clé | Kraken | En direct |
| Actions, ETF, devises, matières premières, indices | Yahoo Finance via `yfinance` | Aucun | Différée, souvent de 15 minutes ; l'heure du prix est toujours affichée |
| Taux de change | Binance et Yahoo | Taux de référence BCE (Frankfurter) | Variable |

`yfinance` n'est pas affilié à Yahoo et ses données sont destinées à un usage personnel. N'exploitez pas cette application commercialement sans fournisseur sous licence.

Graphiques : [Lightweight Charts](https://www.tradingview.com/) de TradingView, licence Apache 2.0.
