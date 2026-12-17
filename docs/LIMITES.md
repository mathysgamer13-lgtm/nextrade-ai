# Limites réelles de la version gratuite

Aucun hébergement gratuit ne garantit un fonctionnement 24 h/24. Voici les limites relevées en décembre 2026 et la réponse apportée.

| Service | Limite | Conséquence et réponse |
| --- | --- | --- |
| Render, offre gratuite | Mise en veille après 15 minutes sans trafic ; 750 heures par mois ; 512 Mo ; fichiers effacés à chaque redémarrage | Cloudflare empêche la veille. Un mois complet fait 744 heures. Rien n'est stocké sur le serveur. Render déconseille cette offre pour la production |
| Supabase, offre gratuite | 500 Mo ; 5 Go de lecture par mois ; pause après 7 jours d'inactivité ; pas de sauvegarde | Les vieilles analyses sont purgées, le moteur maintient l'activité, la sauvegarde est faite par GitHub |
| Cloudflare Workers, gratuit | 10 ms de calcul par appel, 5 déclencheurs | Trop peu pour Python et l'apprentissage, suffisant pour réveiller le serveur |
| GitHub Actions | Horaires non garantis ; planifications désactivées après 60 jours sans activité sur un dépôt public | Utilisé en secours seulement. La séance hebdomadaire tente de réactiver les planifications ; GitHub vous écrit s'il les coupe |
| Yahoo Finance | Pas d'API officielle, limites non publiées, retard fréquent | Débit lissé, pause automatique, prix toujours datés, achats suspendus si les données manquent |
| Binance | Limite de requêtes par adresse | Débit lissé, secours Kraken |

## Ce qui se passe en cas de panne

| Panne | Réaction |
| --- | --- |
| Render redémarre ou plante | Le cycle coupé est marqué « interrompu », le suivant reprend. Aucun ordre n'est exécuté deux fois |
| Render reste arrêté | GitHub le détecte au passage suivant, tente de le réveiller, puis exécute le cycle à sa place et vous prévient |
| Coupure de plusieurs heures | Au retour, les stops et objectifs sont rejoués bougie par bougie, au prix et à l'heure où ils auraient été touchés |
| Supabase indisponible | Tout s'arrête et reprend à son retour. C'est le seul point de panne unique |
| Render, Cloudflare et GitHub en panne ensemble | Plus rien ne tourne et aucune alerte ne part. Pour le savoir, ajoutez une surveillance externe de `/api/health` (UptimeRobot, gratuit) |

## Pour un vrai 24 h/24

`docker compose up -d` sur un Raspberry Pi 4 ou 5, ou un vieux PC, supprime les limites de Render et de Supabase. La disponibilité devient celle de votre électricité et de votre box. Pour y accéder à distance avec l'iPhone, ajoutez un tunnel HTTPS gratuit, par exemple Cloudflare Tunnel ou Tailscale : une PWA exige HTTPS.

## Limites de la simulation

- Achat seul, sans levier ni vente à découvert.
- Les matières premières suivent le contrat à terme de Yahoo, en fraction, sans frais de renouvellement ni marge.
- Une position de devises est simulée comme un contrat sans levier ni frais de portage.
- Les divisions d'actions sont appliquées à vos positions (au-delà d'un rapport de 1,35). Les dividendes ne sont pas versés sur le cash.
- Les indices ne s'achètent pas : choisissez un ETF.
- Les actifs étudiés sont ceux qui existent aujourd'hui : les sociétés disparues manquent, ce qui embellit les résultats passés (biais du survivant).
- Le lien avec un vrai courtier a ses propres limites, décrites dans [COURTIER.md](COURTIER.md).
