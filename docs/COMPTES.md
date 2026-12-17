# Comptes et connexion Google

Chaque compte a son portefeuille, ses positions, ses réglages, ses alertes et son IA. Les analyses de marché, les stratégies et l'expérience sont communes.
Le cloisonnement est appliqué à toutes les requêtes par `backend/app/tenant.py` : sans compte désigné, une donnée personnelle ne peut pas être lue.

## Brancher Google (une fois, gratuit)

1. Ouvrir https://console.cloud.google.com, créer un projet.
2. « Google Auth Platform » : nom de l'application, votre adresse, type d'utilisateurs « Externe », puis publier l'application. Seules l'adresse et le nom sont demandés, sans validation par Google.
3. « Clients », « Créer un client », type « Application Web ». URI de redirection autorisé : `https://VOTRE-SITE/api/auth/google/callback` (l'écran Comptes l'affiche, prêt à copier).
4. Sur Render, page Environment : `GOOGLE_CLIENT_ID` et `GOOGLE_CLIENT_SECRET`.

Ces deux valeurs ne vont ni dans le code, ni dans GitHub.

## Qui peut entrer

Par défaut, seules les adresses invitées depuis l'écran Comptes. L'accès peut être ouvert à tous, dans la limite de 20 membres : au-delà, l'hébergement gratuit ne suit plus.
Le propriétaire ne voit dans l'application ni les positions, ni les ordres des autres ; il a en revanche accès à la base de données. Prévenez vos invités.

# Ce que l'IA apprend

- Bilan de chaque vente : cause probable, meilleur et pire moment, conséquence. Second regard quelques jours plus tard.
- Tout nouveau signal est suivi jusqu'à son terme, même sans achat.
- Effets bornés : confiance (±20 points de qualité), montant (×0,5 à ×1,5, sans dépasser le risque autorisé), mise en pause d'une stratégie nettement perdante, pause sur un actif qui vient de faire perdre.
- Une cause répétée devient une hypothèse testée le dimanche sur l'historique, avec la même validation que les autres. Aucun réglage ne change sans elle.

Apprendre ne garantit pas de gagner : avec peu de ventes, ces mesures restent incertaines.
