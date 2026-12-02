# Analyse du corpus et prospection publique ciblée — 26 novembre 2026

**Demande utilisateur :** analyser le corpus, poursuivre un scraping intelligent
des sites WordPress et tester d'autres régions et secteurs pour rechercher des
besoins de dépannage. L'objectif historique de 50 dossiers a déjà été atteint ;
il ne termine pas cette nouvelle passe.

**Situation de départ historique :** 1 620 fiches, 802 candidats WordPress détectés,
20 probables et 275 appels API / 0,0414 USD décomptés. Ces chiffres précèdent le
nettoyage des sources ci-dessous. Le plafond global reste **0,10 USD**, réserves
historiques incluses. Aucun achat, formulaire soumis, contact commercial ou audit
actif de sécurité n'est inclus.

## Parcours retenu

Le plan local reprenable `research:20261126-public-repairs` et sa configuration
opérationnelle `data/jobs/research-driver-20261126.py` réutilisent les modules du
projet ; les données, secrets et configuration datée restent ignorés par Git.

1. Recalculer les analyses manquantes du cache avec leurs versions, sans changer
   les dates de collecte ni appeler le fournisseur.
2. Recontrôler les dossiers publics techniques connus, puis les 139 WordPress
   initialement admissibles encore sans contrôle de liens, après tri des sources.
   Les nouveaux WordPress obtenus par qualification du cache sont ajoutés séparément.
3. Observer les 94 références candidates non visitées, liées à des réalisations
   Digiflow publiées ; les 76 autres références non observées sont ambiguës et ne
   sont pas transformées automatiquement en cibles clients.
4. Tester les recherches régionales et sectorielles ci-dessous. Après chaque
   incrément, les nouveaux WordPress détectés reçoivent à leur tour des contrôles
   de parcours publics, indépendamment de leur canal de découverte.

Les parcours utilisent seulement des URL déjà observées ou réellement publiées :
contact, devis, prestations, réservations et commandes publiques. Les pages privées,
administratives, paniers et paiements sont exclus du contrôleur existant. Aucun
formulaire n'est soumis et un HTTP 200 ne certifie pas qu'un formulaire fonctionne.
Les variantes d'URL, refus, pages partielles et limites de couverture sont conservés.

## Nouvelles recherches, choix locaux réversibles

Quatre groupes d'agences inédits : Amiens/Arras/Dunkerque ;
Besançon/Belfort/Mulhouse ; Lorient/Quimper/Vannes ; Albi/Montauban/Perpignan.
Chaque groupe est suivi d'un approfondissement de ses références. Le propre CMS
de l'agence ne décide pas du CMS de ses clients.

Six cellules d'entreprises : pension canine Amiens et Arras ; camping Quimper et
Vannes ; traiteur Albi et Montauban. Le suffixe de recherche `site officiel` est
un essai de ciblage, jamais une preuve d'identité ou de propriété. Le secteur
analysé reste le véritable métier, sans ce suffixe. Requête et implantation
observée restent distinctes. Les coûts nominaux des 18 nouvelles recherches
Standard totalisent **0,0108 USD**, soit un global projeté de 0,0522 USD si les
18 soumissions réussissent au coût constaté ; ce n'est pas un nouveau budget.

Les anciens presets d'erreurs ne sont pas repayés : les six expressions simples
ont surtout fourni du support ou des tutoriels. La sonde `.fr` majorée a fourni
les observations PHP pertinentes déjà conservées et réanalysables gratuitement.
Les extensions suivantes seront choisies selon les WordPress effectivement
détectés, les observations utiles et le bruit des sources, dans le plafond global.

## Corrections de qualité nécessaires avant la collecte

- `references-15` retire une conférence WordPress.tv citée dans un projet GLOBALIS
  et les liens du bloc local « Nos ressources utiles » de Codeur. Ce sont des
  ressources, pas les sites clients de ces réalisations. Les URL exactes, anciennes
  claims et revues restent conservées ; des exemples corporate voisins sont testés.
- `business-selection-4` réduit de 38 à 9 les candidats automatiques d'un ancien
  échantillon de 60 résultats : les huit sites propres et un cas ambigu restent
  présents. Les 29 sorties sont des annuaires, plateformes ou contenus éditoriaux.
  Une acceptation humaine reste consultable, avec le classement automatique
  distinct et sans devenir une qualification automatique. Un rejet n'est jamais
  converti en acceptation. La revue entreprise porte activité/ville et ne devient
  pas une exclusion universelle du site dans les autres canaux.
- `front-7` admet sur une page longue seulement deux diagnostics PHP natifs
  structurés, distincts par fichier et ligne. Les bornes 32 000 caractères,
  collecte complète et protections citations/Q&A restent actives ; les messages
  génériques restent limités aux pages courtes. Le livre LeThiers est un faux
  négatif corrigé ; Paul-B tronqué reste inconnu. Un avertissement répété sur la
  même ligne ne devient pas deux preuves.
- `technology-3` reconnaît seulement les ressources différées déclarées par un
  script explicitement LiteSpeed. `src` est prioritaire ; une déclaration locale
  `data-src` n'est pas une exécution JavaScript démontrée. Le critère de deux
  familles WordPress ne change pas. Trois omissions ont été confirmées sur cache,
  dates et SHA inchangés ; les images d'un blog et configurations JS ne deviennent
  pas automatiquement la technologie de toute la façade.

## Exécution et garanties

`candidate_collection` fige les preuves avant toute visite : site, claim, agence,
URL exacte, source, date, SHA et tâche parent. Les groupes de dix ont chacun
200 GET, 600 secondes et 20 secondes par tâche au maximum. Un refus humain ou une
exclusion de la référence est revérifié entre deux tâches. Les alias permanents
prouvés sont dédupliqués ; aucune relation commerciale n'est inventée par une visite.

L'orchestration reprend aussi les références candidates vérifiables laissées sans
visite par les quotas des portfolios. Chaque sélection est figée dans le même
type de manifeste, au plus 500 sites par sélection et dix par enfant. Les refus,
preuves incomplètes, références ambiguës et sites déjà observés ou engagés restent
hors de cette reprise. Les nouveaux WordPress sont contrôlés avant le prochain
groupe de candidats ; les sources et budgets des enfants antérieurs sont conservés.

```bash
python3 -m wp_public_triage.candidate_collection --site-ids ID1 ID2 --create-only
python3 -m wp_public_triage.candidate_collection --resume IDENTIFIANT
python3 -m wp_public_triage.candidate_collection --resume IDENTIFIANT --report
```

`corpus_expansion` accepte les étapes `search`, `grow` et `business`. Un checkpoint
`--stop-after-steps 1` permet d'intercaler les contrôles sans renouveler les quotas
ou soumettre deux fois une recherche. Chaque enfant est rattaché transactionnellement
avant réseau. Les enfants bornés restent terminaux ; une API indisponible, un
résultat Standard en attente et une limite locale sont trois situations distinctes.

Les **868 tests** passent dans les deux chemins prescrits (95,779 s / 95,732 s),
avec revues indépendantes des nouveaux modules et tests de la file des nouveaux
WordPress. Cette validation démontre les garde-fous logiciels ; les résultats
terrain et la valeur commerciale restent mesurés pendant l'exécution réelle.

Les observations et rapports sont disponibles dans le tableau local et les exports.
Un besoin de réparation reste à confirmer humainement ; ni une page 404, ni un
avertissement PHP ou un écart de contenu ne prouve un piratage.

**Reprise du 26 novembre à 21:10 UTC :** le processus avait continué pendant
l'interruption de la conversation ; aucun deuxième collecteur n'a été lancé.
L'inventaire strict compte alors **55 sites / 77 URL**, dont trois nouveaux sites
par rapport aux 52 précédents. L'audit des 17 observations associées reproduit les
empreintes originales depuis les corps conservés. Sellerie Marti publie un CTA
d'atelier vers `/prestations/` en 404, avec contact/devis et autre page prestations
en 200 ; le Salon Agricole publie un bouton adjacent à l'édition de mars 2027
vers une URL `salon-tarbes-2025` en 404. Flipped Health a un lien de mentions
légales vide dans le consentement, sans libellé accessible observé : sa portée
utilisateur reste faible ou incertaine, sans test du formulaire.

L'export de 21:12:12 UTC contient **2 213 fiches, 1 020 candidats WordPress
détectés**, soit 1 017 groupes canoniques et 218 nouvelles fiches WordPress
canoniques par rapport à l'instantané de 15:38. Ces chiffres précèdent la
correction des deux fiches touristiques ci-dessous ; ce sont des instantanés
intermédiaires, pas le résultat final des vagues restantes. Le registre comporte
466 appels / 0,0996 USD, dont une ancienne erreur de cadence déjà documentée,
aucun appel actif à 21:13. Les 275 anciens appels, 213 anciennes configurations
et cinq notes restent inchangés ; aucune erreur de clé étrangère n'est relevée.

`business-selection-6` corrige deux résultats Vannes : les éditions `.es` et `.nl`
de golfedumorbihan publient des fiches de campings sous `/fiche/`. Leur CMS est
celui de l'éditeur touristique ; son nom et l'activité du camping ne forment pas
une entreprise automatiquement qualifiée. L'exclusion vise seulement ces hôtes
exacts et cette route observée, avec et sans `www`, sans extension aux autres
sous-domaines, TLD ou pages. La vue réelle en lecture seule les reclasse sans
effacer les observations, preuves CMS ou décisions humaines ; elle ne fabrique
aucun site de camping de remplacement.

