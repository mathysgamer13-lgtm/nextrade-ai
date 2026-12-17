# Abonnements

Le propriétaire a tout, gratuitement. Les autres comptes ont besoin d'un abonnement actif ; sans lui, ils passent en lecture seule : ils voient leur portefeuille, mais l'IA cesse d'acheter et de vendre pour eux et ils ne peuvent plus lui parler. Les stops de leurs positions restent surveillés.

| Accès | Comment il s'obtient |
| --- | --- |
| Essai | Automatique à la création d'un compte : formule Pro pendant 3 jours (réglable), une seule fois par adresse, sans carte |
| Mois offerts | Administration, bouton « Offrir ». Marche aussi pour une adresse qui n'a pas encore de compte : les mois s'appliquent à son inscription |
| Paiement | Stripe, chaque mois. Résiliation par l'abonné lui-même, accès jusqu'à la fin du mois payé |

Les formules (nom, prix, messages par jour, backtesting, capital au choix) se règlent dans Administration. Un nouveau prix vaut pour les nouveaux abonnements.

## Brancher Stripe

1. Créez un compte sur stripe.com et renseignez votre activité. Vendre des abonnements est une activité commerciale : en France il faut un statut (la micro-entreprise suffit pour commencer), et les revenus se déclarent.
2. Dans Développeurs, puis Webhooks, ajoutez l'adresse `https://nextrade-ai.onrender.com/api/billing/webhook` avec les événements `checkout.session.completed`, `customer.subscription.updated`, `customer.subscription.deleted` et `invoice.paid`.
3. Dans Paramètres, puis Portail client, enregistrez la configuration.
4. Sur Render, ajoutez `STRIPE_SECRET_KEY` et `STRIPE_WEBHOOK_SECRET`.

Commencez en mode test (clés `sk_test_`), avec la carte d'essai de Stripe, avant de passer aux vraies clés.

## Limites à connaître

- Le site n'a été essayé qu'avec un Stripe simulé.
- L'hébergement gratuit (Render, Supabase, quota gratuit de Groq partagé par tous les comptes) ne suit pas au-delà d'une vingtaine de membres actifs. Des clients qui paient attendent un service qui ne s'endort pas : prévoyez un hébergement payant avant d'en avoir beaucoup.
- Les membres restent en virtuel. Le profil courtier et l'argent réel sont réservés au propriétaire.
- Vendre l'accès à des avis sur des actions peut relever des règles sur les recommandations d'investissement (AMF). Faites vérifier vos conditions de vente et vos mentions avant d'encaisser.
