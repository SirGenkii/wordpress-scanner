# Rechercher jusqu'à 50 dossiers WordPress avec anomalie

La demande utilisateur du 24 novembre 2026 autorise l'élargissement de la recherche
jusqu'à une cinquantaine de sites WordPress à vérifier, ou l'indisponibilité de l'API.
Le plafond financier persistant de 0,10 USD reste appliqué. Les premiers lots ont
un garde technique global de 100 appels. Le 25 novembre, le propriétaire a réaffirmé
explicitement de poursuivre jusqu'à 50 sites ou une vraie indisponibilité de l'API.
Le garde de cette chasse est donc amendé explicitement à 1 000 appels, sans modifier
les limites des anciens lots, effacer le registre ou augmenter le budget financier.
Ce nombre est un choix local de garde, pas un quota du fournisseur ni une preuve
de panne. Aucun contact commercial ni test actif n'est déclenché.

## Exécution et reprise

Depuis la racine, après l'arrêt de tout autre collecteur utilisant la même base :

```bash
python3 -m wp_public_triage.hunt --parents LOT_DE_DECOUVERTE --cities Bordeaux Toulouse Nantes Rennes Montpellier Marseille
python3 -m wp_public_triage.hunt --resume IDENTIFIANT_CHASSE
python3 -m wp_public_triage.hunt --resume IDENTIFIANT_CHASSE --report
# Continuation explicite de cette chasse, avec historique du garde technique :
python3 -m wp_public_triage.hunt --resume IDENTIFIANT_CHASSE --raise-api-call-limit 1000 --amendment-reason 'Poursuite explicite demandée le 25 novembre jusqu’à 50 sites ou indisponibilité réelle de l’API ; plafond financier inchangé.'
# Ajout explicite des trois recherches d'erreurs à un ancien plan arrêté :
python3 -m wp_public_triage.hunt --resume IDENTIFIANT_CHASSE --add-error-queries
# Ajout de gisements gratuits distincts, sans recommencer les sources présentes :
python3 -m wp_public_triage.hunt --resume IDENTIFIANT_CHASSE --add-growth-sources LOT_PARENT_1 LOT_PARENT_2
```

`--target` vaut 50 et peut être abaissé. `--pages-per-site` vaut trois (une à cinq).
`--stop-after-steps N` permet un checkpoint sans modifier le plan ; une étape de
contrôle correspond à un sous-lot de dix sites maximum. La CLI affiche l'identifiant
avant toute opération réseau ; le manifeste est conservé dans `metadata`, sous
`hunt:IDENTIFIANT`, dans la même base SQLite et hors Git. Le rapport est en JSON ;
les exports HTML/CSV des sous-lots et les dossiers de revue restent disponibles via
les commandes de contrôle existantes.

Le compteur dédié est affiché dans le tableau local, avec la date de son dernier
checkpoint. Le filtre « Objectif 50 · WordPress à vérifier » sélectionne exactement
les identités de ces dossiers. Il est distinct du compteur historique « Façades à
vérifier », qui garde aussi les anciens constats et les sites sans WordPress prouvé.

```bash
# Rapport strict consultable pendant la collecte, sans verrou de mutation ni réseau :
python3 -m wp_public_triage anomalies
```

Les fichiers `data/exports/anomalies/index.html`, `anomalies.csv` et `anomalies.json`
constituent un instantané cohérent en lecture seule. Relancer l'export actualise
l'instantané sans collecter de page. La shortlist générale reste une autre vue,
avec ses notes attribuées et ses alertes historiques.

## Exécution réelle initiale

Le plan actif `a556a4cc81aa` a été créé avec une cible de 50, trois pages par site,
un parent de croissance `a922068e0aac` et 18 villes françaises. Les trois requêtes
publiques d'erreurs ont été ajoutées par un amendement explicite au même manifeste,
sans réinitialiser aucun quota. Bordeaux/Toulouse/Nantes sont déjà soumises dans
`03c9f12a8a40` : leur reprise adoptera ce lot au lieu de repayer ces recherches.

Point de départ : 505 identités dans le corpus, environ 350 WordPress détectés
éligibles avant regroupement, aucun dossier ne remplissant simultanément les
critères stricts de fraîcheur, CMS et anomalie actuelle. Théâtre de Bulle montre
une signature `wp-die` probable, gardée hors compteur détecté. Les erreurs d'anciennes
références seules ne gonflent pas ce nombre.

Premier dossier strict observé : **Aumélec**, site 271, lot `838474066c3c`.
L'accueil est reçu HTTP 200, redirigé vers `www` par une vraie 301 racine ; il publie
`/contact/`, `/contact` et `/service/bureau-detudes/`, toutes trois reçues HTTP 404
le 24 novembre entre 23:01 et 23:02 UTC (25 novembre à Paris). La preuve WordPress
est datée séparément. Ce sont trois URL d'un seul site, pas trois dossiers.
La cause et le besoin commercial restent à confirmer.

Le correctif d'alias ne fusionne pas les identités : il propage uniquement un
périmètre de collecte prouvé par cette réponse. Les anciens contrôles restent
limités à ce qu'ils avaient effectivement visité. L'audit et la correction des
sources d'agence et variantes de suivi sont consignés dans [HUNT_AUDIT.md](HUNT_AUDIT.md).

La création d'une chasse autorise un **plan borné explicite** : au plus 30 villes,
30 sources de croissance, trois approfondissements par source, 50 campagnes de
contrôle de 100 sites maximum et 24 heures cumulées. Ces bornes sont configurables
uniquement à la création par l'API Python `create_hunt`. Les villes par défaut sont
des villes françaises réparties entre plusieurs régions ; il s'agit d'un choix
local réversible de couverture, pas d'une décision commerciale permanente.

## Ordre du plan

1. Compléter localement les qualifications clientes manquantes pour la version
   technique courante, puis réanalyser le front client, les `site_page` et les
   captures navigateur déjà conservées avec leurs analyseurs courants, sans réseau
   ni effacement des anciennes analyses et sans relancer de navigateur.
2. Contrôler les WordPress prouvés n'ayant pas de contrôle récent, en réutilisant
   les campagnes d'anomalies et les sous-lots `path_check` existants.
3. Approfondir les références des lots parents fournis, sans API. Une source sans
   nouvelle observation cliente n'obtient pas d'autres lots de croissance dans ce plan.
4. Rechercher les trois messages d'erreur publics fixes, avec leurs vérifications
   de contenu et de WordPress distinctes.
5. Rechercher des agences par groupes de trois villes au plus, puis contrôler les
   nouveaux WordPress et approfondir les références réellement obtenues.

Entre les premiers gisements gratuits et les nouvelles campagnes d'agences, les
nouveaux plans incluent trois recherches fixes de messages publics : erreur critique
WordPress en français, erreur de connexion BDD en anglais et erreur PHP contenant
`wp-content`. Cette étape teste un canal plus orienté anomalies, car les portfolios
d'agences peuvent surtout montrer des sites encore suivis. Elle n'est pas une
promesse de rendement : une erreur 5xx peut ne pas être indexée, un résultat moteur
peut être ancien, et l'erreur BDD seule ne prouve pas WordPress.