Le rechargement propre de 21:17 UTC reprend les mêmes enfants et quotas après
les 868 tests verts ; aucun POST n'est refait. Les exports suivants utilisent
la sélection corrigée. L'ancien résultat 218 ci-dessus reste daté d'avant cette
correction, sans réécrire rétroactivement l'instantané.

**Instantané corrigé de 21:17:48 UTC :** 2 211 fiches, 1 022 candidats WordPress
détectés, soit 1 019 groupes canoniques ; **220 nouvelles fiches WordPress
canoniques** et six fiches connues nouvellement détectées dans l'état courant.
Les dernières visites ont aussi qualifié quatre fiches pendant l'intervalle ;
la correction des deux profils explique le retrait de deux fiches du corpus.
La comparaison porte sur les CMS courants de deux instantanés, sans dater la
première preuve historique. Le CSV opérationnel est
`data/exports/research-20261126-live/wordpress-nouvelles-fiches.csv` ; les sources,
dates et anciennes observations restent accessibles. Les 55 dossiers stricts
restent distincts de ces nouveaux sites. Les autres vagues continuent.

Le job opérationnel prévoit aussi un export complet automatique après toutes
ses étapes, vers `data/exports/research-20261126-final/`, avec CSV des nouvelles
fiches et des fiches connues requalifiées. Les rapports d'anomalies et de revue
restent republiés aux checkpoints ; cet export final n'est annoncé disponible
qu'après son exécution effective.

## Vérifications prioritaires

Le rapport local `/reports/repairs` présente les mêmes dossiers stricts, dans un
ordre de revue : erreur serveur ou d'exécution ; contact/devis/réservation/commande
ou prestation manquante ; autres pages manquantes. Les URL et libellés publiés
servent à décrire le contexte d'une page, jamais à affirmer qu'une transaction
ou un formulaire est bloqué. Les rôles d'agence et client restent distincts.

`repair_reporting` ajoute une présentation sans modifier les faits sources,
conserve le JSON complet, exporte une ligne CSV par site canonique et un second
CSV par observation. Le HTML n'exécute aucun script ou contenu collecté. Les
dates, preuves WordPress, sources des liens et variantes d'URL restent accessibles.

```bash
python3 -m wp_public_triage.repair_reporting --db data/triage.sqlite3
python3 -m wp_public_triage.repair_reporting --input data/exports/anomalies/anomalies.json --output data/exports/repairs-snapshot
```

La première commande utilise une transaction SQLite en lecture seule et peut
extraire un contexte de maintenance déclaré. Une réponse 503 n'est dépriorisée
que si son corps conservé, sa date, son URL et son SHA concordent avec le constat,
et si un message de maintenance visible est établi hors citation/tutoriel. Tous
les signaux du site doivent correspondre ; une autre erreur conserve sa priorité.
`Retry-After` non capturé reste inconnu. La durée et le caractère prévu ne sont pas
déduits. L'import JSON seul n'ouvre pas la base et n'invente pas ce contexte.

**Constats réels intermédiaires :** Le Regardeur publie un bouton de réservation,
un contact et trois liens de chambres conduisant à quatre URL 404 ; Château
Martinay publie un lien de renseignements/devis 404 avec une page contact 200.
Connect Elec distingue un lien de pied de page destiné au mobile 404 et une page
contact 200. Corral déclare une maintenance sous HTTP 503 et reste à recontrôler.
LeThiers expose toujours les avertissements PHP de son lecteur. Ces constats
ne mesurent ni l'impact commercial ni l'exhaustivité des parcours. Théâtre de
Bulle répond maintenant 200 sur les cinq URL recontrôlées : l'ancien 500 reste
historique et ne doit pas être présenté comme une panne actuellement reproduite.

**Recontrôle réel de Corral :** un seul GET différé de plus d'une heure reçoit
HTTP 200 le 26 novembre à 17:55:06 UTC (observation 10456, SHA original conservé).
Le constat 503 de 16:54:54 reste archivé ; Corral sort du rapport d'anomalies
actuelles, qui passe de 53 à 52 dossiers au checkpoint 17:55:24. Cette réponse
200 ne certifie pas les interactions ou l'ensemble du site.

## Réduction de l'attente Standard

Le pré-envoi borné `submit_plan_searches` de `corpus_expansion` réutilise
`submit_standard_queries` et le registre partagé. Il prépare les seuls enfants
`search` et `business` du plan, valide leurs vrais payloads avant réseau et ne
lance ni polling, ni récupération, ni collecte de pages. Le parcours normal lit
ensuite les mêmes tâches fournisseur, sans nouvelle soumission payante. Le temps
de pré-envoi est imputé aux enfants existants ; leurs plafonds ne sont pas relevés.
Une soumission incertaine empêche tout nouveau pré-envoi automatique. La garde
conserve aussi une marge d'appels pour récupérer les tâches déjà payées.

Les bornes couvrent un lot entier : tous ses POST restants et les lectures sont
vérifiés avant paiement ; aucun préfixe payant n'est créé si la borne de soumissions
ou le budget est insuffisant. Un lot déjà partiellement engagé par une interruption
passe avant un nouvel engagement. La cadence User Data est contrôlée sur 60 secondes
avant toute nouvelle réservation ; un compte en cache ne consomme aucun nouvel
appel. Le [constat 40202 et son amendement gratuit précis](DISCOVERY_SOURCES.md)
restent distincts d'une panne API ou d'une répétition de POST.

Ce choix local permet de faire traiter les recherches pendant les contrôles
publics. Il ne crée pas de travailleur parallèle ni de second écrivain SQLite ;
le verrou normal du collecteur reste requis. Les tests de reprise démontrent le
protocole logiciel ; le gain de temps terrain est mesuré séparément.

## Résultats intermédiaires et choix de continuation

La première famille Amiens/Arras/Dunkerque et son approfondissement gratuit ont
apporté **34 nouveaux sites WordPress canoniques** : 18 par la recherche, 16 par
la croissance, pour 0,0018 USD d'API. Leurs preuves clientes sont datées du 26
novembre ; les anciennes observations réutilisées conservent leur date. Les
nouvelles références viennent de deux sources seulement, Alexeo (31) et Snazzy
(3). Les 17 groupes d'activité de travail étayés par leurs contextes ne sont
pas des implantations déduites des villes recherchées.

Les deux premières cellules par métier montrent un rendement plus faible :
quatre sites propres étayés, un WordPress (Canima, implantation déclarée en Savoie),
aucun camping WordPress prouvé. Les profils d'annuaires restent distincts de
l'entreprise et de son propre site. `business-selection-5` retire cinq routes
de catalogue prouvées de cette sélection automatique sans effacer leurs données.
`agency-selection-3` évite aussi les routes démontrées de Codeur, Les Bons
Freelances et JeSuisNumerique ; une revue acceptée ne protège que sa relation et
ses URL précises, sans autoriser de nouveaux projets. Les imports explicites et
les autres provenances admissibles restent distincts.

Les trois sondes PHP supplémentaires Standard ordinaires ont coûté 0,0018 USD,
pour **zéro nouveau cas de dépannage**. Les 30 résultats donnent surtout aide,
forums et errata ; aucun incident PHP/5xx n'est constaté. France/fr décrit le
ciblage demandé, sans prouver une implantation. Cette piste n'est pas prolongée.

Les corrections `references-16/17/18` écartent aussi les citations locales
Yoast/critères d'un label, les badges de mesure EcoIndex/WebsiteCarbon et les
liens de navigation Waze. Les sites clients réellement publiés restent conservés.
La réanalyse réelle ajoute des appréciations automatiques, sans GET ni changement
des bruts, dates, anciens appels, configurations ou décisions humaines.

**Choix local de continuation :** privilégier les agences et leurs références
encore non visitées. Six vagues supplémentaires finies A–F regroupent 76 recherches
d'agences, en complément des 12 initiales, six cellules métier et trois sondes.
Les 97 nouvelles soumissions normales à 600 microUSD portent le registre
conservateur à **0,0996 USD** le 26 novembre à 19:08 UTC ; 0,0004 USD restent,
insuffisants pour une autre recherche. Les réponses déjà payées sont ensuite
récupérées, dédupliquées, qualifiées et contrôlées dans les mêmes bornes. Le
fournisseur répond ; ce plafond financier n'est pas présenté comme une panne API.
La qualification de ces vagues reste en cours, sans jalon final annoncé ici.

## Pilote réel : site officiel publié dans une fiche

`public_business_links` réutilise les pages déjà collectées, avec un manifeste
idempotent source/URL exacte/date/SHA/contexte d'activité et ville. Une désignation
visible de site ne prouve pas sa propriété juridique ; le CMS et l'identité de
destination sont observés séparément. Aucun fournisseur ni faux appel API n'est
créé. Les enfants métier gardent leur configuration et leurs limites ; une
recherche Standard n'adopte jamais cet import comme une ancienne recherche payée.

Le pilote fige **trois sources, trois destinations, un saut externe, 30 GET et
120 secondes au total**. Les qualifications internes sont bornées, les liens
`nofollow`/cachés/ambigus sont exclus. Les derniers rejets humains applicables
au profil source et au site cible sont relus avant et pendant les requêtes,
y compris après la cadence locale. Les alias servent à la déduplication et au
respect des refus ; ils n'autorisent aucun passage HTTPS vers HTTP. Une preuve
expirée reste consultable comme historique et n'autorise aucun nouveau GET.

```bash
python3 -m wp_public_triage.public_business_links --db data/triage.sqlite3 --sources 10122 10723 10727 --create-only
python3 -m wp_public_triage.public_business_links --db data/triage.sqlite3 --resume IDENTIFIANT
```

