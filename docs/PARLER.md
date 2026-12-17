# Parler à l'IA

La perle en bas à droite ouvre la conversation, sur tous les écrans. Vous pouvez écrire ou dicter avec le micro du clavier.

| Vous voulez | Dites par exemple |
| --- | --- |
| Fixer un objectif | « Fais 50 € de bénéfice ce mois-ci », « gagne 5 % en 3 semaines » |
| Choisir où elle investit | « Investis dans Nvidia et Microsoft », « mise sur le luxe », « n'achète que des ETF », « évite les cryptos » |
| Encaisser les gains | « Prends tes bénéfices », « vends dès que tu gagnes 15 % » |
| S'arrêter à une valeur | « Arrête-toi quand le portefeuille vaut 10 000 € » |
| Limiter ses achats | « Pas plus de 100 € par achat », « garde 200 € de côté » |
| Changer le niveau de risque | « Sois plus prudent », « sois dynamique » |
| Passer un ordre virtuel | « Achète 50 € d'Apple et 30 € d'or », « vends la moitié de Tesla » |
| Comprendre | « Pourquoi as-tu acheté Pepe ? », « qu'as-tu appris ? », « que penses-tu d'Airbus ? » |
| Revenir en arrière | Le bouton « Annuler cette consigne », ou « oublie Tesla », « oublie toutes mes consignes » |

## Ce qu'il faut savoir

- Si le serveur a une clé `LLM_API_KEY`, chaque message est traduit en consignes par un modèle de langage (Groq par défaut, offre gratuite sans carte). Le message part alors chez Groq. Le modèle ne fait que traduire : il ne passe aucun ordre et n'écrit aucune réponse, c'est le code du site qui vérifie et applique chaque consigne.
- Sans clé, ou si Groq est lent, en panne ou au bout de son quota gratuit, des règles écrites prennent le relais. Elles comprennent moins de tournures et le disent quand elles ne comprennent pas.

### Brancher Groq (5 minutes, gratuit)
1. Créez un compte sur console.groq.com, puis une clé dans « API Keys ».
2. Sur Render, page Environment du service, ajoutez `LLM_API_KEY` avec cette clé, puis enregistrez. Le service redémarre seul.
- Un objectif n'est pas une promesse. Une fois atteint, l'IA arrête d'acheter. Elle n'augmente jamais les risques pour y arriver.
- Un actif prioritaire est analysé plus souvent et accepté avec 5 points de moins. Il lui faut toujours un vrai signal.
- Un ordre demandé dans la conversation n'est exécuté qu'après votre appui sur « Acheter » ou « Vendre », et passe par les mêmes contrôles de risque que les autres.
- Aucun ordre réel ne peut être passé depuis la conversation.
