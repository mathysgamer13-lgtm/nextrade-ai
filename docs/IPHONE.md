# Installer sur l'iPhone

Il faut iOS 16.4 ou plus récent pour les notifications.

1. Ouvrez **Safari** et allez à l'adresse de votre application (`https://...onrender.com`).
2. Touchez **Partager**, puis **Sur l'écran d'accueil**, puis **Ajouter**.
3. Fermez Safari et ouvrez NEXTRADE **depuis son icône**.
4. Connectez-vous. La session dure 30 jours.
5. **Menu > Paramètres > Activer sur cet appareil**, acceptez, puis **Envoyer un test**.

Les notifications ne s'activent pas depuis un onglet Safari : Apple les réserve aux applications ajoutées à l'écran d'accueil.

## Bon à savoir

- Rien ne tourne sur l'iPhone. Éteignez-le : le moteur continue.
- Si l'application affiche « Le serveur gratuit se réveille », attendez jusqu'à une minute. Elle s'ouvre ensuite seule.
- L'IA est **suspendue** au départ. Activez-la dans **Auto Trader**.
- **Suspendre l'IA** bloque immédiatement tout nouvel ordre de sa part. Vos stops et objectifs restent surveillés.

## Vers une application native

L'interface parle au serveur uniquement par l'API `/api`, et toute la logique est sur le serveur. Deux voies sont possibles : envelopper le dossier `frontend/dist` avec Capacitor, ou écrire une interface SwiftUI sur la même API. Publier sur l'App Store exige un compte développeur Apple payant ; les notifications passeraient alors par APNs au lieu du Web Push.