**Exécution réelle du 26 novembre, 19:02 UTC :** les deux enfants terminent en
12,43 secondes actives, huit tentatives GET, **zéro appel API**. Flaveurs du Sud
répond 200 sur l'entrée et le contact, avec preuve WordPress indépendante. Le
site publié de Zoizo répond 404 sans CMS établi : il reste hors compteur WP.
Le camping répond 200 sans marqueur CMS suffisant ; cela ne démontre pas un
CMS autre que WordPress. Aucun formulaire n'a été soumis ; identité, implantation
et fonctionnement complet ne sont pas certifiés par ces réponses.

## Continuation du 29 novembre

**Demande utilisateur :** continuer à creuser et enrichir, avec les limites de
consommation désormais configurées directement dans le compte du scraper.
Le processus n'était plus actif ; l'état SQLite `running` du 26 novembre ne
constituait pas une preuve d'exécution. La reprise conserve les mêmes enfants,
leurs observations, tentatives et temps déjà imputés. Un ancien enfant arrêté
brutalement peut atteindre sa borne de temps à la récupération : ce n'est pas
une panne du fournisseur et son quota n'est pas remis à zéro.

**Point de départ vérifié à 13:24 UTC :** 2 378 fiches, 1 130 candidats WordPress
détectés, soit 1 127 groupes canoniques. Par rapport à l'instantané du 26 novembre
à 15:38 : 328 nouveaux sites WordPress canoniques, six fiches existantes avec une
nouvelle détection courante et six sorties de la sélection courante. Ce sont des
comparaisons d'instantanés ; elles ne datent pas une première utilisation du CMS.

**Instruction financière appliquée :** le contrôle gratuit de compte 475 reçoit
`cost_limits.day.total = 0.2`. Le mode `provider_account` est activé explicitement
avec motif propriétaire, date, identifiant de contrôle et SHA du résultat expurgé.
Une réponse de compte seule n'active jamais ce mode. `Store.api_budget_status`
vérifie la concordance de cette preuve ; `check_api_cost` et le pré-envoi Standard
utilisent ce mode sans modifier les anciens lots. Le fournisseur reste responsable
du cumul, du fuseau horaire et du refus de quota du compte ; on ne calcule pas
un faux reliquat quotidien depuis le seul registre local. Les coûts estimés et
retournés, soumissions incertaines, refus et bornes d'appels restent conservés.
Une base sans amendement garde le plafond global historique de 0,10 USD.