Les plans déjà créés gardent leur contenu ; `--add-error-queries` enregistre un
amendement daté idempotent, sans nouveau budget financier ou réinitialisation d'un
sous-lot. Arrêter le processus de la chasse avant de modifier son plan. Le manifeste
conserve `last_inventory_summary`, `last_inventory_site_ids` et `last_inventory_at`
pour afficher un suivi daté sans recalcul réseau.

`add_growth_sources(store, id, parents)` et `--add-growth-sources` ajoutent des
familles de découverte distinctes au plan existant, avec un `source_id` stable.
Les ascendants/descendants exacts d'une famille déjà présente sont reconnus, même
si son pointeur a avancé après une croissance ; répéter l'amendement ne rend donc
pas de tours à une source épuisée. Les sources existantes, tours restants, enfant en
cours, villes, autres phases, API et durée ne sont pas réinitialisés. Le total reste
borné à 30 sources et l'ajout est daté. Un parent invalide ou une limite dépassée
rejette l'amendement entier, sans ajout partiel.

Les villes déjà représentées par les parents ne sont pas rachetées. Une campagne
existante du même périmètre est adoptée avec son vrai ID : une campagne terminée
ou limitée est relue sans API, une campagne interrompue reprend ses propres tâches.
Le plan ne crée pas une nouvelle soumission pour masquer un ancien appel indéterminé.

Avant une nouvelle campagne, les appels et montants **globaux** sont vérifiés.
Le groupe peut être réduit à une ou deux villes pour garder la place minimale de
soumettre et récupérer les résultats sous 100 appels. Le pipeline partagé reste
responsable des réservations transactionnelles, coûts réels, erreurs, robots,
protections réseau, temps et budgets de chaque sous-lot. Une durée restante trop
courte pour le plafond du prochain sous-lot arrête le plan conservativement.

Chaque enfant et son pointeur dans le manifeste parent sont créés dans la même
transaction. Une interruption reprend cet enfant ; elle ne recrée ni budget ni
campagne. Les campagnes de contrôle réévaluent le compteur entre leurs sous-lots,
ce qui permet d'arrêter sans parcourir inutilement toute une sélection après la cible.

## Ce qui compte

Le compteur vient exclusivement de `wordpress_anomaly_report` : identité WordPress
détectée avec preuve datée (ou historique explicite) et anomalie publique récente
avec preuves. Les alias canoniques prouvés sont rapprochés pour ce compteur, sans
fusion destructive des identités. Les inconnus, accès refusés, notes seules,
WordPress seulement probable et anciennes références 404 non publiées actuellement
ne font pas atteindre artificiellement la cible.

Les commandes `--report` ouvrent SQLite en lecture seule et n'acquièrent pas le
verrou d'exécution ; elles restent consultables pendant une collecte en cours.

Les états finaux distinguent :

- `target_reached` : le compteur qualifié atteint la cible.
- `api_unavailable` : un refus ou échec réel du fournisseur est conservé ; pas de
  nouvelle soumission payante silencieuse.
- `api_call_limit` / `budget_limited` : limite persistante locale ; ce n'est pas
  une indisponibilité constatée du service.
- `plan_exhausted` / `duration_limited` : plan ou durée bornée épuisés, objectif
  non promis. Un autre plan ne constitue pas une remise à zéro du budget global.

`paused`, `interrupted` et `access_missing` conservent le même manifeste et enfant
pour une reprise. Sans identifiants, le travail gratuit peut avancer, puis le lot
de recherche reste en attente : aucune recherche Web automatique n'est inventée.

`api_state` bloque les nouveaux appels après une indisponibilité constatée. Les
résultats partiels déjà reçus restent des sources gratuites : croissance et contrôles
peuvent finir avant l'arrêt final. Une reprise explicite d'un plan limité peut vider
de nouveaux contrôles gratuits, mais elle ne réouvre pas l'accès API ni son plafond.

## Recherche directe de messages publics

Le module autonome peut être essayé indépendamment du plan, sous le même verrou et
le même registre :

```bash
python3 -m wp_public_triage.error_search --query critical_fr
python3 -m wp_public_triage.error_search --query database_en
python3 -m wp_public_triage.error_search --query fatal_wp
python3 -m wp_public_triage.error_search --resume IDENTIFIANT_LOT
python3 -m wp_public_triage.error_search --resume IDENTIFIANT_LOT --report
```

Une seule requête Standard fixe par lot, dix sites candidats maximum, deux pages
d'identification par site, 100 GET, 600 secondes et 30 secondes par tâche. Au moins
quatre appels globaux doivent rester pour compte/soumission/disponibilité/récupération
avant une nouvelle soumission ; les réservations transactionnelles restent prioritaires.
Sans `--new`, la même requête retrouve son lot et ses tâches fournisseur sans payer
une nouvelle soumission. Un appel indéterminé n'est jamais répété automatiquement.

Les filtres de résultat écartent forums, support, documentation, tutoriels, annuaires
et plateformes connues. Le GET protégé vérifie ensuite le titre et l'URL réellement
reçus ; un tutoriel découvert à cette étape reste une observation, sans devenir un
site candidat du corpus. Chaque résultat et décision de sélection garde sa provenance.

Les cibles admises utilisent `business_targets` et un rôle `business`, sans agence
ni relation de portfolio fabriquée. Le type de découverte est explicitement
`public-error-search-1` ; l'activité est « activité à qualifier », jamais une activité
déduite de l'erreur. Identité et adresse sont extraites seulement si observables.
Le ciblage France reste une zone de recherche, pas une preuve d'implantation.
Un extrait de moteur ne produit aucune qualification CMS ou alerte actuelle.

