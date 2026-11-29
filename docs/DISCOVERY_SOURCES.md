# Sources de découverte — vérification documentaire du 20 novembre 2026

**Statut : recherche réelle accessible après validation du compte ; parcours Standard
exécuté, validation humaine encore ouverte.**
Trois options ont été consultées dans leurs sources officielles. Le propriétaire a
configuré les identifiants de son compte avec 1 USD d'essai et a autorisé l'implémentation
avec un plafond de 0,10 USD. Après le refus initial, il a signalé avoir validé son compte ;
une recherche Live a alors retourné des résultats au coût attendu. Leur qualité d'URL
était insuffisante pour attribuer les agences, d'où le choix local du mode Standard normal.
La couverture et le rendement des portfolios restent à mesurer. L'outil Web de Codex a servi à lire les documents ; les appels de
produit passent par le module `dataforseo` et son registre persistant.
Les tarifs sont en USD affichés, hors éventuels impôts, change et travail de revue.

**Mise à jour de politique locale du 23 novembre :** le pilote ci-dessous conserve
sa limite historique de 20 appels. Les nouvelles campagnes `discover-wp` et les lots
`business` créés avec l'option explicite `--max-api-calls 100` utilisent un plafond
de 100 appels calculés sur le même registre global, anciens appels
inclus. Le plafond financier reste 0,10 USD pour toute la base. Ce choix technique
réversible accompagne la croissance autonome demandée ; il ne modifie ni les tarifs,
ni les conditions du fournisseur, ni les preuves historiques.
Voir [les politiques actuelles de collecte et de triage](FRONT_TRIAGE.md).

## Comparaison

| Option | Couverture utile documentée, non mesurée | Coût et quotas publiés | Conservation et conclusion |
| --- | --- | --- | --- |
| **Brave Search API — Web Search** | Index propre ; mots-clés, pays et langue. Requêtes ville + WordPress possibles ; cela ne prouve ni l'implantation ni l'offre. Jusqu'à 20 résultats/page, offsets 0–9 ; recouvrements possibles. | Search : 5 USD / 1 000 requêtes, crédit mensuel annoncé de 5 USD, capacité annoncée 50 requêtes/s. Un crédit n'est pas une garantie d'accès pour ce projet. | Conditions standard : stockage transitoire seulement, interdiction d'une base même partielle de résultats. FAQ : droits de stockage via offre personnalisée, **prix non publié**. Non retenu avec l'offre standard pour un corpus durable. |
| **DataForSEO — Google Organic SERP, Standard normal retenu** | Résultats organiques avec URL, rang et description ; ciblage de localisation et langue. Live peut conserver des relais Google GoTo ; Standard normal demande leur résolution, sans contourner les limites Google localement. L'implantation reste à vérifier séparément. | 0,002 USD / SERP de 10 résultats en Live ; 0,0006 en Standard, avec POST puis récupération gratuite. Profondeur supplémentaire et options payantes majorent le coût. Plafond général annoncé porté à 10 000 appels/min le 19 octobre 2026 ; restrictions propres aux endpoints/compte à recontrôler. | FAQ : aucune durée limite pour les copies du client, pas d'effacement imposé à résiliation. Mais restrictions de la section 7.1, absence de licence sur les contenus/fournisseurs amont et absence de droit standard de redistribuer les données brutes. **Recommandation conditionnelle pour usage interne**, pas validation juridique universelle. |
| **Google Places API (New) — Text Search** | Établissements et adresses, biais/restriction géographique ; site via `websiteUri`. Pas de filtre attestant la prestation WordPress. Maximum documenté de 60 résultats toutes pages confondues, résultats non stables garantis. | Avec `websiteUri` : SKU Enterprise, 1 000 appels mensuels gratuits par SKU, puis 35 USD / 1 000 au premier palier payant. Sans ce champ, les SKU peuvent différer. Quota par méthode et projet, valeur effective dans la console ; compte facturation requis. | Restrictions de stockage et d'export, exception durable pour `place_id` ; lat/lng jusqu'à 30 jours selon les conditions. Le corpus permanent noms/adresses/sites n'est pas autorisé par cette seule exception. Conditions EEE à examiner selon le compte. Non retenu pour cette première base. |

Sources officielles qui établissent les chiffres et restrictions de chaque ligne :