La [documentation User Data](https://docs.dataforseo.com/v3/appendix/user_data/)
décrit les limites financières du compte par période. Aucun réglage du compte,
paiement ou renouvellement n'a été effectué. Les **874 tests** passent dans les
deux chemins prescrits (101,762 s / 102,346 s), dont six nouvelles régressions :
activation explicite, preuve absente/invalide, intégrité après réouverture,
pré-envoi complet au-delà de l'ancien plafond, refus sans répétition de POST et
conservation des bornes techniques. Le registre conservateur passe à 0,1014 USD,
dont 0,0046 de réserves historiques ; ce cumul n'est pas la dépense quotidienne
de tout le compte et n'est pas remis à zéro.

**Récupération réellement terminée à 13:38 UTC :** 55 recherches régionales dans
19 lots fournissent 523 résultats bruts. Le job opérationnel réutilise le lecteur
Standard du projet, valide que toutes les requêtes sont déjà payées et conserve
les mêmes identifiants fournisseur ; 74 appels de lecture, zéro coût ajouté,
zéro GET de site. Les temps de lecture sont imputés aux enfants existants. Le
contrôle était utile car [Tasks Ready](https://docs.dataforseo.com/v3/serp/google/organic/tasks_ready/)
ne liste que les tâches non récupérées des trois derniers jours. Les trois tâches
nouvelles Antibes/Cannes/Grasse sont distinctes ; une ancienne tâche Vienne hors
de cette campagne reste non récupérée dans son lot déjà borné, sans quota réalloué.
Les résultats moteurs ne sont ni des clients dédupliqués, ni des preuves WordPress.
La disparition de cette liste ne signifie pas disparition immédiate du résultat :
le [GET par identifiant](https://docs.dataforseo.com/v3/serp/google/organic/task_get/advanced/)
reste documenté pendant 30 jours. Ce recours direct n'a pas été exécuté pour le
lot Vienne déjà borné et ne justifie ni nouveau POST ni remise à zéro de son quota.

**Nouvelles recherches réelles :** Antibes, Cannes et Grasse n'étaient présentes
dans aucune requête d'agence conservée. Le plan `ae679e7ef572` est constitué d'une
recherche et d'un approfondissement, trois POST confirmés pour 0,0018 USD. Il
reste dans la même base, avec les contrôles des nouveaux WordPress ; aucun envoi
commercial ou test actif de sécurité n'est ajouté.

**Ordre de reprise corrigé, choix local réversible :** la péremption des constats
de plus de 48 heures aurait placé des centaines d'anciens contrôles devant les
nouvelles régions. Huit campagnes de contrôle de sites déjà connus au 29 novembre
sont conservées en arrière-plan. Les références nouvelles et les contrôles des
WordPress nouvellement détectés passent d'abord. Aucun manifeste n'est supprimé,
et aucun refus ou quota n'est effacé pour accélérer la reprise.

**Premiers recontrôles, 13:36 UTC :** quatre sites / sept URL présentent de nouveau
un signal public : KingHome `/contact` en 500 avec `/contact/` en 200 ; Le Regardeur
avec contact et trois chambres en 404 ; Sellerie Marti `/prestations/` en 404 avec
contact en 200 ; Salon Agricole avec le lien d'événement 2025 en 404. Feel de Soi
répond 200 sur les cinq pages contrôlées, y compris l'ancienne `/contact-2/` en 500.
My Little Warung reste inconnu après échéance, sans réutiliser son ancien signal
PHP comme constat actuel. Les 55 dossiers antérieurs restent historiques, sans
déduction de réparation à partir de leur simple expiration.

L'audit en lecture seule vérifie 18 corps dont les empreintes originales sont
reproductibles, ainsi que dates, preuves WordPress et publications des sept liens.
Les 474 anciens appels, 343 configurations et cinq notes du point de départ du
29 novembre sont inchangés ; aucune erreur de clé étrangère n'est constatée.
Le rapport local `/reports/repairs` est actualisé aux checkpoints. Les exports
`research-20261129-live` comparent le corpus au début de cette reprise ; le job
produira aussi `research-20261129-final` une fois toutes ses étapes terminées.
La qualification et la collecte des références régionales restent en cours.

**Premier lot régional terminé dans ses bornes, 13:50 UTC :** Colmar / Saint-Dié-
des-Vosges / Épinal atteint sa limite de 300 GET, avec 456,4 secondes imputées,
puis poursuit la campagne par les contrôles et l'approfondissement. Ce résultat
local `limited` n'est pas une erreur API. L'export de 13:50:54 UTC contient
**2 406 fiches, 1 141 candidats WordPress détectés** (1 138 groupes canoniques),
dont **11 nouveaux sites WordPress canoniques depuis le début de cette reprise**.
Leur CSV distinct conserve les sources et dates. Drive Académie, France Élévateur
et Urkind figurent parmi ces références ; aucun besoin de réparation n'est déduit
de leur simple CMS ou d'un HTTP 200. Les contrôles de liens des nouveaux WP sont
en cours avant la prochaine région.

Une cinquième anomalie actuelle concerne le site de l'agence Hésite Pas : la
page de ville publie « Voir le projet Domaine de Ribeaugoutte » vers
`/portfolio/stormy-academy/`, qui répond 404. Les trois corps source/erreur/CMS ont
leur empreinte originale reproduite. Il s'agit d'un lien de portfolio de l'agence,
sans panne générale ni dossier client fabriqué ; le rapport compte maintenant
quatre clients et une agence, huit URL. Les constats antérieurs restent datés.

**Point d'analyse à 14:09 UTC :** l'approfondissement ajoute six nouveaux WP aux
onze précédents, soit **17 sites canoniques nouveaux** depuis le début du jour.
Le rejeu indépendant retrouve les 17 détections enregistrées ; 120 empreintes
originales sont reproductibles. Sur ces nouvelles façades, 14 affichent une offre
commerciale cohérente, une se présente comme une association médicale et deux
demandent une vérification d'activité. Les 85 réponses de parcours conservées
sont HTTP 200 sans signal des règles HTML ; formulaires, paiements et réservations
ne sont pas testés. Aucun de ces 17 sites n'ajoute d'anomalie stricte à ce stade.

Les deux propositions de revue portent sur Douce-et-Féline (boutique revendiquée
en 2021, blog lingerie actuel) et OneSports (commerce/location ski revendiqués en
2017, blog sports actuel). Sources, titres visibles, dates, SHA et locators sont
conservés. L'offre et l'opérateur actuels restent à établir ; aucune cause de cet
écart ni besoin de réparation n'est déduit. Le CSV `activite-a-verifier.csv`
est une proposition de revue, sans décision humaine ni modification du corpus.
Station Nature lie son « notre gîte » : deux sites WordPress distincts sont
conservés, sans les transformer en deux acheteurs prouvés ou en alias techniques.

Les 17 gains proviennent tous de la famille de recherches Colmar / Saint-Dié /
Épinal : onze de la première passe et six de sa croissance. Douze sont revendiqués
par Creayaya Design ; la concentration des sources reste visible. Ces villes
sont les contextes de recherche, pas des implantations déduites des clients.
Le CSV de 14:09 contient 2 420 fiches et 1 146 détections WP courantes : une
nouvelle réponse d'A2 Consulting attend encore sa qualification à cet instant.
Cette variation provisoire n'est pas annoncée comme une migration de CMS.

**Correction de provenance appliquée à 14:25 UTC :** le lot Bretagne avait
attribué le profil `naapo.net/user/treethemes` au site client d'un projet de
WebFastnet. Trois présentations publient ce même profil ; leurs champs locaux
`Client` et `Online` nomment un autre domaine. Le corps cible 404 possède de vrais
marqueurs WordPress, mais ils ne justifient pas l'attribution du site à ce client.
`references-19` conserve URL, contexte et revendication en état **ambigu**, avec
preuve du décalage du champ `Online`. Il ne déduit ni démonstration, ni crédit
de thème, ni fausse détection CMS. Les racines, autres routes et véritables CTA
voisins restent admissibles ; le mot « template » n'est pas un critère d'exclusion.

Le rejeu réel de 144 observations du lot conserve à l'identique les corps JSON,
dates, échéances de conservation, anciens appels, configurations, revendications
et revues humaines. Les analyses WordPress restent inchangées ; aucune visite ou
observation nouvelle n'est créée. La fiche 2864 reste consultable comme ambiguë,
avec son CMS WordPress, hors de la sélection cliente automatique. Le correctif
est validé par **879 tests dans les deux chemins** (72,241 s / 72,407 s), dont cinq
régressions nouvelles et une réanalyse intégrée avec revues humaines conservées.
Le collecteur et le tableau sont rechargés avec les mêmes enfants et quotas.

**Instantané corrigé à 14:27:40 UTC :** 2 491 fiches, 1 162 candidats WordPress
détectés, soit 1 159 groupes canoniques et **32 nouveaux sites WordPress canoniques
depuis le début du 29 novembre**. Le profil tiers est absent du CSV des nouveaux
WordPress. Les deux propositions de vérification d'activité restent dans leur
CSV distinct, sans décision humaine créée. Les nouveaux parcours sont en cours
de contrôle ; le bilan de 85 HTTP 200 concernait uniquement le premier groupe de17.

**Bruit des sources mesuré, sans faux clients ajoutés :** cinq pistes de profils
ou annuaires (Alsaboost, Colmargo, Infolocale, LocalBiz, WP Community) n'ont produit
aucune relation ni revendication cliente. Leurs onze réservations GET comprennent
sept lectures robots et quatre pages reçues. Trois pistes n'ont aucun corps
observable ; leur contenu ne peut pas être qualifié depuis le seul SERP. Ce
constat ne justifie pas une réécriture générale du sélecteur : la priorité reste
l'exploitation du stock régional déjà récupéré.

## Dossiers de réparation prioritaires du 29 novembre

**Priorité réaffirmée par le propriétaire :** produire des dossiers utiles à une
activité de réparation WordPress. La collecte alimente cette qualification ; un
total de sites WordPress sans défaut observé ne mesure pas le résultat commercial.
La proposition de priorité doit conserver le constat daté, la source exacte du
parcours, la portée possible du défaut, les alternatives observées et la prochaine
vérification. Elle ne vaut ni accord du propriétaire du site, ni diagnostic interne.

**Recontrôles terminés à 15:40 UTC :** les lots `ac0e59e9f57d` et `b584a898842c`
conservent respectivement 50 observations sur dix sites et 26 sur six sites.
Neuf sites sur dix de la première vague et trois de la seconde présentent de
nouveau un signal strict. L'inventaire passe de sept à **19 sites**, dont 17 du
canal client et deux agences ; ce n'est pas le nombre de missions commerciales
confirmées. Les douze réadmissions sont des cas historiques recontrôlés, pas
douze découvertes nouvelles. Les preuves et observations antérieures restent
consultables avec leur date.

| Dossier | Constat public du 29 novembre | Portée et alternative observées |
| --- | --- | --- |
| La Boucherie, franchise | « Notre concept » et ses variantes publiées répondent 500 à 15:34 UTC. | Une même destination de concept franchise ; contact et rappel répondent 200. La cause n'est pas établie. |
| Families | Le lien « Inscription » mène à `/app#/home/register` ; le document `/app` répond 503 à 15:34 UTC. | Contact et services répondent 200. La vitrine est WordPress ; la technologie et la cause de l'erreur de l'application restent inconnues. |
| Aumélec | Contact/devis et deux pages de services répondent 404 à 15:35 UTC. | Plusieurs destinations commerciales sont affectées ; l'accueil reste accessible. Aucun formulaire n'est soumis. |
| My Little Warung | Commander répond 200 avec deux avertissements PHP distincts à 15:33 UTC. | Un diagnostic d'exécution ciblé est possible ; présence de ces messages ne démontre pas qu'une commande ne peut aboutir. |
| Château Martinay | « Renseignements & Devis » répond 404 à 15:34 UTC. | Contact et services répondent 200 ; aucune panne générale de réservation n'est démontrée. |

Le Regardeur, KingHome et Sellerie Marti gardent aussi leurs constats actuels du
début de cette reprise. Les autres propositions sont classées selon le parcours
affecté, avec les cas associatifs et d'établissement public distingués des
entreprises privées. Une page 404 localisée ne devient pas une panne de tout le
site. HTTP 200 signifie seulement qu'un document a été reçu : il ne vérifie pas
le fonctionnement du formulaire, de la commande ou de la réservation.

**Cas non réadmis :** les anciennes destinations de rendez-vous de Super Logis
et de contact de Koesio ne sont pas retrouvées dans les publications fraîches
contrôlées. Ces URL n'ont pas été sondées à l'aveugle. Chez M2S Soudure, les href
`/index.html` et `/contact/index.html` sont encore présents dans le HTML d'un bloc
« Retour à l'Accueil » / « Quote box », sans visibilité CSS vérifiée. Ces anciennes
destinations ne sont pas revisitées parmi les cinq pages du contrôle. Ce cas reste
**non recontrôlé**, sans conclusion de correction.
Les autres pages consultées en 200 ne démontrent pas la réparation des anciennes
URL. DTS répond 200 avec une déclaration de maintenance ; ce contenu est conservé
séparément et ne devient pas une panne imprévue automatiquement qualifiée.

Le bilan des 16 sites distingue donc douze défauts reproduits, deux anciennes
destinations non retrouvées dans les sources contrôlées, un cas non recontrôlé et
une maintenance déclarée. Il ne mélange pas ces quatre résultats dans un compteur
d'anomalies actuelles.

**Dossiers exportés à 15:49:03 UTC :** `data/exports/qualified-repairs/dossiers.json`
contient **14 propositions de réparation** sur des sites affichant une activité
commerciale et cinq revues séparées : deux agences, la Confrérie LE THIERS, le CHS
de la Savoie et le Salon Agricole de Tarbes. Le besoin commercial et l'interlocuteur
restent non confirmés. Le CSV des 14 propositions est `dossiers.csv` ; les cinq
autres cas sont dans `revues-separees.csv`, dans ce même répertoire.

`recontroles.json` et `recontroles.csv` y conservent le bilan distinct des 16 sites,
y compris les résultats non réadmis ci-dessus. Les dossiers joignent les URL et
leurs dates, sources de publication, preuves WordPress, empreintes, portée,
alternatives observées et prochaine vérification. **82 corps conservés ont une
empreinte concordante** lors de cette génération, sans GET, appel API, écriture
en base, note ou décision humaine ajoutée. Ces exports sont des instantanés datés ;
le rapport courant continue d'évoluer avec la collecte.

**Piste de contenu à vérifier, distincte des erreurs de parcours :** Galaxi
(`galaxi.fr`, fiche 3083) affiche toujours une offre de conseil en organisation et
coaching de transformation ; le titre mentionne Paris, sans implantation juridique
vérifiée. L'accueil et le contact contiennent un bloc de six titres et 55 liens
internes sur les casinos, avec CSS inline de clipping et dimensions 1px. Trois
articles liés répondent 200. Le rendu effectif du bloc, sa diffusion par les
moteurs et l'intention éditoriale ne sont pas établis ; aucun piratage, perte SEO
ou besoin commercial n'est déclaré confirmé.

L'audit `data/jobs/galaxi-content-discrepancy-audit-20261129.json` vérifie sept
corps et leurs empreintes : référence Hexagonaweb, deux accueils, contact et trois
articles. L'export de 15:53:06 UTC est
`data/exports/qualified-repairs/contenus-a-verifier.json`, accompagné du CSV du
même nom, avec un seul cas et ses preuves. Cette proposition reste hors du
compteur strict ; le triage automatique `no_signal` est conservé. La prochaine
vérification porte sur l'intention de l'éditeur, avant tout diagnostic avec accès
autorisé. Aucun contact ou test actif n'est envoyé, aucune règle générale n'est
déduite de ce seul cas.

Le choix local `priority_urls` de `create_path_check` donne la priorité aux URL
d'intérêt uniquement lorsqu'elles sont effectivement republiées dans le périmètre
autorisé et frais. Il conserve les exclusions, alias prouvés, refus, nombre de
pages, durée et quotas existants. Les anciens lots sans cette option gardent leur
comportement. Le collecteur reprend ensuite la découverte et le contrôle des
nouveaux WordPress, sans deuxième collecteur ni nouvelle soumission API pour
cette passe ciblée.

**Validation logicielle : 883 tests verts dans les deux chemins prescrits**,
67,992 s à la racine et 68,163 s depuis `wp_public_triage/`. Les journaux locaux
sont `data/jobs/focused-paths-full-root-20261129.log` et
`data/jobs/focused-paths-full-subdir-20261129.log`. Les régressions couvrent
priorité et cap de pages, absence de GET d'URL non publiée, périmètre et exclusions,
alias, refus récent et validation de la sélection. Cette suite vérifie les
garde-fous logiciels ; elle ne démontre ni panne globale ni rentabilité.

**Correction de provenance appliquée à 16:00:09 UTC :** la page de réalisations de
Gradly Concept déclare explicitement dix modèles de démonstration représentant
des entreprises fictives dans une section précise. `references-20` conserve ces
dix relations et leurs preuves, mais les classe en `ambiguous`, avec relation
`showcase_claim` et motif `explicit_fictional_demo`. Les quatre démonstrations
déjà observées sous WordPress sortent des candidats clients automatiques ; leur
détection CMS réelle reste conservée. Aucun domaine ni suffixe de domaine n'est
exclu globalement. Les treize références hors de cette section gardent leur
qualification : dix candidates, dont Bresse Couverture, une ambiguë et deux
non résolues.

Le rejeu indépendant de cette page est conservé dans
`data/jobs/gradly-explicit-demo-refs20-replay-20261129.json`. La réextraction réelle
du lot `cc2b0f54a662` porte sur 98 observations, sans réseau ni nouvelle
observation. Les douze contrôles de conservation passent : pages brutes, dates,
empreintes, anciennes revendications, appels API, configurations, notes et
analyses WordPress/front sont préservés ; les démonstrations sont requalifiées
et les vraies références restent présentes. Le résultat est dans
`data/jobs/reference20-applied-20261129.json` ; aucune suppression de dix fiches
n'est annoncée.

Les six régressions supplémentaires et la suite complète portent la validation
à **889 tests verts dans les deux chemins prescrits** (68,334 s / 68,598 s), dans
`data/jobs/reference20-full-root-20261129.log` et
`data/jobs/reference20-full-subdir-20261129.log`. Le collecteur est interrompu
proprement pour ce changement puis relancé avec les mêmes enfants et quotas ;
l'export corrigé reste à distinguer des instantanés antérieurs.

## Grande vague de collecte et d'analyse du 29 novembre

**Nouvelle demande utilisateur :** repartir sur une grosse vague de scraping et
d'analyse, pendant que le propriétaire prend lui-même contact avec six sites.
Ces contacts annoncés ne constituent pas des messages envoyés par le projet ni
des revues humaines attribuables automatiquement à six fiches supposées. Le
résultat attendu reste de nouvelles références WordPress avec provenance, puis
des dossiers de dépannage argumentés lorsque les observations le justifient.

**Préparation réellement enregistrée à 19:07:48 UTC :** 78 nouvelles requêtes
dédupliquées, réparties en 54 villes d'agences et 24 cellules activité/ville.
Trois plans de 26 requêtes et 20 étapes chacun sont rattachés au même plan de
recherche ; les 25 anciennes requêtes E/F/G déjà payées restent conservées.

| Plan | Zones recherchées | Identifiant |
| --- | --- | --- |
| H1 | Nord, Normandie et Centre | `191300ccb618` |
| H2 | Ouest et Sud-Ouest | `4237c26c22d0` |
| H3 | Méditerranée, Provence et Alpes | `1f0db4b4ed38` |

Ces zones décrivent les recherches, sans attribuer aux sites clients une
implantation déduite du moteur. La proposition figée est
`data/jobs/large-wave-proposal-20261129.json` ; le script local
`data/jobs/prepare-large-wave-20261129.py` et son audit
`data/jobs/large-wave-preparation-20261129.json` conservent les identifiants et
contrôles. La seconde exécution ne crée aucun plan, quota ou point de départ
supplémentaire. La préparation n'effectue aucun appel API et ne signifie pas que
les 78 recherches ont déjà été soumises au fournisseur.

Le mode financier `provider_account` déjà autorisé reste appliqué, avec limite
quotidienne observée de 0,20 USD chez le fournisseur. Le nominal de 78 recherches
Standard à 0,0006 USD est **0,0468 USD** ; c'est une estimation de coût, pas un
nouveau budget ni une garantie de soumission intégrale. Les refus de quota,
réservations incertaines et coûts effectivement retournés restent décomptés.

**Choix local réversible d'ordonnancement :** `research_scheduling` sélectionne
les tâches sans changer leur périmètre ou leur quota. Dans le mode explicitement
amendé, deux enfants de qualification ou de contrôle au premier plan sont
intercalés avec une étape d'expansion. Les plans d'expansion actifs alternent de
façon circulaire, en conservant leur ordre interne. Les recontrôles urgents
restent prioritaires et les anciens contrôles de fond restent après la découverte.
Cette alternance permet de chercher de nouvelles zones tout en analysant les
WordPress découverts ; elle ne demande pas de terminer toute la file de parcours
avant la région suivante. Sans `large_wave_scheduling`, l'ordre historique reste
inchangé. Le collecteur unique reprend ses enfants existants.

**Validation : 904 tests verts dans les deux chemins prescrits** (72,086 s /
72,672 s), dont 15 cas du sélecteur et de sa compatibilité historique. Journaux :
`data/jobs/large-wave-full-root-20261129.log` et
`data/jobs/large-wave-full-subdir-20261129.log`. Le gel de départ
`data/jobs/large-wave-baseline-20261129.json` contient 2 951 fiches ; le contrôle
de préparation conserve appels, anciennes configurations et données humaines,
sans nouvelle observation, fiche ni erreur de clé étrangère.

**Première exécution vérifiée, checkpoint de 19:08:48 UTC :** 18 des 78 nouvelles
recherches ont une soumission fournisseur confirmée, toutes dans H1. Six contrôles
de compte gratuits sont aussi terminés ; aucun résultat de recherche n'est encore
récupéré à cet instant. Le coût supplémentaire confirmé est **0,0108 USD**. Le
registre historique passe de 553 à 577 appels et de 0,1014 à 0,1122 USD ; ce cumul
n'est pas la dépense quotidienne du compte. La borne locale de pré-envoi de 18
recherches entraîne une pause avec reprise prévue après 19:09:29 UTC, sans
indisponibilité API constatée. Les autres plans et leurs recherches déjà payées
restent dans la rotation, avec les qualifications et contrôles intercalés.

Les fichiers `progress.json`, `scope.json` et `recherches.csv` sont produits dans
`data/exports/large-wave-20261129-live/` ; le CSV décrit les 78 requêtes prévues,
pas 78 résultats acquis. Le premier journal de progression distingue 18 requêtes
soumises, zéro récupérée et zéro résultat. Le job prévoit aussi un export
`large-wave-20261129-final` après toutes les étapes ; cet export final n'est pas
encore exécuté. La comparaison avec le gel de départ inclura aussi la poursuite
des vagues antérieures ; elle ne mesure pas un effet exclusivement attribuable
à H1/H2/H3.

**Analyse complémentaire du cache, snapshot de 19:16:23 UTC :** le script local
`data/jobs/cache-content-review-20261129.py` considère 538 dernières observations
de racines du 29 novembre, dédupliquées avec les alias permanents prouvés. Il
analyse 310 racines candidates avec WordPress détecté, dont les 310 empreintes
sont concordantes ; 58 dernières réponses non exploitables et 170 sans détection
WordPress ne sont pas remplacées par une ancienne réponse plus favorable.
Avec trois articles déjà en cache, 541 pages sont considérées en 6,576 secondes,
sans GET, écriture en base, revue humaine ou message envoyé.

La recherche structurelle de blocs de liens avec CSS inline retrouve seulement
Galaxi, témoin déjà connu avec 55 liens et clipping/dimensions 1px ; aucun nouveau
cas comparable ni limite du parseur n'est relevé. L'audit est
`data/jobs/cache-content-review-20261129.json`. Ce constat porte sur le HTML des
dernières racines récentes : il ne couvre pas toutes les pages internes, les
racines non observées ce jour, ni le masquage par CSS externe ou JavaScript.
Il ne certifie pas les sites sains et n'efface pas la piste Galaxi à qualifier.

**Premiers résultats réellement reçus, vérification de 19:19:48 UTC :** 24 des
78 requêtes ont une soumission confirmée et trois recherches H1 — Calais,
Boulogne-sur-Mer et Saint-Omer — ont été récupérées, soit **29 résultats moteurs
bruts**. Le coût supplémentaire confirmé atteint 0,0144 USD ; le registre
historique atteint 0,1158 USD, distinct du cumul quotidien du compte fournisseur.
La première étape H1 est en cours et conserve 24 observations de pages sources,
avec réutilisation possible du cache et dates originelles préservées. Ces pages
d'agences ou de références ne sont pas 24 nouveaux clients WordPress ni des
anomalies établies ; leur qualification et l'exploration des références suivent.

`data/jobs/large-wave-start-check-20261129.json` consigne ce contrôle en lecture
seule : anciens appels API, configurations et données humaines conservés, aucune
erreur de clé étrangère, aucun GET ou changement de base par cette vérification.
Le collecteur reste actif ; le précédent instantané 18 soumissions / zéro résultat
demeure le constat historique de 19:08:48 UTC.

**Bilan de dépannage à la reprise de 21:16 UTC :** aucun nouveau dossier strict
ni nouvelle URL n'est admis depuis le gel de 19:07 ; le rapport conserve **23
sites et 35 URL**. L'audit `data/jobs/large-wave-repair-audit-20261129-2116.json`,
produit à 21:22 UTC, distingue les 357 pages de parcours conservées sur 73 sites :
349 sans signal des règles et huit indéterminées. Ces états ne démontrent pas le
bon fonctionnement de toutes les interactions. Coolpac ENR répond 503 et deux
URL Lovable répondent 404, sans preuve WordPress établie : ces observations
restent hors compteur, sans inventer de besoin de réparation WordPress.

L'export en lecture seule de 21:19:36 UTC conserve **3 329 fiches et 1 421 candidats
WordPress détectés**, soit 1 417 groupes canoniques et 66 nouvelles fiches WP
canoniques depuis le gel de départ. Cette comparaison comprend aussi les vagues
antérieures encore actives ; ces 66 ajouts ne sont pas attribués exclusivement
aux recherches H1/H2/H3 et ne constituent pas 66 nouveaux besoins de dépannage.

**Résultats payés récupérés à 21:28:45 UTC :** trois exécutions bornées du script
`data/jobs/retrieve-large-wave-ready-results-20261129.py` récupèrent les 69
requêtes H déjà payées encore en attente, dans 39 enfants. Les 108 lectures API
gratuites font passer le registre de 689 à 797 appels, sans nouveau POST,
contrôle de compte, GET de site ou observation. Le coût historique reste
0,1482 USD. Les huit contrôles de chaque exécution passent : anciens appels,
configurations, données humaines, observations, compteurs HTTP et coût conservés,
avec seulement les opérations gratuites attendues. L'audit est
`data/jobs/large-wave-paid-results-retrieval-20261129.json`.

Les **78 recherches H sur 78 sont maintenant récupérées**, avec 733 résultats
moteurs bruts : 88 provenant des neuf premières recherches et 645 des 69 lectures
complémentaires. La récupération des résultats est terminée ; l'exploration des
sources, leur qualification et les parcours clients restent en cours.

**Priorité ajustée à 21:27:29 UTC :** la campagne existante `c84f1ac9fc05`, portant
sur 100 sites en dix groupes, passe de l'arrière-plan au premier plan. Seul son
indicateur `background` change ; manifeste, ordre interne, enfants, compteurs et
budgets restent conservés, avec les plafonds déjà prévus de 2 000 GET et 6 000
secondes. Aucun enfant n'est créé lors de cette promotion ; un deuxième passage
est idempotent. L'alternance deux enfants de contrôle pour une étape d'expansion
reste appliquée.

L'audit `data/jobs/repair-targeting-20261129-2116.json` retrouve sur les 100 sites
une provenance candidate active et une URL d'entrée déjà observée, sans rejet,
recoupement avec les dossiers actuels ou parcours frais. Le rejeu détaillé des
20 prochaines racines retrouve 19 preuves WP et 15 sites avec liens de contact,
devis ou réservation. Six racines du 29 novembre attendaient en arrière-plan.
Ces indices soutiennent une hypothèse de priorité, sans garantir une anomalie ou
un besoin commercial ; les dates du cache ne sont pas rafraîchies par l'audit.
Le travailleur doit réobserver les entrées et suivre les liens effectivement
republiés. `data/jobs/repair-analysis-promotion-20261129-2116.json` conserve les
sept contrôles verts de l'amendement.

Le collecteur est relancé à 21:29 UTC et reprend l'approfondissement H3 interrompu
avec ses quotas restants, puis les analyses prioritaires en alternance. Les
100 sites sont une sélection planifiée, pas 100 contrôles déjà exécutés. Aucun
code produit n'est modifié pour cette récupération ou cette promotion ; la suite
de 904 tests précédemment validée reste le dernier contrôle logiciel complet.

## Rendement et ordre de travail — audit du 30 novembre

**Demande utilisateur :** estimer la durée restante, évaluer la pertinence des
recherches au vu des résultats et optimiser le travail maintenant.

**Constat en lecture seule vers 01:04 Paris :** les références clientes actives
des nouvelles campagnes H représentent 329 sites dédupliqués, dont 106 avec une
preuve WordPress conservée et 82 absents du gel de départ de 19:07 UTC. H1 apporte
29 de ces nouveaux WordPress, H2 44 et H3 neuf ; les chevauchements entre campagnes
sont conservés, sans sommer leurs références brutes. Les preuves utilisent les
claims candidates encore actives, la qualification technique conservée et les
alias racine permanents démontrés. Ce rendement confirme l'intérêt du canal pour
enrichir le corpus, sans prouver un besoin de dépannage.

Aucun des 28 dossiers stricts du rapport courant n'est encore relié à une
référence cliente H active. Le bilan global depuis le gel passe de 23 à 28
dossiers et de 249 à 451 sites avec contrôle frais ; il comprend aussi les
anciennes vagues. Trois dossiers courants appartiennent à la sélection
prioritaire de 100 sites `c84f1ac9fc05` : Cap Scandinavia, Cours Plongée Paris et
Alma France. Une sélection ciblée de sites déjà connus produit donc des constats
utiles pendant l'élargissement. Leur portée et leur valeur commerciale restent
à confirmer.

**Estimation, pas échéance garantie :** à paramètres constants, compter environ
12 à 24 heures supplémentaires pour les campagnes H, avec faible confiance.
Au relevé de 01:05 Paris, dix étapes sur 60 sont terminées ou bornées ; les 50
restantes comprennent 26 étapes agences/portfolios et 24 entreprises. Le plan
global peut dépasser 24 heures car il ajoute des candidats et des contrôles aux
découvertes. Les 1 068 WordPress sans contrôle frais sur 48 heures ne constituent
pas une file exacte à diviser par un débit. Les manifestes portent alors 72
groupes de contrôle non terminés, soit 686 sites, plus 12 candidats. Les contrôles
ont avancé d'environ 42 sites par heure depuis 19:07 UTC et 53 par heure sur les
deux dernières heures, en alternance avec la découverte.

**Choix local réversible :** comparer plus tôt trois cellules métier déjà payées
et récupérées, en conservant tous les autres travaux : couvreur Valenciennes
(`fb32c387153a`, cinq sites propres plausibles dans les résultats), camping
Saint-Malo (`06600db5a3e8`, sept) et paysagiste Thonon (`fda26489e8af`, six).
Cette sélection repose sur les résultats conservés et couvre devis/contact,
réservation et prestations. Aucun CMS ni problème n'est supposé avant la visite.
`prioritize_retrieved_business_steps` conserve les indices d'origine, dépendances
search/grow, enfants, limites et registres. Seules les étapes indépendantes
explicitement choisies passent devant les autres ; les anciens plans conservent
leur ordre sans cet amendement. Une panne fournisseur reste bloquante.

Deux autres gaspillages sont confirmés : les 215 résultats métier conservés
contiennent encore des profils d'intermédiaires admis comme entreprises ; les
pages AlezPC ont fait visiter 13 images comme réalisations, soit 26 tentatives
HTTP historiques sans HTML exploitable. Le filtrage doit conserver les résultats
et les preuves, rester précis par URL/éditeur et laisser les observations
historiques intactes. Une ressource écartée de l'exploration HTML ne devient ni
une page saine ni un incident réparé. L'effet sur la durée future reste à mesurer.

**Filtrage vérifié sur les résultats conservés :** `business-selection-7`
écarte 13 profils d'intermédiaires supplémentaires : six en H1, six en H2 et un
en H3. Sur 215 lignes, la sélection automatique passe de 136 à 123 candidats
entreprises ; les 123 restants ne sont pas tous validés comme sites propres.
Les règles sont bornées aux hôtes et chemins observés d'Airbnb, Mapquest,
l'annuaire La Voix du Nord, UNEP, Toocamp et de deux éditeurs touristiques.
Les racines, contacts, routes voisines, noms commerciaux et CMS ne sont pas
utilisés pour élargir ces exclusions. Le pilote camping passe ainsi de dix à
sept candidats, le pilote paysagiste de sept à six ; les cinq couvreurs restent
candidats. Les anciennes observations et revues humaines sont préservées.

Le filtre de ressources intervient seulement dans l'exploration automatique
interne d'une agence. Il conserve une tâche `skipped`, son motif et ses arêtes,
sans observation factice ou tentative HTTP. Les clients, sources explicites,
provenances mixtes et tâches déjà observées restent sous leur politique
initiale. Aucun des 13 fichiers historiques AlezPC n'est effacé ou requalifié
par ce choix ; aucun fichier de ce type n'était encore en attente au relevé.

## Essais proposés le 30 novembre, après lecture des pilotes

Les trois pilotes sont terminés. Les sites WordPress ci-dessous sont de nouveaux
groupes depuis le gel du 29 novembre à 19:07 UTC, avec alias permanents prouvés
regroupés et contrôles publics datés. Ce rendement de collecte ne constitue pas
encore un rendement commercial : aucun de ces sept sites n'est dans la catégorie
PHP/5xx du rapport strict courant au relevé du 30 novembre à 14:19 UTC.

| Pilote | Candidats | Nouveaux WP prouvés | GET | PHP/5xx | 404 mineures |
| --- | ---: | ---: | ---: | ---: | ---: |
| Couvreur, Valenciennes | 5 | 3 | 28 | 0 | 1 |
| Camping, Saint-Malo | 7 | 2 | 21 | 0 | 0 |
| Paysagiste, Thonon-les-Bains | 6 | 2 | 32 | 0 | 0 |

Sources internes : manifestes des vagues, `business_report`, analyses techniques
conservées, arêtes et analyses de parcours. Aucun corps HTML global ni nouvel
appel fournisseur n'a été nécessaire pour ce bilan.

**Proposition, non lancée automatiquement :** comparer trois petites campagnes
indépendantes avec deux villes chacune, plutôt qu'une grande campagne mixte.

| Canal UI | Activité | Villes |
| --- | --- | --- |
| Références d'agences WordPress | Sans objet | Haguenau, Saverne |
| Entreprises par activité | couvreur | Laval, Alençon |
| Entreprises par activité | camping | Royan, La Rochelle |

Haguenau et Saverne ne figurent pas dans les libellés de villes de recherche
enregistrés au relevé. Les deux couples couvreur/ville et camping/ville sont
inédits dans ce canal ; cela ne prouve pas qu'aucun domaine connu ne réapparaisse.
La déduplication reste nécessaire.

Pour une comparaison initiale : 100 visites et 600 secondes **par lot**, cinq
pages publiques par site et 50 appels fournisseur maximum par campagne, sous les
plafonds globaux conservés. Ces bornes par lot ne sont pas un plafond total de
100 visites sur toute la campagne. Comparer les nouveaux WordPress dédupliqués
pour 100 visites, les annuaires/doublons, les parcours couverts et les incidents
PHP/5xx sourcés, en gardant les 404 mineures séparées.

**Profondeur, recommandation distincte :** cinq pages sont un premier tri borné,
pas une vérification exhaustive. Une seconde passe de 15 à 20 pages ciblées sur
quelques sites prometteurs serait utile. Le propriétaire a ensuite explicitement
demandé le relèvement du plafond : les nouveaux contrôles acceptent désormais
jusqu'à vingt pages, avec cinq par défaut. Les anciennes campagnes gardent leurs
bornes. Les formulaires et achats ne sont jamais exécutés par ces contrôles publics.

## Axes non géographiques proposés le 30 novembre

**Statut : réflexion demandée, profils proposés et non lancés.** Aucun changement
du collecteur, appel payant ou nouvelle intégration n'est inclus dans ce cadrage.

Le rapport conservé à 16:38:25 UTC contient dix dossiers prioritaires : sept
sites avec HTTP 5xx et trois avec avertissements PHP. Sept sont des références
clientes d'agences, un concerne une agence et deux viennent du preset précis
`undefined_key_fr`. Ces petits effectifs ne démontrent pas un rendement commercial
et ces pannes n'ont pas été revérifiées pendant cette réflexion.

Des cas touchent contact, commande, inscription et franchise. WordPress prouvé
sur la vitrine Families ne démontre pas le CMS de son application en 503. Le
dernier inventaire lu à 16:45:15 UTC indique 743 WordPress éligibles sans contrôle
récent de parcours ; cela ne signifie ni panne ni absence d'observation antérieure.

| Axe | Expérience proposée | Précaution de qualification |
| --- | --- | --- |
| Fonction du site | Réservation, commande, devis, inscription, billetterie, candidature | Relever les pages publiques et leurs liens publiés ; conserver les erreurs datées sans exécuter de transaction. |
| Source de liens hors agences | Fiches de fédérations, labels, tourisme, réseaux professionnels ou exposants | Suivre le lien explicitement désigné comme site de l'entreprise ; le CMS de l'annuaire ne qualifie pas le membre. |
| Erreurs publiques précises | Petit lot de presets PHP observés, exclusion des tutoriels et vérification directe | Deux dossiers prioritaires viennent du preset précis ; trois sondes ordinaires ont produit trente résultats sans nouveau cas de dépannage. |
| Fonction technique commune | Groupes WooCommerce, réservation ou adhésion observés dans les pages publiques | Une technologie ou une ancienne version ne constitue pas un problème démontré. |
| Corpus existant et persistance | Parcours encore incomplets, puis seconde observation des PHP/5xx retenus | Qualification sans nouvelle découverte payante ; ce canal n'ajoute pas nécessairement de domaines. |

**Priorité recommandée :** parcours à enjeu du corpus connu et petit échantillon
de fiches publiant des sites officiels, avec une sonde d'erreurs précise en
complément. La géographie devient un filtre facultatif, distinct de l'identité
et de l'implantation constatées.

Séparer le rendement de découverte (nouveaux WordPress dédupliqués pour 100 GET,
bruit d'annuaires et démos) du rendement de qualification (PHP/5xx actuels et
reproductibles pour 100 WordPress contrôlés, identité commerciale et temps de
revue). Les 404 mineures gardent leur catégorie et le besoin reste à confirmer.

La console expose actuellement agences, entreprises et revérifications.
`error_search` existe en CLI avec des presets fixes ; `public_business_links`
reste un pilote d'import de trois fiches/destinations. Ces axes nécessitent
leur branchement explicite dans l'UI et, pour de nouvelles sources, la vérification
des capacités, conditions et droits de conservation. Le pilote n'autorise pas
un crawl récurrent indifférencié de répertoires.

Google explique que les URL renvoyant durablement des erreurs 5xx finissent par
disparaître de l'index, ce qui limite la découverte par seules requêtes d'erreur
([documentation Google](https://developers.google.com/crawling/docs/troubleshooting/http-status-codes)).
WordPress décrit séparément la configuration d'affichage des diagnostics PHP
([documentation WordPress](https://developer.wordpress.org/advanced-administration/security/hardening/display-errors/)).

## Profils DataForSEO sans ville obligatoire — incrément du 30 novembre

**Demande utilisateur :** améliorer les campagnes et utiliser DataForSEO pour
chercher par secteur ou par d'autres critères que la géographie. **Choix local
mis en œuvre :** réutiliser le connecteur Google Organic Standard existant, avec
des profils finis et des requêtes exactes, plutôt qu'ajouter immédiatement un
autre service payant. Ce branchement complète le cadrage précédent ; il ne
constitue pas encore une mesure de rendement de ces nouveaux profils.

Dans **Campagnes → Type de campagne**, sept profils sont disponibles :

| Profil | Secteur | Portée et intention |
| --- | --- | --- |
| Secteur d'activité | Obligatoire | Rechercher les sites d'un métier et leurs pages de contact. |
| Réservation et rendez-vous | Facultatif | Rechercher des parcours de réservation et de disponibilités. |
| Devis et prestations | Facultatif | Rechercher des sites publiant une demande de devis. |
| Commande en ligne | Facultatif | Rechercher des offres avec commande en ligne. |
| Inscription et adhésion | Facultatif | Rechercher des organisations proposant une inscription ou une adhésion. |
| Boutiques WooCommerce | Facultatif | Rechercher une technologie supposée, à confirmer sur les pages du site. |
| Avertissements PHP publics en .fr | Sans secteur | Utiliser la sonde fixe `undefined_key_fr`, avec filtrage des tutoriels puis vérification directe. |

Les six profils ordinaires acceptent une liste facultative d'au plus douze
villes. Un champ vide lance une recherche sans ville imposée, ciblée sur la
France et en français ; « France » n'est pas ajouté artificiellement aux
mots-clés. Ce ciblage est un contexte de recherche, pas une preuve d'adresse.
Le métier recherché ne devient pas non plus une activité constatée ; une requête
WooCommerce ne prouve ni WordPress actuel ni besoin de dépannage. Les preuves
CMS, identité, activité, adresse et anomalies restent séparées.

L'aperçu affiche les requêtes exactes, leur nombre et le coût nominal des
soumissions, sans contacter DataForSEO. Chaque profil ordinaire prépare deux
requêtes à dix résultats au plus chacune : **0,0006 USD par requête**, donc
**0,0012 USD sans ville**, ou par ville explicitement choisie. Ce montant est
une estimation des soumissions, pas un prix garanti pour toute l'exécution ;
les coûts retournés et les plafonds communs restent appliqués.
([Tarif Google Organic Standard](https://dataforseo.com/pricing/google-serp/google-organic-serp-api).)

La sonde PHP reste distincte, sans secteur ni ville : une requête fixe avec
`site:.fr`, au coût nominal de **0,003 USD**. DataForSEO applique une majoration
×5 aux recherches utilisant ces opérateurs ; les champs de secteur et de villes
n'acceptent donc pas d'opérateurs libres, y compris encodés.
([Tarifs et paramètres majorés](https://dataforseo.com/pricing/google-serp/google-organic-serp-api),
[configuration des tâches](https://docs.dataforseo.com/v3/serp/google/organic/task_post/).)

Les profils rejoignent la file persistante existante : découverte, collecte et
qualification des sites, puis contrôle de leurs pages publiques éligibles. Ils
conservent leurs requêtes dans le manifeste, reprennent les mêmes lots après
interruption et réutilisent la déduplication, les provenances, les exclusions
humaines et les quotas partagés. Les pages sont contrôlées dans la limite
choisie, cinq par défaut et vingt au maximum, sans soumettre de formulaire ni
exécuter d'achat. Les PHP/5xx restent séparés des 404 mineures.

**Trois essais recommandés, non lancés automatiquement :** comparer « Devis et
prestations » avec `traiteur`, « Réservation et rendez-vous » avec `camping`, et
« Inscription et adhésion » avec `organisme de formation`, en laissant les villes
vides. Mesurer les nouveaux WordPress dédupliqués, le bruit des plateformes et
annuaires, puis les incidents PHP/5xx directement vérifiés pour un même budget
de visites. La pertinence de ces secteurs reste une hypothèse à vérifier.

**Autres API étudiées, non connectées :** Business Listings permet une recherche
de fiches par catégorie ou mots-clés. Son coût est de **0,012 USD par tâche +
0,00036 USD par fiche retournée**, soit 0,030 USD pour cinquante fiches. Le lien
de site officiel devra encore être attribué à l'entreprise et le CMS vérifié.
([Tarification](https://dataforseo.com/pricing/business-data/business-listings-api),
[documentation Search](https://docs.dataforseo.com/v3/business_data/business_listings/search/live/).)

Domains by Technology permet de rechercher des domaines classés sous une
technologie telle que WordPress. Son coût est de **0,012 USD par tâche +
0,0012 USD par domaine retourné**, soit 0,072 USD pour cinquante domaines. La
classification fournisseur reste un indice daté, à confirmer sur le site.
([Tarification Domain Technologies](https://dataforseo.com/pricing/domain-analytics-api/domain-technologies-api),
[documentation Domains by Technology](https://docs.dataforseo.com/v3/domain_analytics/technologies/domains_by_technology/live/).)
Ces deux canaux n'ont aucun contrôle de lancement dans l'UI et aucun appel n'a
été exécuté pour cette passe. Leur intégration demande encore un connecteur,
des bornes et une validation des conditions de conservation/export ; ils ne
sont pas présentés comme une capacité disponible du collecteur actuel.

**Validation de l'incrément :** 1 180 tests passent à la racine et dans le
sous-dossier (93,404 s / 110,096 s). Journaux
`data/jobs/profile-full-root-20261130.log` et
`data/jobs/profile-full-subdir-20261130.log`. Les sept profils sont vérifiés
dans le navigateur ; la création d'une campagne nationale à vingt pages utilise
uniquement une base synthétique sans worker, avec zéro appel API. Les contrôles
mobile/ordinateur et le rapport `data/jobs/profile-browser-qa-20261130.json`
complètent ces tests. Le service local est mis à jour et reprend son plan et sa
tâche d'origine ; aucune nouvelle campagne n'est créée sur la base réelle pour
cette validation. Ces vérifications prouvent le branchement, pas le rendement
commercial des profils.

## Bases DataForSEO intégrées — demande suivante du 30 novembre

**Demande utilisateur :** mettre en place Business Listings et Domains by
Technology. Les deux sources étudiées dans la section précédente sont désormais
branchées au connecteur et à la file de campagnes. Cette livraison ajoute deux
types dans **Campagnes → Bases DataForSEO** ; le statut antérieur « non
connectées » décrit le cadrage qui l'a précédée.

| Source | Sélection disponible | Requête fournisseur bornée |
| --- | --- | --- |
| Fiches d'entreprises par secteur | Onze catégories : traiteurs, campings, organismes de formation, fleuristes, organisation d'événements, hôtels, restaurants, instituts de beauté, plombiers, couvreurs, photographes | Une catégorie, filtre `address_info.country_code = FR` et URL commençant par `http`. |
| Domaines par technologie | WordPress ou WooCommerce | `technologies: ["WordPress"]` ou `["WooCommerce"]`, filtre `country_iso_code = FR`, mode `as_is`, tri `last_visited,desc`. |

Les identifiants de catégories sont ceux du catalogue officiel, pas des métiers
français envoyés comme identifiants supposés : `catering_service`, `campground`,
`training_center`, `florist`, `event_planner`, `hotel`, `restaurant`,
`beauty_salon`, `plumber`, `roofing_contractor`, `photographer`. Ils ont été vérifiés dans le
[CSV officiel daté du 2 novembre](https://cdn.dataforseo.com/v3/categories/categories_business_data_business_listings_2026_11_02.csv),
lié par la [documentation des catégories](https://docs.dataforseo.com/v3/business_data/business_listings/categories/).
Les noms canoniques viennent du
[catalogue des technologies](https://docs.dataforseo.com/v3/domain_analytics/technologies/technologies/).
Le paramètre `technologies` reprend la recherche inverse montrée dans le
[guide officiel DataForSEO](https://dataforseo.com/blog/website-technologies-with-domain-analytics-api),
avec les bornes de [Domains by Technology](https://docs.dataforseo.com/v3/domain_analytics/technologies/domains_by_technology/live/).

**Correction de contrat :** la première version `database-discovery-1` envoyait
des `technology_paths` avec des noms minuscules. La version
`database-discovery-2` emploie les noms canoniques dans `technologies`. Les anciens
lots, réponses, clés de requête et coûts restent conservés ; la correction ne
réécrit pas leur historique et ne soumet pas de nouveau POST à leur reprise.
Une recherche avec le contrat corrigé appartient à une campagne distincte.

Chaque campagne demande **50 résultats par défaut, de 1 à 100 au maximum**, dans
une seule requête Live. Aucune pagination automatique ne poursuit le total
annoncé par le fournisseur. Ce nombre compte les lignes demandées, pas les
nouveaux sites WordPress garantis : doublons, sites déjà connus, URL absentes ou
inexploitables et refus de visite peuvent réduire le nombre conservé ou analysé.
Le filtre d'URL des fiches limite ce bruit sans garantir la validité de chaque
lien. Une réponse API dépassant **1 Mio** est refusée ; un POST dont l'issue
reste inconnue conserve sa réservation, sans nouvelle tentative automatique.

L'aperçu du formulaire consulte seulement le serveur local. Il montre la source,
le filtre, le maximum demandé et le coût réservé prévu :

| Source | Tarif d'une requête | Pour 50 lignes retournées |
| --- | --- | ---: |
| Business Listings Search | 0,012 USD + 0,00036 USD par fiche | 0,030 USD |
| Domains by Technology | 0,012 USD + 0,0012 USD par domaine | 0,072 USD |

Le forfait de **0,012 USD** s'applique à la requête même si elle ne donne aucun
résultat. La réservation couvre le maximum demandé ; le coût retourné est
conservé et tout dépassement arrête le lot. Les visites publiques suivantes ne
sont pas comprises dans ce prix de découverte. Sources :
[tarifs Business Listings](https://dataforseo.com/pricing/business-data/business-listings-api),
[tarifs Domain Technologies](https://dataforseo.com/pricing/domain-analytics-api/domain-technologies-api).

Le compte DataForSEO, les accès du coffre, le registre financier commun et les
limites quotidiennes existantes sont réutilisés. Aucun nouveau compte, crédit,
plafond ni remise à zéro n'est créé. Les mêmes identifiants de lots et résultats
conservés servent à la reprise ; un POST échoué ou indéterminé n'est pas répété
automatiquement. Les éléments normalisés gardent leur provenance, la date de
l'appel et les dates fournisseur disponibles. Les noms, catégories, coordonnées
et classifications techniques du fournisseur restent des indications de source,
distinctes des observations locales d'identité, d'adresse et de CMS.

Les sites rejoignent le canal commun d'identification et de qualification,
puis les contrôles de pages publiques pour les WordPress éligibles de la
campagne. Cinq pages restent le défaut ; le propriétaire peut en demander
jusqu'à vingt, dans ses bornes GET et de durée. Le parallélisme public existant
et les refus réseau sont conservés. Une classification WordPress ou WooCommerce
ne démontre aucune anomalie ; les PHP/5xx et les petites 404 restent séparés.

**Conservation et export :** la
[FAQ juridique DataForSEO](https://dataforseo.com/help-center/quick-answers-to-frequently-asked-legal-questions)
ne fixe pas de durée générale aux copies du client et distingue l'analyse de
son espace de la redistribution d'un jeu brut autonome. Les données utiles
normalisées et analyses restent dans les exports privés de ce projet, avec
leurs provenances, sans exposer de service API ni revendre un flux fournisseur.
Les [conditions, notamment §7](https://dataforseo.com/terms-of-service), et les
droits des sources amont restent applicables. Cette lecture documentaire ne
constitue pas une validation juridique spécifique de l'usage.

**Vérification réelle du 30 novembre :** le lot Business Listings `7b18ec1b9ea3`
retourne cinq fiches de campings et cinq sites admissibles pour 0,0138 USD. Une
première page publique est visitée et WordPress y est détecté ; les autres visites
restent dans la file. Le premier essai technique `0d2db4e5b3d9`, avec le nom en
minuscules de l'exemple `technology_paths`, retourne zéro résultat pour le forfait
de 0,012 USD. Le nom canonique du guide officiel est ensuite utilisé dans un lot
distinct `adf761d6dc88`, contrat `database-discovery-2` : cinq domaines WordPress
France sont reçus pour 0,018 USD, et le premier visité est confirmé par le HTML.

Ce dernier résultat annonce **327 436** domaines correspondants dans l'index
du fournisseur à l'heure de l'appel, pas autant de prospects commercialement
qualifiés ni d'anomalies. Le coût total des trois recherches est **0,0438 USD**,
avec six appels comprenant les contrôles gratuits du compte. Les réponses et
coûts du premier contrat sont conservés sans nouvelle soumission ; l'essai corrigé
possède sa propre identité persistante. Les rapports locaux sont
`data/jobs/database-live-smoke-20261130.json` et
`data/jobs/database-live-canonical-smoke-20261130.json`. L'échantillon ne mesure
pas encore le rendement des pannes PHP/5xx de ces nouvelles sources.

**Validation locale :** 1 226 tests passent à la racine et dans le sous-dossier
prescrit, journaux `data/jobs/database-final-root-20261130.log` et
`data/jobs/database-canonical-full-subdir-20261130.log`. Le test de script
navigateur infini a reçu une marge de démarrage plus réaliste, vérifiée dans
les deux contextes sans modifier les délais du produit ; le détail est dans
la roadmap. Les créations de campagnes, aperçus et vues mobiles/ordinateur
sont vérifiés sur base synthétique sans collecteur ni API. Le rapport
`data/jobs/database-browser-qa-20261130.json` conserve ces contrôles. Le service
réel utilise le contrat canonique et reprend le même plan historique, avec les
campagnes utilisateur conservées et un seul worker.