**Correction vérifiée le 25 novembre :** les modèles initiaux utilisaient `site:`,
`inurl:` et `intitle:`, incompatibles avec le garde de coût du connecteur. Ces
opérateurs multiplient le prix d'une tâche par cinq selon le
[paramètre officiel `keyword`](https://docs.dataforseo.com/v3/serp/google/organic/task_post/).
Les requêtes corrigées utilisent des expressions et exclusions textuelles simples,
le ciblage fournisseur France et la langue française ; elles ne prétendent plus
restreindre les résultats au seul suffixe `.fr`. Les exclusions de sites de support,
forums et tutoriels restent appliquées aux résultats puis au contenu effectivement reçu.

Toutes les requêtes sont maintenant validées par le vrai garde du connecteur
**avant** le contrôle du compte ou toute réservation API, y compris dans les tests
utilisant un client simulé. Une erreur locale de configuration interrompt le lot
sans être qualifiée de panne du fournisseur.

L'essai local échoué reste dans le lot `213b0f5bc267` (appel64) avec son ancien
mot-clé, sa réserve conservatrice de 600 microusd et son absence de résultat.
L'historique de requête et l'amendement du plan rendent sa correction explicite ;
aucune réserve historique n'a été supprimée. La soumission corrigée (appel65) a
été acceptée par le fournisseur et facturée **0,0006 USD**. Les trois résultats
différés ont ensuite été récupérés : ils ont surtout ramené support, forums et
tutoriels, sans nouveau dossier qualifié. Les exclusions de plateformes et de
contenus d'aide multilingues préservent les observations sans en faire des cibles.

Après les premiers contrôles, le faible rendement en anomalies du canal portfolios
a motivé un ordre différent pour les étapes déjà prévues :

```bash
python3 -m wp_public_triage.hunt --resume IDENTIFIANT_CHASSE --prioritize-error-queries
```

Cet amendement est idempotent et daté. L'enfant courant est conservé jusqu'à son
checkpoint, les nouveaux WordPress sont contrôlés, puis les requêtes fixes passent
avant les approfondissements restants. Aucune source, limite, tâche fournisseur,
profondeur ou quota n'est recréé. Si l'API n'est plus accessible ou si les plafonds
ne permettent pas une nouvelle requête, le travail gratuit disponible reste prioritaire.
Les **599 tests** passent dans les deux chemins prescrits (51,242 s / 51,214 s).

## Validation logicielle

Les tests de chasse n'utilisent aucune cible réelle ni identifiant fournisseur.
Ils vérifient reprise après réouverture SQLite, conservation de l'enfant interrompu,
absence de nouveau quota lors d'un checkpoint, limites financières et techniques
globales, adoption des recherches existantes, arrêt des sources sans rendement et
séparation des raisons d'arrêt. Une fixture complète réutilise réellement
`anomaly_campaign` puis `path_check` pour compter un lien de contact publié répondant
404 avec une preuve WordPress distincte. Cela valide l'orchestration, pas le rendement
terrain ou la qualité commerciale des 50 dossiers souhaités.

Validation complète du 25 novembre : **594 tests** ont réussi dans chacun des deux
chemins prescrits par `AGENTS.md` (54,239 s / 54,242 s), sans warning ou test ignoré.
Cette suite inclut les régressions de reprise, attribution, conflits intercanaux,
alias prouvés, migration des analyses, sélection des erreurs publiées et diagnostics
robots. Le suivi daté et le filtre Objectif50 ont été vérifiés sur le tableau réel,
ainsi que la fiche Aumélec à 390 px sans débordement. Les analyses et rapports en
lecture seule ne lancent pas de collecte. La cible de 50 reste en cours.

## Arrêt demandé pour reprise demain

Le 25 novembre, arrêt propre demandé par le propriétaire. Le plan `a556a4cc81aa`
est **en pause**, sans collecteur actif. Point de reprise : 238 WordPress observés
récemment, 111 restant à contrôler dans le corpus initial, **1 dossier qualifié**
(Aumélec), neuf WordPress seulement probables hors compteur. Le sous-lot
`1733a02200f2` reste en pause avec ses tâches, compteurs, observations et quotas.
La base est intègre et sans violation de clé étrangère. Budget : **62 appels API /
0,0132 USD décomptés** sur 0,10 USD ; aucune requête relancée pour l’arrêt.

```bash
python3 -m wp_public_triage.hunt --resume a556a4cc81aa
```

Les deux gisements gratuits `eacce7df7eb3` et `648203bed19f` sont déjà ajoutés au plan,
ainsi que les trois recherches de messages publics. Ne pas recréer de chasse ou
resoumettre Bordeaux/Toulouse/Nantes : le lot `03c9f12a8a40` et ses tâches fournisseur
seront adoptés par la reprise existante. Le rapport strict actualisé est dans
`data/exports/anomalies/index.html`.

## Reprise du 25 novembre

Reprise demandée par le propriétaire, sur le même plan `a556a4cc81aa`, sans nouvelle
chasse ni remise à zéro des tâches ou budgets. Le tableau local est rouvert sur
`http://127.0.0.1:8766`. Au premier checkpoint de cette reprise : 288 WordPress
observés récemment, 61 restant à contrôler dans le corpus initial, **deux dossiers
qualifiables sur 50**. Les acquisitions et approfondissements suivants restent en attente.

Deuxième dossier : **Subtill**, site 414, lien actuellement publié vers
`https://subtill.fr/boutique/`, reçu HTTP 404 le 25 novembre à 09:47:15 UTC. La
preuve WordPress et le lien source sont conservés dans le rapport dédié. Cela ne
décrit ni une panne de tout le site ni une infection.

Un faux positif potentiel est exclu : les liens techniques `/cdn-cgi/`, notamment
la protection d'adresse e-mail Cloudflare, ne sont pas des pages commerciales à
visiter ou à compter comme cassées. Leurs éventuelles observations anciennes
restent conservées mais ne gonflent pas le compteur strict. Le test CLI de reprise
écrit désormais ses exports synthétiques dans son dossier temporaire ; les données
locales sous le paquet restent également ignorées par Git.

Validation de cette reprise : **595 tests** passent dans chacun des deux chemins
prescrits (50,899 s / 50,846 s). La collecte continue ; le plafond API global de
0,10 USD, la réserve historique et la limite technique de 100 appels sont inchangés.

## Analyse complémentaire des pages d'agences

La commande explicite suivante réutilise uniquement le cache, sans verrou de
mutation, écriture SQLite, appel API ou GET :

```bash
python3 -m wp_public_triage.source_triage
```

Elle produit `data/exports/source-anomalies/index.html` et son JSON. Les parseurs
CMS, front et liens publiés sont ceux du produit ; leurs versions et les dates
d'observation originales restent dans le résultat. Les réponses HTML les plus
récentes à une URL remplacent les anciennes, même si leur rôle est différent ou
leur état devient inconnu. Seules les origines exactes du site de l'agence sont
retenues ; aucune relation avec un client n'est créée. Les origines `www`, sans
`www`, HTTP et HTTPS ne sont pas fusionnées dans ce complément. À cette première
étape, ses cas restaient séparés du compteur clients ; leur intégration au compteur
consolidé est décrite dans la poursuite du 25 novembre ci-dessous. Aucune décision
humaine n'est créée ou remplacée.

Premier instantané du 25 novembre : **cinq origines WordPress avec un constat et
un lien interne publié depuis moins de 48 heures**, parmi 995 URL sources :

- Farouk Nasri : plusieurs fiches et une page de service reçues HTTP 500.
- Morgane Pichard : `/portfolio/` reçu HTTP 500 à 10:55:25 UTC.
- Coqpit : pages de pagination 21, 22 et catégorie vitrine 18 reçues HTTP 404.
- Marque Digitale : la fiche `/portfolio/servicenav/` reçue HTTP 404.
- Net Concept : pagination `/nos-realisations/wordpress/page/6/` reçue HTTP 404.

Ce sont des erreurs de pages identifiées, pas des pannes de tout le site ou des
diagnostics d'infection. Les constats du 23 novembre sont explicitement datés et
expireront du rapport courant ; ce complément ne remplace pas une nouvelle visite.
Validation : **607 tests** passent dans les deux chemins prescrits
(60,333 s / 60,376 s), dont chronologie interrôles, perte de publication, refus,
CMS probable, changement de CMS, attribution, lecture seule et échappement HTML.
Le rapport réel a également été vérifié à 390 px sans débordement ; les preuves
répétées se déplient à la demande et restent toutes présentes dans le JSON.

## Nouveaux dossiers clients du lot Bordeaux–Toulouse–Nantes

La reprise a adopté le lot existant `03c9f12a8a40`, puis lancé le contrôle
`0d1e34b7ae0b` sur les 43 nouveaux WordPress éligibles. Au checkpoint du 25 novembre
vers 11:10 UTC, le compteur clients atteint **4/50**. Deux dossiers s'ajoutent :

- **Alma France**, `https://almafrance.fr/tecnologie` : HTTP 404 à 11:08:15 UTC,
  observation 3508. Le lien « Produits » est publié sur l'accueil reçu à 11:07:40,
  observation 3496 ; preuve WordPress de l'accueil, observation 3327 à 10:56:49.
- **Feel de Soi**, `https://feeldesoi.com/contact-2/` : HTTP 500 à 11:08:22 UTC,
  observation 3511. Le lien « Contact » est publié sur l'accueil reçu à 11:07:48,
  observation 3499, puis sur la page rendez-vous, observation 3512. Preuve WordPress
  de l'accueil, observation 3339 à 10:57:22.

Le rapport strict HTML/JSON/CSV a été actualisé avec ces quatre sites. L'automate
continue sur la même chasse, avec les mêmes pointeurs et quotas ; les exports
statiques sont des instantanés datés, le tableau local affiche les checkpoints
suivants. Registre à ce point : 83 appels globaux et 0,0156 USD décomptés,
réserves comprises. L'API est accessible ; le plafond local reste 100 appels et
le plafond financier 0,10 USD. La cible de 50 n'est pas atteinte.

## Poursuite explicite après le bilan intermédiaire

Le propriétaire a demandé de continuer le 25 novembre, en rappelant que le bilan
à quatre dossiers n'était pas une condition d'arrêt. Le processus avait continué
en arrière-plan, mais le retour final était prématuré. La suite reste suivie jusqu'à
la cible ou un échec réel du fournisseur ; une limite d'un plan local se traite
comme telle et ne devient pas une panne de l'API.

`amend_api_call_limit` conserve un amendement daté de 100 vers 1 000 avec le motif,
les totaux historiques et les réservations. Les nouveaux enfants API héritent de
ce garde ; les anciens lots conservent leurs limites de 20 ou 100. Le budget global
de 0,10 USD reste vérifié transactionnellement sur toute la base, anciens échecs et
réserves indéterminées compris. Répéter l'amendement ne recrée aucun quota, aucune
durée ou soumission, et ne lève pas un état réel d'indisponibilité fournisseur.

Le rapport objectif est désormais publié à partir du même inventaire que le
checkpoint, sans seconde analyse ni requête. L'interface propose son lien fixe
`/reports/anomalies` ; les échecs de publication locale sont signalés et conservés
séparément de la collecte. Un navigateur consultant ce lien ne déclenche aucune
collecte, analyse ou écriture de la base.

Les sites d'agences répondent aussi au périmètre demandé : les cinq cas déjà
publiés dans le complément sont éligibles après audit des marqueurs WordPress,
dates, publications et absence d'exclusion humaine. Leur intégration au compteur
consolidé ne crée aucun faux client ni relation de portfolio ; les files de
contrôles clients gardent leur périmètre. Les analyses sources deviennent explicites,
incrémentales et persistées ; les lectures n'exécutent pas les parseurs.

La même chasse a reçu un second amendement, `enable_published_path_expansion` :
au plus 400 sous-lots de dix sites, chacun limité à cinq **nouvelles** pages par
site, 200 GET, 600 secondes et 20 secondes par tâche. Les enfants déjà engagés
finissent avant ce parcours ; les WordPress non encore contrôlés restent prioritaires.
La passe supplémentaire précède ensuite les nouveaux approfondissements et appels API.
Elle ne prend pour sources que les liens des contrôles normaux déjà conservés, pas
les nouvelles réponses de cette passe : il ne s'agit pas d'une exploration récursive.

Le plan conserve une seule affectation de chaque URL à son enfant, même si cet
enfant est interrompu ou limité. Il ne réalloue pas ces URL avec un nouveau quota.
Les sources doivent être encore les dernières réponses observées, HTTP 200,
complètes, dans les 48 heures, avec date et empreinte concordantes. Les URL déjà
observées récemment, refusées, privées, techniques, à paramètres, fichiers ou déjà
engagées sont écartées. L'ordre privilégie les véritables chemins de contact/devis,
puis les autres contacts, services et documents. Les alias gardent leur preuve.

Dernier inventaire avant exécution : 16 989 URL publiées admissibles sur 495 sites
du corpus. Ce nombre est un gisement de contrôle, pas un nombre d'anomalies promises.
L'index `task_edges_task(task_id)` évite les balayages répétés des provenances.
L'amendement réel a conservé à l'identique le lot de croissance courant, les actions,
les anciennes configurations et les 99 appels / 0,0174 USD décomptés ; les clés
étrangères sont valides.

Point réel du 25 novembre à 12:22 UTC : **10/50**, cinq clients et cinq sites
d'agences, analyses sources préparées et rapport publié. **Atlantis Nantes** ajoute
une page `https://www.atlantis-nantes.com/enseignes/service/` annonçant « Page not
found - Atlantis » malgré HTTP 200, observation 4286 à 12:18:46. Le lien « Services »
est publié sur l'accueil observé à 12:18:11, observation 4276 ; preuve WordPress sur
l'accueil à 12:09:37, observation 4208. Le besoin et la cause restent à vérifier.

Validation finale de cet incrément : **650 tests** passent dans chacun des deux
chemins prescrits, en 55,455 s / 55,451 s, sans warning ni test ignoré. Un test de
bout en bout réel sur collecteur simulé part d'un contrôle qui a omis un lien de
contact, ajoute seulement cette page, reçoit 404 et atteint sa cible avec zéro API ;
ce test valide l'orchestration, pas le rendement terrain. Le tableau et son lien
affichent les mêmes dix dossiers, vérifiés à 390 px sans débordement. La collecte
reste en cours ; la cible n'est pas annoncée atteinte.

## Pages introuvables en HTTP 200 : correction sur preuves réelles

L'audit du cache a identifié deux faux négatifs : la page contact de Belin
Constructions (observation 3062, 25 novembre à 10:43:17 UTC) et celle d'Halima
Instant Immobilier (1861, 24 novembre à 23:18:13). Toutes deux annoncent « Page non
trouvée » en HTTP 200, avec WordPress et lien publié prouvés. Le français n'était
pas entièrement reconnu ; pour Halima, le pied de page portait le texte visible
au-delà des 2 500 caractères admis pour les messages d'erreur courts.

`front-4` et `browser-analysis-5` ajoutent les seules formulations observées et
une exception étroite : sur une page longue, le titre et un vrai H1 visible doivent
tous deux annoncer une page introuvable, avec au moins une formulation explicite
non numérique. Deux références produit « 404 » ne suffisent pas. Les gardes de
collecte complète, citation, contenu caché et contexte éditorial restent appliqués ;
la limite générale des messages PHP, maintenance et exécution n'est pas augmentée.
La réanalyse conserve les dates et anciennes versions, sans nouveau GET ni navigateur.

Les **653 tests** passent dans les deux chemins prescrits (54,982 s / 55,004 s).
Après réanalyse et premiers contrôles supplémentaires, le compteur atteint **14/50** :
Belin et Halima rejoignent le rapport, ainsi que Transfos Mary (contact et catégories
produit en 404) et Bellon Surfboards (liens de signature relative `rerp.fr` en 404).
Chaque ensemble d'URL d'un même site ne compte qu'une fois. La seconde passe réelle
reste active, sur le même enfant après rechargement, sans remise à zéro de quota.

## Faux positif technique : protection d'e-mail

L'audit des URL encodées du Connecteur a prouvé qu'elles proviennent d'ancres
`class="sc_protected_email"`, accompagnées de la configuration
`sc_protected_emails_script-js-extra`. Les deux404 observées sont des faits conservés,
mais ne démontrent pas une page documentaire cassée ni le fonctionnement du clic
d'e-mail. Ce dossier sort donc du compteur.

`link_policy_assessments` conserve une évaluation explicite, incrémentale et
versionnée du cache (observation source, date, SHA, classe, ancre et configuration).
La préparation SQL ne retient que les réponses contenant la signature connue.
Le parseur commun exclut le token de classe exact ; les anciens liens et signaux
sont filtrés depuis les évaluations stockées, sans réanalyse sur lecture. Les tâches
de helper encore en attente sont sautées sans GET supplémentaire. Les URL longues
ordinaires restent admissibles ; aucun jeton n'est décodé ni endpoint AJAX appelé.
Les réponses et anciennes analyses ne sont pas supprimées, et aucune décision
humaine n'est créée.

La version des analyses sources inclut désormais celle de cette politique de liens.
L'application réelle a retiré les deux signaux du Connecteur avec le motif
`technical_helper_not_document`, en conservant les 99 appels et 0,0174 USD
décomptés. Avec les nouveaux contrôles entre-temps, le rapport atteint **24/50**,
soit 19 clients et cinq sites d'agences. Les **661 tests** passent depuis les deux
chemins prescrits (54,734 s / 55,214 s). La collecte continue.

## Diversification bornée par entreprises et associations

Après les premiers gains, plusieurs sous-lots d'URL publiées n'apportaient plus de
nouveau dossier. Un amendement expérimental ajoute vingt cellules distinctes
activité/ville, vérifiées absentes des recherches déjà soumises et validées par le
vrai garde du connecteur. Les premières concernent des compagnies de théâtre à
Lyon/Grenoble, des associations culturelles à Saint-Étienne/Chambéry et des artisans
dans de petites villes d'Auvergne-Rhône-Alpes. Ce sont des choix de configuration
pour comparer le rendement au canal portfolios, pas une stratégie commerciale
permanente ni une implantation ou un CMS inférés des mots-clés.

`amend_business_cells(store, id, cells, interleave_every=5)` admet au plus vingt
cellules cumulées. Le lot courant finit avant la première ; une recherche directe
suit ensuite cinq nouveaux enfants d'expansion. Sans backlog gratuit, les cellules
restantes peuvent avancer. Le canal entreprises existant garde dix cibles maximum,
trois pages, 100 GET et 600 secondes, SERP Standard profondeur dix. Ses nouveaux
WordPress passent par les contrôles normaux du même corpus. Aucune relation
d'agence ni source de croissance d'agence n'est fabriquée.

Le manifeste conserve les cellules, le prochain seuil et les vrais enfants avant
tout appel. Une requête exactement connue adopte son ancien lot et son plafond ;
une reprise ne la soumet pas à nouveau. Les gardes financiers et techniques globaux
restent transactionnels ; un blocage API n'empêche pas le travail gratuit disponible.
L'amendement réel a préservé lot courant, actions, durées, configurations et registre.

Premier appel réel : `compagnie de théâtre Lyon`, lot `9afab9752f62`, soumis et encore
en traitement Standard au premier contrôle. Le fournisseur répond ; ce délai n'est
pas présenté comme une panne. Décompte à ce point : **0,018 USD / 103 appels**,
contre 0,0174 USD / 99 avant soumission. Les **672 tests** passent dans les deux
chemins prescrits (56,773 s / 56,335 s), dont recherche directe → WordPress → contrôle
avec preuve, sans relation d'agence et sans activité inventée dans le test intégré.

Le rapport consolidé a atteint **29/50** avant les résultats de ce canal. Il produit
également `sites.csv`, une ligne par site canonique, tandis qu'`anomalies.csv` garde
une ligne par URL constatée. Les dossiers sont présentés en commençant par les
erreurs serveur/exécution, puis les contacts et rendez-vous, puis les autres URL ;
ce classement factuel n'est pas un score commercial. Les URL et leurs sources sont
cliquables, les détails datés et les anciennes observations restent conservés.

## Typologie et limites commerciales du compteur

Constat vérifié au point de 39 sites : 29 sites avec des URL reçues en HTTP404,
cinq avec une page déclarée introuvable sous HTTP200, cinq avec une réponse serveur
5xx. Trente dossiers n'ont alors qu'une seule URL distincte en anomalie repérée.
Le corpus est donc majoritairement constitué de pages ou liens à réparer ; ce
n'est pas une liste de 39 infections ou pannes globales démontrées.

Le rapport et `sites.csv` affichent la catégorie principale par site, les profils
secondaires et le nombre d'URL distinctes, sans changer les observations ou le
compteur global. Les catégories principales sont exclusives, avec priorité aux
erreurs serveur/exécution, puis HTTP404/410, puis erreurs déclarées en HTTP200.
Cela permet de séparer les petites maintenances de liens des cas demandant un
diagnostic de panne. La cause et le potentiel commercial ne sont pas déduits.
Les tests ciblés du rendu et de l'orchestration passent (54 tests), dont priorités,
totaux, déduplication des URL et conservation du JSON d'origine.

L'audit indépendant des 39 dossiers a confirmé 39 domaines distincts, WordPress
explicite, erreurs datées et au moins une preuve documentaire ordinaire par dossier.
Un déclencheur de lightbox a été identifié parmi les preuves d'Alliance du Froid,
mais un second bouton ordinaire « Voir tous nos fournisseurs » vers la même URL
justifie indépendamment ce dossier. Aucun fonctionnement JavaScript n'est affirmé.

## Répartition équitable de la seconde passe

L'audit opérationnel a mesuré 310 sélections de sites pour seulement 240 sites
canoniques distincts : certains catalogues avaient reçu jusqu'à 55 URL, alors que
295 sites sans extension conservaient 8 162 URL admissibles. L'ordre antérieur par
rang/URL favorisait ces grands catalogues dans les enfants suivants.

`canonical-coverage-1` choisit désormais d'abord les sites canoniques ayant le moins
d'URL déjà engagées pour le même propriétaire de passe, puis leur ancien rang local.
Tous les états comptent dans cette couverture : tâches en attente, limitées,
bloquées ou sautées ne rendent pas du quota. Le choix contact/service reste conservé
à l'intérieur d'un site ; les enfants déjà engagés, preuves et destinations sont
repris à l'identique. Ce choix technique local vise une couverture plus large,
sans modifier les critères d'anomalie.

Les **677 tests** passent dans les deux chemins prescrits (64,064 s / 65,065 s).
Le rapport enrichi est vérifié à 390 px sans débordement, et les lignes de `sites.csv`
correspondent aux dossiers JSON. La collecte réelle reste active au point de 40/50.

## Diagnostic PHP visible sur un parcours de commande

L'examen du cache a retrouvé un faux négatif sur My Little Warung, site 772 :
`/commande/`, observation 3728 reçue HTTP 200 le 25 novembre à 11:30:58 UTC.
L'accueil 3727 confirme WordPress séparément et publie le bouton « Commander ».
Deux avertissements PHP sont de vrais nœuds visibles, aux lignes PHP 141 et 219 ;
les localisateurs HTML sont `line:355:0/b` et `line:568:0/b`. Un avertissement dans
un attribut cassé, ligne PHP 54, ne sert pas de preuve. Le fonctionnement complet
de la commande n'est pas établi par ces messages.

`front-5` conserve le préfixe général de 160 caractères et la limite de page courte
de 2 500 caractères. Une exception exige deux diagnostics HTML natifs complets,
distincts par fichier/ligne, avec de vrais nœuds gras pour `Warning`, le chemin PHP
absolu et le numéro de ligne. Les citations, contenus cachés, contextes éditoriaux,
attributs et collectes incomplètes restent exclus. La structure nécessaire n'est
pas conservée dans les captures navigateur : leur analyseur n'est pas élargi.

Le rejeu en mémoire de seize réponses candidates n'ajoute que cette observation.
La revue indépendante confirme les deux preuves et l'absence de mutation de la
source. Les **681 tests** passent dans les deux chemins prescrits, en 59,257 s et
59,247 s. Les régressions couvrent aussi l'attribut réellement mal formé, les
diagnostics identiques, les citations et les limites de collecte.

Application réelle le 25 novembre à 15:48 UTC : **46/50**, dont 34 sites avec
HTTP 404, cinq avec une page introuvable sous HTTP 200, six avec HTTP 5xx et un
avec des avertissements PHP. Seul le site 772 est ajouté par cette nouvelle
analyse. Le rechargement reprend l'enfant `9a375dbd2a58`, sans modifier actions,
configuration ou registre : 138 appels, 0,021 USD engagés, plafond de 0,10 USD.
L'interface rechargée et les exports JSON/HTML/CSV exposent les mêmes 46 dossiers.
La collecte continue ; la cible de 50 n'est pas encore atteinte.

Parmi les nouveaux cas serveur, La Boucherie (site 167) présente un parcours
commercial plus substantiel : « Notre concept » aboutit à `/concept-franchise/`,
HTTP 500 et contenu interrompu par le message d'erreur critique WordPress.
Observations 6389/6393 du 25 novembre à 15:19:25/44 UTC ; la redirection 301 depuis
la variante sans barre finale est conservée. Les deux URL décrivent la même page,
pas deux pannes ni une indisponibilité démontrée de tout le site. Le corps reçu
n'est pas un blocage WAF/captcha. Ces éléments demandent un diagnostic de cause.

## Rendement observé des six premières recherches directes

La revue en lecture seule des découvertes 795–854 confirme 60 résultats organiques
enregistrés, dix par cellule ; mots-clés fournisseur et requêtes correspondent.
Aucun résultat n'est perdu entre l'API et `discoveries`.

| Cellule | URL admises / 10 | Cibles retenues (nouvelles) | WordPress détectés | URL candidates à sites propres |
| --- | ---: | ---: | ---: | ---: |
| Théâtre Lyon | 9 | 8 (6) | 3 | 4 |
| Théâtre Grenoble | 7 | 7 (6) | 4 | 4 |
| Association culturelle Saint-Étienne | 8 | 5 (4) | 0 | 0 |
| Association culturelle Chambéry | 7 | 5 (4) | 0 | 0 |
| Menuisier Bourgoin-Jallieu | 3 | 3 (2) | 0 | 0 |
| Ébéniste Annecy | 4 | 4 (2) | 1 | 0 |

Les six cellules coûtent 0,0036 USD confirmés et 39 appels, ajoutent 24 origines
nouvelles et aucun dossier strict. Sur 60 résultats, 52 sont des intermédiaires ou
contenus annexes : annuaires, guides, plateformes, presse, Wikipédia et emploi.
Trente de ces résultats passent néanmoins le sélecteur `business_candidate` :
faiblesse réelle de sélection, à corriger avant de généraliser ce canal. Les huit
WordPress comprennent cinq sites propres et trois intermédiaires, dont le guide
commercial Annecy-ville.fr ; son nom ne prouve pas une nature municipale.
Les huit ont un contrôle `path_check` terminé, sans gain strict attribué à tort.
Le Complexe reste seulement candidat à site propre : son accès a été refusé,
sans confirmation du contenu ni ajout au compteur WordPress détecté.

Lots vérifiés : `9afab9752f62`, `7c3d6345b166`, `45b643c08987`, `9ce3e5aab39e`,
`a3ff12171e8c`, `15b6276b285d`. Ce petit essai mesure ces cellules, pas la rentabilité
générale d'une activité. L'amélioration du ciblage est une recommandation ouverte ;
elle ne modifie ni les cellules déjà engagées ni le critère des 50 dossiers.

## Deux requêtes ciblées supplémentaires, priorité explicite

Après plusieurs lots sans nouvelle anomalie, l'audit limité à leurs 237 réponses
HTTP 200 n'a trouvé aucun titre/H1 introuvable ni diagnostic PHP/WordPress/BDD
visible pertinent manqué. Deux expressions fixes, `warning_wp` et `critical_en`,
testent donc un autre gisement avec exclusions de contenus de programmation.
Les trois expressions historiques restent strictement identiques.

La priorité explicite des recherches d'erreurs passe désormais après les WordPress
non contrôlés et avant les recherches d'entreprises/expansions. Sans place dans
les gardes financiers/appels ou après blocage API, le travail gratuit reste
possible. Un seul helper conserve le pointeur et l'adoption des enfants existants ;
les enfants terminés sont relus, sans exécution ni nouvelle soumission.

Le sélecteur `public-error-selection-2` conserve les découvertes exclues et leurs
motifs, tout en refusant chemins techniques WordPress, logs et fichiers non HTML,
y compris avant promotion après redirection. Les routes `/index.php` et HTML
publiques restent admises. Le connecteur garde son ajout existant « France » au
mot-clé effectif : biais de recherche conservé pour cet essai, jamais une preuve
d'implantation. Aucun changement Live, de fournisseur ou de budget financier.

Les **690 tests** passent dans les deux chemins prescrits (57,999 s / 57,998 s),
avec revue indépendante des plafonds, reprises et exclusions. L'amendement réel
ajoute les deux clés de façon idempotente à `a556a4cc81aa`, dont le drapeau de
priorité était déjà actif. Anciennes configurations de lots et registre sont
inchangés par empreinte ; enfant `e68713b01e74`, actions et durées sont conservés.
Décompte avant essai : 145 appels, 0,0216 USD engagés, 46 dossiers. La septième
recherche d'entreprises, Vienne, a atteint ses 600 secondes sans résultat prêt ;
les réponses de disponibilité reçues et la soumission restent stockées, sans
répétition ni déclaration de panne API. La chasse reprend le même enfant.

## Requête littérale et retour au canal agences

Les deux sondes supplémentaires n'ont pas ajouté de dossier strict : résultats
surtout éditoriaux/support pour `warning_wp`, offre de réparation pour `critical_en`.
La clé distincte `undefined_key_wp` emploie ensuite `"Undefined array key" "wp-content"`
avec l'option booléenne `append_city=False`. Pays/langue API restent France/fr ;
les cinq anciennes expressions et leurs mots-clés effectifs restent inchangés.
Prévalidation et envoi passent la même option ; le garde interdisant les opérateurs
tarifés, dont `:`, n'est pas assoupli. Les **696 tests** passent dans les deux chemins
(65,415 s / 64,721 s). Cet essai n'ajoute pas non plus de dossier strict.

Le checkpoint suivant atteint **47/50** grâce à une nouvelle URL 404 de présentation
d'Aventure Coaching, `/des-exemples-2/`, observation 7182 du 25 novembre à 16:59:28 UTC.
Le lien « exemples » est publié sur « Pourquoi ce site », observation 4230 ; la
preuve WordPress est indépendante, observation 4101. L'audit confirme le dossier,
pas une panne globale. Les 47 domaines sont distincts.

Un défaut d'ordre du plan retenait encore douze villes d'agences et un tour de
croissance derrière 54 sous-lots d'expansion de sites déjà contrôlés. Le choix
local explicite `prioritize_agency_sources` remet après les contrôles WP et erreurs
prioritaires les seuls tours existants, puis les villes déjà prévues, avant
entreprises/expansions. Aucune ville, famille, durée, limite ou tour supplémentaire
n'est attribué ; les configurations des anciens lots restent identiques.
Sans crédit/appels/API disponibles, la croissance et les expansions gratuites
restent possibles. L'adoption des campagnes connues conserve leurs anciens plafonds.

Les **702 tests** passent dans les deux chemins (59,162 s / 59,207 s), avec revue
indépendante. Amendement réel idempotent : même enfant `ab7a17141ce5`, douze villes,
un tour existant, actions/durées/cadence et registre conservés. Avant reprise :
169 appels, 0,024 USD engagés ; la cible de 50 reste active.

## Probables : pas d'assouplissement pour atteindre le compteur

L'audit en lecture seule de quinze probables confirme que Théâtre de Bulle (225)
possède plusieurs composants d'un même template d'erreur WordPress, sans preuve
locale indépendante supplémentaire ; ce site reste probable. PrépaVidal (906)
présente une 404 générique sans marqueur CMS : il n'est pas WordPress probable.
Leurs états ne sont pas reclassés pour atteindre le nombre demandé.

Une omission future défendable est documentée sur des pages sans anomalie directe :
Centre Breton Habitat (site 123, observation 354), piscines-kit.ch (447, 1047) et
Voice of Emirates (1118, 7075). Des scripts `type="litespeed/javascript"` déclarent
de vraies URL locales `/wp-includes/` dans `data-src`, hors citation ; une famille
locale `/wp-content/` est déjà reconnue. `technology-2` ne lit que `script.src`.
Corriger cette extraction est une prochaine amélioration technique à tester,
sans transformer d'autres classes `wp-*` ou métas de plugins en preuves fortes.
Aucun ajout au compteur ni changement de CMS n'est fait pendant cet audit.

## Ciblage des portfolios et échantillon des nouveaux sites

Le groupe Tours/Rouen/Brest était déjà engagé au moment d'un checkpoint ; ses
trois soumissions connues restent inchangées et ne sont pas répétées. Le prochain
groupe alors non lancé, Nice/Orléans/Limoges, est préparé comme campagne existante
`803634c19fad`, avec les trois requêtes `"nos réalisations" "WordPress" "agence" VILLE`.
La reprise l'adopte par son périmètre, avec les mêmes quotas, avant toute collecte.
Les nouveaux termes sont des données de recherche, pas une nouvelle ville ni une
preuve d'implantation. L'amendement, son ID et les requêtes sont persistés.

L'échantillon des **futures** campagnes de contrôle passe de trois à cinq pages,
dans la borne déjà acceptée par le code ; les sous-lots et campagnes déjà engagés
gardent leurs trois pages, GET, durée, tentatives et preuves d'origine. Ce choix
local augmente la couverture des prestations et menus après accueil/contact,
sans modifier le critère d'anomalie, le plafond financier ni le nombre maximal
de sites/sous-lots. Les configurations et lignes API anciennes sont comparées
avant/après l'amendement et restent identiques.

## Une seule sonde à opérateur majoré, bornée à 0,003 USD

La requête littérale simple avait dix résultats : neuf tutoriels, forums ou
plateformes exclus, et un candidat probablement éditorial non observé après
refus robots. Aucun faux négatif front n'est établi sur ce lot. Les documents
officiels divergent sur le coût de `-site:` ; ce filtre négatif n'est donc pas
retenu pour cette sonde. Le [coefficient tarifaire des opérateurs](https://dataforseo.com/help-center/serp-api-cost-explained)
et la [page tarifaire](https://dataforseo.com/pricing/google-serp/google-organic-serp-api)
conduisent à réserver prudemment cinq fois le prix normal pour **un seul** opérateur.

Le preset `undefined_key_fr` accepte exclusivement
`"Undefined array key" "wp-content" site:.fr`, sans ajout de ville, en Standard.
Les variantes, cumuls et autres `:` restent refusés. Le suffixe `.fr` est un
filtre de recherche, pas une preuve d'adresse française. Prévalidation et envoi
partagent le preset ; le POST réserve 3 000 microusd avant réseau et sa réponse
reste sous ce plafond. La récupération vérifie le coût original et le keyword
observable, tout en facturant zéro dans le registre pour éviter un double compte.
Les six anciennes expressions gardent leurs arguments et plafond de 600 microusd.
La chasse contrôle les 3 000 microusd nécessaires à cette prochaine clé avant
de lui donner priorité ; sinon le travail gratuit peut continuer.

Les **709 tests** passent depuis les deux chemins prescrits (69,353 s / 69,291 s),
avec revue indépendante des plafonds et reprises. Ajout réel idempotent sous
verrou au même plan : ancien enfant `680404e30beb`, configurations, files, actions,
timers et registre conservés ; 208 appels et 0,0294 USD engagés avant la sonde.
Le coût global autorisé reste 0,10 USD. Les résultats de ce nouvel essai restent
à mesurer ; les 47 dossiers et le seuil WordPress ne sont pas requalifiés.

## Bilan final du 25 novembre : objectif de 50 atteint

**Constat exécuté :** la chasse `a556a4cc81aa` s'arrête automatiquement en
`target_reached` le 25 novembre 2026 à **18:52:39 UTC**. Le dernier sous-lot de
contrôle a apporté KingHome Conciergerie ; aucun nouvel appel ni nouveau lot de
collecte n'est lancé après cet arrêt. Les enfants restant au plan sont conservés,
sans recréer leurs quotas. L'API répondait : la cause de l'arrêt est l'objectif,
pas une panne fournisseur ou une limite locale.

L'export consolidé contient **50 identités canoniques WordPress**, avec preuves CMS
indépendantes et observations datées : 45 dossiers du corpus et cinq sites
d'agences, sans recouvrement. Les catégories principales exclusives sont :

| Constat public | Sites distincts | URL signalées |
| --- | ---: | ---: |
| HTTP 404 | 35 | 49 |
| Page introuvable déclarée sous HTTP 200 | 5 | 5 |
| HTTP 5xx | 7 | 12 |
| Avertissements PHP visibles | 3 | 5 |
| **Total** | **50** | **71** |

**40/50 dossiers concernent donc des pages manquantes.** Dans l'ensemble du
rapport, **38/50 sites n'ont qu'une URL signalée** ; les autres en ont deux à cinq.
Le nombre d'URL ne mesure pas des pannes indépendantes : La Boucherie conserve
notamment deux variantes reliées par redirection d'une même page. Aucune de ces
mesures n'établit que tout un site est hors service, qu'il est compromis ou qu'un
nettoyage est nécessaire. Pour une revue de réparation, les dix dossiers
serveur/exécution sont présentés en premier, avec leur portée et leurs limites.

### Deux dossiers PHP supplémentaires et précision de `front-6`

La sonde française `827400efb6fa` a effectivement coûté **0,003 USD**, avec
réservation avant POST et récupération à coût nul, sans double compte. Elle a
notamment découvert HEC-Management (1303) et CHS Savoie (1305).

HEC-Management expose des avertissements PHP natifs, également observés sur
plusieurs pages. L'article de casino est incohérent avec la présentation du site
de formation ; l'origine de ce contenu reste inconnue. Le nom ne prouve aucun
lien avec HEC Paris et aucun piratage n'est conclu. La note locale attribuée à
Codex conserve ces limites sans créer de revue du propriétaire.

Le document public CHS Savoie
`/?structures=centre-daccueil-therapeutique-specifique-a-lautisme` expose quatre
avertissements natifs, avec deux lignes PHP distinctes (12 et 13). `front-6`
corrige leur omission dans un `<article>` placé dans le contenu principal, en
utilisant un flux dédié aux preuves PHP structurées. Les citations, tutoriels,
Q&A et schémas éditoriaux restent exclus ; limites de parse complet, visibilité,
taille et corroboration restent actives. Aucun lien interne vers cette URL exacte
n'a été établi dans les pages reçues ; il n'est pas inventé dans la provenance.
Les **714 tests** passent dans les deux chemins prescrits (109,360 s / 109,083 s),
avec revue indépendante. La réanalyse du cache n'a fait aucun accès réseau et
conserve les dates et empreintes originales.

### Cinquantième dossier : une variante de lien mobile en HTTP 500

KingHome (1340) publie « Estimer mes revenus » avec
`https://kinghome-conciergerie.com/contact#estimation` dans sa barre mobile.
L'URL sans barre finale reçoit un **HTTP 500 direct** avec message WordPress
critique, observation **8525 du 25 novembre à 18:51:19 UTC**. Pas de redirection,
de challenge WAF ni de refus robots dans cette réponse. Les observations sources
8493, 8524, 8526 et 8527 conservent cette ancre exacte avec date et SHA vérifiés.
WordPress est indépendamment détecté sur l'accueil (8399).

La variante `/contact/`, utilisée par les liens desktop, répond **HTTP 200**
(8524, 18:51:16 UTC). Le dossier concerne donc le lien sans barre finale publié,
pas toute la page contact. Un seul constat 500 : persistance, cause et interaction
JavaScript non vérifiées. L'audit indépendant confirme les dates, SHA, provenance,
déduplication et absence d'exclusion humaine ; une note Codex explicite la portée.

### Budget, consultation et limites restantes

Le registre global conserve **225 appels**, **0,0296 USD confirmés** et
**0,0046 USD réservés historiquement sans coût confirmé**, soit **0,0342 USD
décomptés sur 0,10 USD**. Aucune réservation nouvelle n'est en cours. Les anciennes
lignes échouées, leurs réserves et les configurations des lots restent conservées.
La vérification SQLite `quick_check` réussit et les clés étrangères sont cohérentes.

Le [rapport local](http://127.0.0.1:8766/reports/anomalies) et le tableau conservent
les preuves. `data/exports/anomalies/sites.csv` a une ligne par site (50),
`anomalies.csv` une ligne par URL (71) ; le JSON conserve les observations et
provenances détaillées. Les données restent locales et ignorées par Git.

Une omission réelle reste documentée pour un futur incrément : LeThiers (1310),
`/livre/`, observations 8124/8140, affiche 77 avertissements natifs sur une page
longue, dont deux lignes PHP distinctes 57/58. Le plafond actuel de page courte
écarte ce cas. Les liens « Le livre » et « Lecture en ligne » sont publiés sur
l'accueil 8169 ; le site se présente comme celui de la confrérie, non marchand.
Une correction étroite expérimentale est sauvegardée localement dans
`data/jobs/front7-deferred.patch`, **sans être appliquée ni intégrée au compteur**.
Elle exige une revue et une validation avant tout futur usage. Le rendu de pages,
la persistance des défauts et la valeur commerciale des dossiers restent à vérifier
humainement ; le seuil de 50 ne démontre pas une rentabilité.