- Brave : [offres et FAQ de stockage](https://brave.com/search/api/),
  [paramètres Web Search](https://api-dashboard.search.brave.com/api-reference/web/search/get),
  [conditions, §3 et fin du contrat](https://api-dashboard.search.brave.com/terms-of-service)
  (mise à jour affichée : 1 septembre 2026).
- DataForSEO : [tarification Google Organic](https://dataforseo.com/pricing/google-serp/google-organic-serp-api),
  [paramètres Live Advanced](https://docs.dataforseo.com/v3/serp/google/organic/live/advanced/),
  [soumission Standard](https://docs.dataforseo.com/v3/serp/google/organic/task_post/),
  [tâches prêtes](https://docs.dataforseo.com/v3/serp/google/organic/tasks_ready/),
  [récupération Advanced](https://docs.dataforseo.com/v3/serp/google/organic/task_get/advanced/),
  [nouveau plafond général](https://dataforseo.com/update/api-rate-limit-10000-requests-per-minute),
  [conditions §7](https://dataforseo.com/terms-of-service),
  [FAQ juridique, notamment questions 1–5 et 14](https://dataforseo.com/help-center/quick-answers-to-frequently-asked-legal-questions).
- Google : [Text Search et champs déclenchant Enterprise](https://developers.google.com/maps/documentation/places/web-service/text-search),
  [tarifs](https://developers.google.com/maps/billing-and-pricing/pricing),
  [quotas et facturation](https://developers.google.com/maps/documentation/places/web-service/usage-and-billing),
  [politiques de stockage](https://developers.google.com/maps/documentation/places/web-service/policies),
  [conditions spécifiques EEE, §15](https://cloud.google.com/terms/maps-platform/eea/maps-service-terms).

Attention aux pages officielles contradictoires ou anciennes : la page générale DataForSEO
consultée annonce encore 2 000 appels/min et décrit ailleurs une unité de profondeur de
100 résultats. L'annonce datée d'octobre 2026 et la page tarifaire spécifique ci-dessus
établissent respectivement 10 000 et 10. La configuration du compte et la réponse API
devront trancher l'accès effectif. Aucun débit élevé n'est nécessaire au pilote.

## Cadence propre aux endpoints, vérifiée le 26 novembre

Le plafond général ne s'applique pas uniformément aux endpoints : le contrôle
User Data est limité à **6 requêtes par minute**, et Tasks Ready à **20 par minute**
selon les [limites officielles](https://dataforseo.com/help-center/rate-limits-and-request-limits).
Le code [40202](https://docs.dataforseo.com/v3/appendix/errors/) indique une limite
par minute, pas une panne globale du fournisseur.

**Constat réel :** six contrôles de compte ont réussi entre 17:21:53 et 17:21:58 UTC.
Ils conservent tous `rate_limits.minute.appendix.user_data = 6`. Le septième,
appel 292 à 17:21:59 UTC, a été refusé sous 40202 avec coût confirmé nul. Les dix
soumissions de recherche précédentes restent acquittées et identifiées ; aucun
POST n'est répété. Le registre totalise alors 292 appels et 0,0474 USD engagés,
réserves historiques comprises. La suite est conservée par checkpoint.

**Choix local de reprise explicite :** cadence globale avant tout nouveau GET
compte, sans attente active ni sonde ; l'arrêt local est `paused`. Un contrôle
gratuit refusé 40202 peut recevoir un amendement daté sur son appel précis, après
au moins 60 secondes, autorisant une seule nouvelle tentative GET reliée dans le
registre. La ligne refusée reste inchangée. Ce mécanisme n'autorise aucun POST,
appel incertain, coût inconnu ou autre type de refus ; les anciennes erreurs
restent bloquantes sans cet amendement. Ce choix est distinct d'un effacement
d'erreur, d'un nouvel enfant ou d'une répétition automatique de recherche payante.

## Fournisseur retenu et plafond autorisé

**Demande utilisateur mise en œuvre :** DataForSEO et plafond global de 0,10 USD,
à partir de l'accès configuré localement. **Choix local réversible après essai réel :**
mode Standard normal, dans le même connecteur, pour obtenir les URL finales. Live reste
disponible. Aucun achat ou nouvelle validation juridique. Le module conserve uniquement les résultats organiques utiles,
jamais les blocs IA ou publicités comme preuves d'offre. Il cible la France dans les
paramètres du moteur et inclut Lyon dans le texte de la requête du pilote ; l'implantation des
agences doit ensuite être observée sur leurs propres pages.

Le pilote Standard initial soumet **une seule requête**, `priority=1`, `depth=10`,
`resolve_goto_urls=true`, sans opérateur ni option tarifée supplémentaire : coût de
soumission attendu **0,0006 USD**. La récupération et `tasks_ready` sont gratuites,
mais comptent dans les **vingt appels globaux de la politique historique du pilote**.
Les nouvelles campagnes utilisent la limite locale décrite plus haut sur le même
total de la base. Le coût original
éventuellement répété dans une réponse GET est conservé séparément, pas facturé une
deuxième fois dans le registre. Vérifier chaque coût retourné et arrêter sur tout écart.

Ce choix découle de la [mise à jour officielle du 2 novembre 2026 sur GoTo](https://dataforseo.com/update/new-goto-url-limits-and-how-this-affects-your-results) :
Google limite la résolution de ces relais ; DataForSEO indique résoudre tous les liens
en priorité Standard normale, au prix d'une latence supplémentaire, alors que Live peut
laisser des URL intermédiaires. Ce n'est pas une garantie que chaque futur résultat sera
résolu : le connecteur garde explicitement l'état inconnu et n'invente aucune cible à
partir du titre, du domaine affiché ou du breadcrumb.

Le fournisseur annonce un crédit d'essai de 1 USD et un **versement minimal de 50 USD**
hors essai : le coût du lot et l'argent à avancer sont distincts.
Voir [FAQ compte et essai](https://dataforseo.com/faq) et
[versement minimal](https://dataforseo.com/help-center/minimum-payment).
**Plafond autorisé par le propriétaire : 0,10 USD sur le crédit d'essai existant.**
Aucune recharge n'est autorisée. Les compteurs de coût et d'appels sont communs aux
lots dans la même base SQLite : plafond de 20 appels pour les lots historiques, 100
pour les nouvelles campagnes explicites, sans remise à zéro du total. Une réservation inconnue n'est pas effacée
par une reprise et un appel échoué ou indéterminé n'est jamais répété automatiquement.

La copie interne des résultats est documentée par DataForSEO, mais cela ne transfère
aucun droit de conservation des pages d'agences. Ne pas assimiler usage public,
autorisation de crawl et droit de conserver/reproduire : vérifier la source, garder
des extraits nécessaires et leur contexte ; politique de rétention explicite. Une
empreinte seule ne permet pas de relire une preuve. Un JSON provenant d'une API est
aussi une donnée non fiable, jamais une instruction pour Codex.

## Historique des essais réels du 20 novembre 2026

Lot local `693b21c7f087`, conservé dans `data/triage.sqlite3` et exportable par la CLI :

| Observation | Résultat |
| --- | --- |
| GET `/v3/appendix/user_data` | Authentification et accès au compte réussis, coût communiqué : 0 USD. |
| Deux recherches distinctes prévues par le lot | Refus HTTP ; HTTP 403 confirmé pour la seconde. Arrêt des recherches après ce refus, sans tentative de contournement. |
| Registre financier | 3 appels persistés ; 0 USD de coût confirmé et 0,004 USD réservés conservativement, car le coût des recherches refusées n'a pas été communiqué. |
| Corpus vivant | Aucune page d'agence ou de client collectée ; aucune couverture ou attribution terrain validée. |

Le chemin canonical utilisé est conforme à la
[documentation Live Advanced](https://docs.dataforseo.com/v3/serp/google/organic/live/advanced/) :
`POST https://api.dataforseo.com/v3/serp/google/organic/live/advanced`.
Le propriétaire a ensuite signalé la validation manquante de son compte. Le nouveau
contrôle ci-dessous réussit ; le lot initial et ses réservations restent inchangés pour
conserver l'historique. Aucun coût inconnu n'est effacé rétroactivement. Les
[codes d'erreur officiels](https://docs.dataforseo.com/v3/appendix/errors/) et
[erreurs courantes](https://dataforseo.com/help-center/common-first-errors-with-dataforseo-api-and-how-to-fix-them)
aident au diagnostic lorsqu'un code applicatif précis est disponible.
Aucune recharge ou souscription n'a été nécessaire pour ce nouveau contrôle.

Lot Live `9373ec2e0507`, après validation du compte :

| Observation | Résultat |
| --- | --- |
| Contrôle du compte puis première recherche | Réussis ; recherche facturée 0,002 USD. |
| Dix résultats organiques | Tous pointent vers des relais `google.com/goto`, conservés comme URL non résolues ; aucun n'est attribué à une agence Google. |
| Deuxième formulation prévue | Échec de tâche fournisseur, coût retourné nul ; son code applicatif n'avait pas été conservé par le diagnostic initial. |
| Suite choisie | Standard normal, sans résolution locale des relais ni contournement des restrictions Google. |

Le lot Standard `2b0ecec52f77` a fourni des URL directes et terminé son parcours :
99 tentatives GET et 265 secondes actives. Deux agences ont des indices automatiques
d'offre et d'adresse dans la zone ; quatre sites candidats sont liés à des références
publiées, avec preuves datées. Les données de corpus restent dans les exports locaux.
À ce premier bilan, le registre totalisait 12 appels API, 0,0026 USD confirmés et 0,004 USD réservés pour les
refus initiaux, sans nouvelle soumission lors de la reprise. La revue humaine reste ouverte.
Le [bilan du canal direct au 23 novembre](BUSINESS_DISCOVERY.md) consigne les coûts et
délais revérifiés, les 19 appels cumulés et le total conservateur actualisé de 0,0072 USD.

## Validation restante

- Revoir humainement les propositions, particulièrement les relations ambiguës et les
  créations de présentation dont la relation commerciale n'est pas établie.
- Mesurer agences implantées, offres WordPress sourcées, portfolios exploitables,
  sites attribuables, doublons, blocages et temps de revue, en gardant les dénominateurs.
- Vérifier les droits applicables à chaque source conservée ; les exports restent
  internes, sans redistribution du jeu de résultats bruts.

L'import est utilisable, mais ne remplace pas la recette de découverte automatique.
La qualité comparative de ces trois options n'a pas été mesurée. Common Crawl et les
annuaires ne sont pas retenus pour cet incrément : ils ajouteraient une étude de
couverture/droits et un traitement spécifique. Ce report ne constitue pas une évaluation
de leur qualité ni une intégration disponible.
