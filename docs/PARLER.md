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

## Comment l'IA décide seule

Elle n'attend pas un pourcentage fixé à l'avance. À chaque passage, elle juge chacune de ses positions :

- elle vend quand la raison d'acheter a disparu : tendance retournée, score effondré ;
- elle encaisse la moitié d'un gros gain quand le mouvement s'essouffle, et laisse courir le reste ;
- elle relève son stop à mesure que le gain grandit : une position qui a bien monté ne peut plus finir en perte ;
- elle vend une position qui ne bouge plus depuis des jours, pour utiliser l'argent ailleurs ;
- quand le portefeuille est plein, elle remplace sa position la plus faible par une occasion nettement meilleure ;
- quand le marché chute dans son ensemble (bitcoin ou S&P 500 en baisse), elle devient plus exigeante et achète de plus petits montants ;
- chaque soir, elle envoie un bilan de sa journée.

Les seuils sont calculés d'après la volatilité habituelle de chaque actif. La consigne « encaisse à 10 % » reste possible, mais n'est plus nécessaire.

## Ce que l'IA lit et d'où elle apprend

- **Actualités :** chaque heure, elle lit les titres de Yahoo Finance, Google Actualités, CoinDesk et Cointelegraph pour ses positions et ses meilleures pistes. Deux mauvaises nouvelles récentes retiennent un achat ; sur une position déjà en perte, elles la font sortir avant le stop. Elle ne garde que les titres et les liens, jamais les articles.
- **Tous les comptes :** ce qu'un signal a vraiment rapporté est mis en commun, et un actif qui a fait perdre plusieurs fois, sur n'importe quel compte, est mis de côté pour tous. Les leçons détaillées et les montants restent privés.
- **Bourses du monde :** Tokyo et Hong Kong la nuit, Paris, Londres et Francfort de 9 h à 17 h 30, New York de 15 h 30 à 22 h, cryptos tout le temps, heure de Paris.
