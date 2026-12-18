# Relier un vrai courtier

Tous les abonnés peuvent relier un compte **démo** (argent fictif). L'argent réel reste réservé au propriétaire : transmettre des ordres ou gérer l'argent d'autres personnes demande un agrément de l'AMF, et le site ne le fait jamais.

**Vous pouvez perdre tout l'argent engagé. Rien ne prouve que cette IA gagne de l'argent.**

## Les trois profils

| Profil | Argent | Qui décide |
| --- | --- | --- |
| Virtuel | Fictif, dans l'application | L'IA et vous, sur tous les marchés |
| Démo courtier | Fictif, chez Trading 212 (« Practice ») | Les décisions de l'IA sur les actions et ETF y sont reprises automatiquement |
| Argent réel | Le vôtre, chez Trading 212 (« Invest », en euros) | L'IA propose, vous confirmez chaque ordre |

C'est la même IA partout : elle apprend sur le virtuel, et seules ses décisions sont reprises ailleurs, à l'échelle de votre plafond.

## Les verrous

Pour ouvrir l'argent réel : 10 ordres réussis en démo, 7 jours d'essai, aucun ordre au sort inconnu, avoir 18 ans et écrire la phrase d'avertissement.

Pour que l'IA achète sans demander avec de l'argent réel : 100 ventes virtuelles, 90 jours de recul et un résultat meilleur qu'un simple ETF monde. Ce verrou est vérifié à chaque envoi, pas seulement à l'écran.

Limites permanentes : le plafond que vous fixez, un quart de ce plafond par ordre, arrêt des achats après 5 % du plafond perdus dans la journée, bouton « Tout arrêter ». L'IA ne vend que ce qu'elle a acheté, jamais vos autres actions.

## Ordres jamais doublés

L'API de Trading 212 exécute deux fois un ordre envoyé deux fois. L'application enregistre donc l'envoi avant de le faire, et ne renvoie jamais un ordre dont la réponse s'est perdue : elle le recherche dans l'historique du compte.

## Vos clés

Elles sont collées dans l'application, chiffrées avec la clé secrète du serveur et jamais réaffichées. Si `SECRET_KEY` change, il faut relier le compte à nouveau. Supprimez aussi la clé chez Trading 212 quand vous retirez le compte.

## Ce qui n'a pas été vérifié

- Le code a été écrit d'après la documentation publique de l'API (version bêta) et testé contre un courtier simulé. Le premier vrai essai est le vôtre, en démo.
- Trading 212 peut refuser l'ouverture d'un compte ou l'accès à l'API selon votre pays et votre situation.
- Si le serveur gratuit s'arrête, les stops de l'IA ne sont plus surveillés : aucun stop n'est posé chez le courtier. Même quand tout marche, une vente de protection en argent réel attend votre confirmation.
- Les impôts sur les gains sont à votre charge.
