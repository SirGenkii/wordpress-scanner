# Cadrage critique — découverte et qualification de sites

Cadrage et état du projet, mis à jour le 30 novembre 2026. Ce document est le cadrage de référence ;
[ROADMAP.md](../ROADMAP.md) définit les incréments, [AUDIT.md](AUDIT.md) les constats
locaux et [DISCOVERY_SOURCES.md](DISCOVERY_SOURCES.md) les sources externes vérifiées.

Statuts utilisés : **demande utilisateur** = instruction explicite ; **constat vérifié** =
lecture ou exécution observée ; **recommandation** = proposition non validée métier ;
**choix local réversible** = arbitrage technique pris pour préparer l'implémentation ;
**décision ouverte** = choix qui dépend réellement du propriétaire ou de son accès.
Les sections de conception ci-dessous sont des recommandations, sauf statut plus précis.
L'audit initial a été livré sans changement produit. Le propriétaire a ensuite demandé
explicitement l'implémentation du premier incrément, avec des scripts propres et
réutilisables et un plafond de **0,10 USD sur son crédit d'essai de 1 USD**. Les
identifiants sont configurés localement ; aucune recharge, prospection ni analyse active
de sécurité n'est autorisée ou nécessaire à cet incrément.

**Constat vérifié :** le paquet modulaire propose désormais collecte protégée, connecteur
DataForSEO, extraction de références, SQLite, reprise, revue et exports. Les protections
et les cas de test utiles de la v0 sont réutilisés ; ses commandes de diagnostic restent
séparées du nouveau parcours. La suite complète de tests locaux a réussi le
21 novembre 2026 ; voir le [rapport de livraison](IMPLEMENTATION.md).

**Résultat terrain initial :** après validation du compte, le lot Standard `2b0ecec52f77` a
terminé le parcours Lyon en 265 secondes actives et 99 tentatives GET. Deux agences
possèdent des indices automatiques d'offre WordPress et d'adresse dans la zone ;
quatre sites candidats sont reliés à des références publiées. Les ambiguïtés sont
conservées et aucune décision humaine `accepted` n'est enregistrée.
Le coût global confirmé est de 0,0026 USD ; les 0,004 USD réservés pour les refus
initiaux restent décomptés, soit 0,0066 USD au total sous le plafond autorisé.
La reprise et les corrections d'extraction ont réutilisé les preuves locales sans
réinitialiser les compteurs. Voir le [rapport de livraison](IMPLEMENTATION.md).

**Extension demandée et exécutée le 21 novembre :** le lot `cf9ccbf379e4` approfondit
les résultats d'origine, agences hors de Lyon admises. Il conserve **23 sites candidats**,
dont 13 domaines nouveaux et 6 anciennes références ambiguës reclassées. Sur 23 cibles,
21 observations sont complètes, une partielle et une bloquée ; trois présentations
ambiguës restent séparées. Il a réutilisé 28 observations sur 66, effectué 82 tentatives
GET et pris 100,4 secondes, sans appel API supplémentaire. La qualification automatique
par offre WordPress concerne 5 agences ; leur adresse reste une information distincte.
Les sites clients ne sont pas tous démontrés sous WordPress actuellement.

**Progression autorisée ensuite par l'utilisateur :** avancer sur les briques utiles.
**Choix local réversible mis en œuvre :** qualification passive du cache client avant
de lancer d'autres recherches : CMS, indices techniques et état public datés, analyses
versionnées et vue par site. Le périmètre et les preuves de validation sont dans
[QUALIFICATION.md](QUALIFICATION.md). La recette humaine du premier parcours reste ouverte.

**Demande utilisateur confirmée le 22 novembre :** mettre en œuvre le tableau local,
les listes et notes, puis l'actualisation explicite. Le [guide de revue](REVIEW.md)
décrit l'interface Python locale, les limites, la reprise et les preuves de validation.
Les listes partagent les identités existantes ; une actualisation ajoute ses propres
observations sans effacer le bilan historique ni les décisions humaines.

**Demande utilisateur du 23 novembre :** poursuivre le canal direct d'entreprises par
activité et zone, en réutilisant le corpus. **Choix local réversible :** premier essai
`plombier Lyon`, dix candidats au plus. Le [guide du canal direct](BUSINESS_DISCOVERY.md)
sépare identité, activité, adresse et zone desservie, et précise le coût, les limites et
la validation. Ce secteur n'est pas une décision commerciale permanente du propriétaire.

**Priorité utilisateur du 23 novembre :** poursuivre de façon autonome pour obtenir le
plus grand corpus WordPress utile possible et construire le triage des sites cassés
en front, qui pourraient notamment avoir été compromis. Cela autorise les incréments
de découverte et d'observation publique ; une panne ne démontre pas un piratage.

**Choix locaux réversibles de la livraison 0.6 :** approfondir les fiches connues
avant de payer de nouvelles recherches ; ensuite limiter une campagne régionale aux
requêtes Grenoble, Saint-Étienne et Annecy ; présenter une vue globale de la base ; analyser
passivement le HTML conservé et permettre une inspection bornée du HTML avec deux
ressources déclarées locales maximum. La découverte réelle est consolidée et les
372 tests passent dans les deux chemins prescrits. L'inspection réelle bornée est terminée.
Le [guide croissance/front](FRONT_TRIAGE.md) sépare capacités, résultats et limites.
Le plafond financier global reste **0,10 USD**, sans recharge. Une limite technique
de **100 appels sur tout le registre**, anciens appels compris, s'applique aux nouvelles
campagnes explicites ; les anciens lots conservent leur limite de 20 appels.

**Continuation explicite du 25 novembre :** le propriétaire réaffirme l'objectif
de 50 sites WordPress avec anomalie ou une vraie indisponibilité API. Le garde
technique de la chasse active est relevé par amendement daté à 1 000 appels, choix
local permettant la poursuite demandée. Les anciens lots et le défaut des nouvelles
campagnes restent à 20/100 ; le plafond financier global de 0,10 USD et toutes les
réservations restent inchangés. Le bilan intermédiaire ne termine pas la demande.

**Livraison 0.7, choix local réversible mis en œuvre et vérifié :** rendu navigateur ciblé,
sur un à cinq sites connus, avec DOM, capture PNG et faits réseau/console datés dans
des tables distinctes. Il ne remplace ni le CMS, ni le triage HTML, ni les décisions.
L'audit des 13 WordPress `unknown` de la version 0.6 a d'abord identifié une limite
d'attributs du parseur, corrigée localement dans `front-2` sans nouveau réseau ou
fraîcheur. Ce groupe ne démontre donc pas à lui seul un besoin JavaScript.
Le [guide navigateur](BROWSER.md) consigne le périmètre, la validation et les limites.
Les constats automatiques peuvent être ajoutés en notes datées avec auteur explicite
`codex`, de manière idempotente par site/contenu/auteur. Ces notes ne qualifient pas
une relation humaine. La révision des références préserve aussi les prestations
précises et multiples : une création de configurateur ou d'intranet ne devient pas
automatiquement une création du site entier, et un titre générique « Le projet »
n'est pas utilisé comme nom commercial.

**Bilan historique 0.7 :** 424 identités, 413 candidats et 11 ambigus ; 294 identités
WordPress détectées, huit probables et 303 avec historique WordPress. Une paire
canonique prouvée ramène les détections à 293 sites après rapprochement, sans fusion
persistée. Le budget global est de 0,0114 USD décomptés pour 53 appels, sous 0,10 USD.
Le runtime a été essayé sur huit sites, avec trois cas navigateur à revoir et cinq
états indéterminés ; les 502 tests passent dans chacun des deux chemins prescrits.
Les causes, la précision du triage, la fusion d'alias et les décisions humaines restent ouvertes.

## 1. Demandes explicites

**Demande suivante :** élargir les recherches jusqu'à une cinquantaine de sites
WordPress présentant une anomalie à vérifier, ou jusqu'à l'indisponibilité réelle
de l'API, en conservant les limites persistantes. Le plan de collecte et son
compteur strict sont documentés dans [HUNT.md](HUNT.md). Ce seuil a été atteint le
25 novembre 2026 ; les
WordPress seulement probables, anciens liens isolés et refus ne constituent pas
des dossiers détectés artificiellement.

**Demande explicite du 26 novembre :** élargir encore les recherches et enrichir
la base pour les vérifications futures. Une nouvelle passe finie réutilise les
portfolios connus, puis douze villes supplémentaires et la qualification passive
des références découvertes. Ce choix local ne promet pas une couverture exhaustive,
ne filtre pas les nouveaux sites selon la présence d'une anomalie et conserve le
plafond global de 0,10 USD. Le [guide d'élargissement](CORPUS_EXPANSION.md) décrit
la configuration, les reprises, les bornes et les résultats réels de cette passe.

**Résultat réel de la passe du 26 novembre :** les douze recherches et leurs
approfondissements sont exécutés dans leurs bornes. **443 fiches supplémentaires,
dont 124 candidats WordPress détectés**, portent le corpus à **1 620 fiches / 802
WordPress détectés**, avec 20 probables conservés séparément. Les nouvelles fiches
comprennent 76 présentations ambiguës ; 170 n'ont pas encore d'observation.
Les sources et constats sont exportés, avec une liste dédiée aux nouveaux
WordPress. Le correctif d'attribution des lecteurs vidéo est validé par 728 tests
dans chacun des deux chemins. Le registre global conserve 275 appels et 0,0414 USD
décomptés, dont 0,0046 de réserves historiques. Les anciennes données humaines,
configurations et réservations restent conservées. Ce résultat augmente le socle
de revue sans démontrer exhaustivité, identité juridique ou besoin de réparation ;
voir [le bilan complet](CORPUS_EXPANSION.md).

**Nouvelle continuation demandée le 26 novembre :** analyser le corpus et élargir
la collecte intelligente à d'autres régions et métiers pour préparer les revues
de dépannage. La nouvelle passe est distincte du bilan 1 620/802 ci-dessus et du
seuil historique de 50 déjà atteint. Le [guide de cette continuation](SMART_PROSPECTING.md)
consigne ses corrections de qualité, scripts réutilisés et résultats terrain.
Les 97 nouvelles recherches Standard ont été soumises ; le registre conservateur
atteint **0,0996 USD / 0,10 USD** à 19:08 UTC, réserves historiques comprises.
La récupération, qualification et vérification des références restent en cours.
Le fournisseur répond ; le budget restant ne finance pas une recherche de plus.
Les **868 tests passent dans les deux chemins prescrits**. Les preuves de source,
refus, décisions humaines et incertitudes restent distincts des classements
automatiques ; une anomalie publique ne démontre pas une compromission.

**Nouvelle demande du 29 novembre :** continuer l'enrichissement ; le propriétaire
a placé les limites de consommation dans le compte fournisseur. Cette instruction
postérieure remplace le plafond historique pour la base explicitement amendée,
sans changer les valeurs par défaut ni effacer le registre. La limite de compte
observée est quotidienne, **0,20 USD**, et ne devient pas un plafond cumulatif.
Le [bilan de reprise](SMART_PROSPECTING.md#continuation-du-29-novembre) distingue
les 55 recherches payées récupérées, les trois nouvelles soumissions et la
qualification des sites encore en cours. Les **874 tests** passent dans les deux
chemins ; l'absence d'amendement garde le comportement financier historique.

**Complément vérifié à la reprise du 25 novembre :** une analyse explicite du cache
des pages d'agences réutilise les parseurs CMS/front/liens et publie ses constats
séparément des dossiers clients. Elle ne fabrique aucune relation, ne modifie pas
le compteur client et ne lance aucune requête ; voir `source_triage` dans
[le guide de la chasse](HUNT.md). Le bilan de précision commerciale reste ouvert.

**Continuation utilisateur du 24 novembre :** poursuivre jusqu'à disposer de résultats
consultables et de scripts de collecte/analyse pertinents. **Choix local réversible :**
approfondir encore les portfolios conservés, ajouter un contrôle de liens internes
réellement publiés et une shortlist de dossiers avec preuves. Les observations de ces
pages sont séparées du CMS de la fiche et ne créent aucune relation d'agence.
Le [guide des contrôles et dossiers](PATH_CHECKS.md) donne les bornes et les résultats
réels ; les anciens chiffres 0.7 ci-dessus restent un bilan historique daté.

- Réutiliser le dépôt créé depuis la v0 WP Public Triage.
- Travailler dans ce dépôt et un seul projet ; PhpStorm/Codex est l'environnement décrit
  par le cadrage hérité, sans imposer de changement de langage.
- Permettre à Codex de créer les skills et outils de projet qui deviennent utiles.
- Prioriser les agences proposant du développement WordPress, découvertes par zone géographique, puis leurs références et sites clients.
- Permettre ensuite une recherche directe d'entreprises susceptibles d'utiliser WordPress.
- Conserver les listes et gérer l'exploration des pages et sites.
- Séparer l'identification du CMS, des technologies et de l'état public du site des analyses de sécurité et des rapports.
- Critiquer le plan et lever ses ambiguïtés avant de le considérer comme définitif.
- Commencer par la revue et sa documentation, réalisées avant le code produit.
- Après le cadrage, implémenter le premier incrément avec un plafond de 0,10 USD et
  des modules propres et réutilisables ; la v0 est une base d'exemple, pas une architecture imposée.
- Zones proposées par l'utilisateur pour le pilote : Lyon, le Lyonnais ou
  Auvergne-Rhône-Alpes. Le premier lot est borné à Lyon par choix local réversible.
- Élargissement demandé ensuite : approfondir les références et admettre aussi les
  agences hors de Lyon dès lors qu'elles remontent dans la recherche. Leur implantation
  reste observée séparément ; le critère n'est pas leur adresse dans la ville.
- Dernière priorité : poursuivre de façon autonome la croissance du corpus WordPress
  et l'outil d'analyse des anomalies publiques du front, sans transformer ces indices
  en diagnostic de compromission.

**Demande du 2 décembre (suite) :** faciliter l'accès à une liste des sites
avec anomalies, sans les simples 404 par défaut, à partir du collecteur
existant. **Choix local réversible :** une page distincte de disponibilité
HTTP (`/anomalies`), qui lit les constats datés conservés sans relance, avec
filtre récent/ancien et 503 séparées. Cette page ne convertit pas les signaux
de sécurité en sélection commerciale ; le répertoire commercial reste
indépendant. Voir [le guide du suivi](MONITORING.md#vue-anomalies-http).

## 2. Finalité commerciale

La sortie utile est un site dont l'identité, la provenance et, plus tard, le problème public sont vérifiables. Le nombre brut de domaines ne mesure pas cette valeur.

**Priorité réaffirmée le 29 novembre :** utiliser l'enrichissement pour préparer
des dossiers de réparation WordPress exploitables. Chaque proposition doit relier
un constat public daté à son parcours d'accès publié, décrire sa portée et les
alternatives observées, puis préciser la vérification suivante. Une détection
WordPress ou une page sans signal ne suffit pas à qualifier un besoin commercial.
Le défaut technique, son impact possible et l'accord futur d'un interlocuteur
restent trois informations distinctes ; les propositions de Codex ne deviennent
pas des décisions humaines.

**Résultat vérifié à 15:40 UTC :** les deux lots ciblés ont contrôlé 16 sites et
conservé 76 observations. Douze sites présentent de nouveau un signal admissible,
portant l'inventaire courant à 19 dossiers, dont 17 issus du canal client et deux
sites d'agences. La page franchise de La Boucherie répond 500, l'entrée
d'inscription de Families 503, et plusieurs destinations contact/devis ou services
d'Aumélec 404. My Little Warung affiche deux avertissements PHP sur Commander,
sans commande exécutée. Les liens historiques non republiés restent hors de
cette réadmission ; leur absence ne démontre pas une réparation. Chez M2S, les
anciens href sont encore présents dans le HTML d'un bloc « Retour à l'Accueil » /
« Quote box », sans visibilité CSS vérifiée ; leurs destinations restent non
recontrôlées dans la couverture bornée de cette passe. La collecte et
les contrôles des nouvelles références continuent. Les résultats détaillés,
alternatives et preuves sont dans le [bilan ciblé](SMART_PROSPECTING.md#dossiers-de-réparation-prioritaires-du-29-novembre).

L'export daté de 15:49 UTC distingue **14 propositions de réparation sur sites
affichant une activité commerciale** et cinq revues séparées. Les fichiers locaux
`data/exports/qualified-repairs/dossiers.json` et `dossiers.csv` détaillent les
propositions ; `revues-separees.csv` conserve les autres cas et `recontroles.csv`
le bilan des 16 sites. Les 82 empreintes de corps vérifiées ne remplacent ni la
qualification de l'interlocuteur, ni la confirmation du besoin commercial.

**Nouvelle continuation du 29 novembre, préparée à 19:07 UTC :** le propriétaire
demande une grosse vague de collecte et d'analyse et conserve la prise de contact
avec les six sites qu'il annonce. Trois plans enregistrés préparent 78 recherches
dédupliquées, avec analyse des références et alternance entre découverte et
contrôle des nouveaux WordPress. La préparation n'est pas une soumission API ;
les résultats réels sont distingués des recherches planifiées dans le
[bilan de la grande vague](SMART_PROSPECTING.md#grande-vague-de-collecte-et-danalyse-du-29-novembre).

Deux usages commerciaux restent distincts : identifier une agence susceptible de devenir partenaire ; identifier une entreprise susceptible de demander une réparation. Le canal de découverte ne décide pas automatiquement qui sera contacté.

**Demande du 30 novembre :** suivre la collecte dans une interface et permettre
aux agents d'analyser les constats avec moins de lectures et de sorties inutiles.
L'implémentation ajoute `/monitor` au serveur local existant. Elle distingue la
présence vérifiée du travailleur, l'état du plan, les recherches récupérées, les
contrôles et les anomalies datées. Une étape enfant en pause ou un checkpoint
ancien n'est pas assimilé automatiquement à un arrêt ; une présence non vérifiable
reste inconnue. La fin des recherches ne signifie pas la fin des analyses.

Les agents disposent d'une liste paginée des dossiers courants, d'un résumé récent
avec curseur et de détails d'observation demandés explicitement. La CLI
`agent_watch` peut attendre en Python puis rendre un seul résultat utile, sans
appel de modèle. Les lectures restent sans collecte, écriture SQLite ou décision
humaine ; le curseur signifie « présenté », pas « analysé ». Ce suivi ne produit
pas de notification de fin dans le chat et ne lance pas un agent LLM autonome.
Le [guide du suivi et des agents](MONITORING.md) décrit les commandes et limites.

**Validation logicielle :** 46 tests ciblés passent. Les 950 tests complets passent
dans chacun des deux chemins prescrits (92,972 s / 93,123 s).
Vérification navigateur effectuée à 320, 390 et 1 280 pixels, sans débordement
horizontal ni erreur console : suivi réel actif, navigation vers les rapports,
preuve datée, copie des commandes et ouverture de la file. Les états de fin,
d'interruption, d'erreur et d'incertitude ont aussi été vérifiés avec des données
synthétiques dans le navigateur, sans modifier le plan réel.

L'hypothèse « les références d'agences fourniront suffisamment de besoins de réparation » doit être testée. Elles pourraient aussi surreprésenter des sites récents ou suivis. Ce biais est plausible, pas mesuré. Le canal entreprises permettra une comparaison ultérieure.

**Demande suivante du 30 novembre :** estimer le délai restant et optimiser la
pertinence des recherches à partir des résultats déjà obtenus. L'audit retrouve
82 nouveaux sites avec preuve WordPress attribuables aux références clientes H,
mais aucun des 28 dossiers stricts alors courants n'est encore attribuable à ces
références. Les anciens et nouveaux canaux restent distingués. L'estimation
prudente est de 12 à 24 heures supplémentaires pour H, avec faible confiance ;
le plan total s'enrichit et peut durer davantage.

**Choix local réversible :** comparer plus tôt trois étapes métier indépendantes
dont les résultats sont déjà récupérés, conserver le reste de la collecte et
réduire les visites inutiles. Le filtre `business-selection-7` écarte 13 profils
de tiers supplémentaires parmi les 215 résultats métier H conservés ; le filtre
de ressources évite d'explorer comme HTML les images ou documents publiés dans
les portfolios. Ni les preuves, ni les décisions humaines, ni les configurations
et quotas des enfants ne sont modifiés par ces choix. Les **968 tests passent
dans les deux chemins prescrits** ; [audit et limites](SMART_PROSPECTING.md#rendement-et-ordre-de-travail--audit-du-30-novembre).

**Demande explicite suivante du 30 novembre :** préparer le passage sur VPS avec
Coolify et htpasswd ; gérer campagnes, revérifications, exports pour agents,
identifiants de fournisseurs et limites depuis une véritable interface web.
Les incidents PHP/5xx et les redirections à qualifier doivent être distingués des
404 mineures qui ne justifient pas une prise de contact selon le propriétaire.

**Implémentation vérifiée :** la console `/` complète le corpus `/corpus` et le
suivi `/monitor`. Les tâches sont persistées, puis exécutées par un worker
distinct du serveur HTTP avec le verrou existant. Les campagnes historiques
reprennent leurs manifestes via du code versionné, sans script Python dans les
données. Les exports JSONL/CSV et preuves optionnelles disposent d'un manifeste
daté avec empreintes ; les secrets et réponses de compte fournisseur sont exclus.
Le coffre chiffré ne renvoie que l'état des accès. DataForSEO est connecté ; les
autres fournisseurs proposés sont explicitement limités au stockage de clés.
Les plafonds journaliers UTC s'ajoutent au cadre financier conservé ; leur
atteinte diffère la reprise sans abandonner la campagne.

Le rapport courant contient six dossiers PHP/5xx prioritaires et 22 dossiers
404 mineurs, sans modifier son compteur strict de 28. Les redirections restent
des revues sans verdict de compromission. Les **1 082 tests passent dans les
deux chemins prescrits** et l'image Docker a passé un essai réel de sauvegarde
des clés, export, authentification et redémarrage avec conservation des données,
sans appel fournisseur. Le [guide VPS](DEPLOYMENT.md) décrit les paramètres et
la migration ; la cible Coolify/VPS et le domaine restent à fournir pour le
déploiement distant. La disponibilité locale ne vaut pas une mise en ligne VPS.

**Unification demandée ensuite le 30 novembre :** la console, le corpus et le
suivi partagent désormais navigation, en-tête, couleurs, typographie et composants.
Les liens mènent aux incidents classés de la console ; les rapports exportables
restent disponibles séparément. Les filtres, fiches, listes, notes, preuves et
commandes agents existants sont conservés. Le suivi explique les parcours
publics et la mise en file des nouvelles campagnes pendant les contrôles.

Le tableau du corpus utilise une projection légère des mêmes faits ; les
historiques détaillés restent dans les fiches et les exports. Sur 4 748 sites,
la réponse passe de 362,5 Mo à 4,5 Mo. La résolution des copies de cache évite
un scan global des corps HTML, en conservant les vérifications URL/date/empreinte.
**Limite observée :** l'agrégation interne complète prend encore environ
27 secondes avant projection ; cette livraison ne prétend pas l'avoir remplacée
par une liste paginée ou un cache incrémental.

Les **1 091 tests passent dans les deux chemins prescrits** ; les 18 cas de
navigation à 320, 390 et 1 440 px passent également. La reprise après interruption
conserve la même tâche, avec ses manifestes et ses limites. La collecte locale
est active et cette unification n'ajoute aucune campagne de découverte.

**Accélération demandée ensuite le 30 novembre :** le réglage global de 1 à 4
visites de sites distincts simultanées est implémenté, avec défaut 1 pour les
bases existantes. Un seul orchestrateur conserve les tâches et leurs preuves ;
les téléchargements s'exécutent dans des processus bornés. Les quotas GET sont
partagés, avec admission avant démarrage et réservations atomiques avant chaque
tentative. Les API fournisseur et les campagnes restent sous le même scheduler.
Les mêmes hôtes, refus, dates, plafonds et reprises sont préservés.

La validation synthétique utilise les vrais processus et réservations SQLite,
sans réseau extérieur : quatre attentes artificielles prennent 0,745 s à une
visite, 0,337 s à deux et 0,175 s à quatre. Cela démontre le chevauchement des
attentes, pas un gain garanti sur la durée complète des campagnes. Les **1 119
tests passent dans les deux chemins prescrits**. Le [bilan des pilotes](SMART_PROSPECTING.md)
propose trois campagnes comparables ; aucune n'est lancée automatiquement.

**Demande suivante du 30 novembre, mise en œuvre :** plafond de 20 pages par
site pour les nouveaux contrôles, avec cinq pages par défaut. Le plafond global
et le défaut de création sont distincts. Les revérifications de parcours ont
un choix explicite de profondeur ; les contrôles déjà enregistrés gardent leur
configuration. GET, durée, profondeur de liens, cadence et budgets API ne sont
pas relevés.

Les nouvelles campagnes gérées enchaînent la découverte et une phase de parcours
sur leurs propres provenances WordPress actives. La valeur choisie est transmise
aux enfants persistants, avec leurs quotas, sans recréer les recherches lors
d'une reprise. Une sélection vide ne visite pas le reste du corpus. Les exclusions
humaines et les limites sont conservées, y compris après interruption.

Le suivi distingue désormais les pages réellement en cours de traitement, la
limite de simultanéité et la dernière observation reçue. Les tâches sont cherchées
uniquement dans les lots du manifeste courant ; l'affichage ne déduit pas deux
tâches actives du seul réglage à deux. **1 148 tests passent dans les deux chemins
prescrits**, et le plafond 20/défaut 5 ainsi que le nouveau récapitulatif sont
vérifiés dans l'interface locale.

**Demande suivante du 30 novembre, mise en œuvre :** utiliser DataForSEO par
secteur et par fonction du site, sans imposer une ville. La console propose
secteur, réservation, devis, commande, inscription/adhésion, hypothèse
WooCommerce et une sonde PHP fixe. Les six premiers réutilisent Google Organic
Standard avec deux requêtes exactes ; le preset PHP conserve son moteur de
sélection spécialisé et sa majoration. L'aperçu des mots-clés et du coût des
soumissions ne contacte pas le fournisseur.

La France et la langue française sont des paramètres de recherche, distincts
de l'adresse, de l'activité et du CMS observés. Les nouveaux profils conservent
le parcours persistant, les provenances, les exclusions, les budgets partagés
et les contrôles de pages existants. Business Listings et Domains by Technology
sont étudiés, **non connectés**. Les exemples et tarifs vérifiés figurent dans
[le guide de prospection](SMART_PROSPECTING.md#profils-dataforseo-sans-ville-obligatoire--incrément-du-30-novembre).
Le rendement commercial des nouveaux profils reste à mesurer sur des essais
comparables ; aucune campagne payante supplémentaire n'est lancée pour la
validation de cet incrément.

**Demande suivante du 30 novembre :** connecter les deux API étudiées, Business
Listings et Domains by Technology. **Choix local mis en œuvre :** deux nouveaux
types de campagne nationaux dans la même console, avec onze catégories métier
vérifiées et les sélections WordPress/WooCommerce. Une campagne demande une page
de 1 à 100 résultats, 50 par défaut, sans pagination automatique. L'aperçu
gratuit expose le filtre et le coût maximal de la requête ; les mêmes accès,
registres et limites s'appliquent, sans nouvelle autorisation financière.

Les indications datées du fournisseur sont des provenances de découverte,
distinctes du CMS et de l'identité observés sur les pages publiques. Le canal
d'entreprises et les contrôles de parcours existants sont réutilisés, avec
leurs plafonds, refus, exclusions et reprises. Les exports limités à un site
ou une campagne incluent désormais leurs découvertes et contextes d'origine,
sans ajouter les autres découvertes d'un lot partagé. La conservation et les
conditions documentées sont précisées dans
[les sources de découverte](DISCOVERY_SOURCES.md) et
[le guide de prospection](SMART_PROSPECTING.md).

## 3. Principales faiblesses du plan initial

| Sujet | Risque | Traitement proposé |
| --- | --- | --- |
| Acquisition | La v0 demande des URL sources ; elle ne trouve pas encore des agences à partir d'une région. | Définir et tester une source réelle avant de déclarer la découverte automatisée terminée. |
| Stockage des résultats | Une API techniquement adaptée peut ne pas autoriser la base durable souhaitée. | Choisir le fournisseur après vérification de ses droits, de sa couverture et de son coût réel. |
| Géographie | Une page « agence WordPress Lyon » peut désigner une zone commerciale, pas une implantation. | Séparer zone de recherche, établissements observés et zones desservies. |
| Agence WordPress | Le CMS du site vitrine de l'agence ne prouve pas sa prestation. | Rechercher une offre ou une référence WordPress ; analyser ensuite chaque site client séparément. |
| Extraction | Un portfolio peut passer par plusieurs pages internes ou ne proposer aucun lien sortant. | Explorer quelques pages pertinentes et conserver les références non résolues. |
| Attribution | Un lien externe peut être un fournisseur, un réseau social, une démonstration ou un partenaire. | Exiger le contexte du lien et une relation typée ; conserver l'ambiguïté. |
| Actualité | Une ancienne référence peut pointer un domaine vendu, migré ou repris par un autre prestataire. | Conserver les dates et revérifier l'identité actuellement servie. |
| Répétitions | Plusieurs agences ou villes peuvent conduire au même site. | Une identité partagée et plusieurs provenances, sans écrasement des relations. |
| Sécurité | Confondre panne, version vulnérable et piratage fausse la qualification. | Produire des analyses distinctes et conserver leurs preuves et limites. |
| Autonomie de Codex | Multiplier les skills, scripts jetables et services ralentit le projet. | Code réutilisable pour le produit ; skills seulement pour les procédures récurrentes de développement. |

## 4. Segmentation géographique proposée

Utiliser des lots de recherche définis par pays, langue, zone, villes et type de cible. La région sert à organiser les lots ; les requêtes sont suffisamment précises pour être évaluables, par exemple ville + prestation.

**Proposition utilisateur :** commencer par Lyon, le Lyonnais ou Auvergne-Rhône-Alpes.
**Choix local réversible :** retenir Lyon comme premier lot pour vérifier le parcours
sur une zone limitée. Pour ce lot, utiliser Lyon, France, langue française ; distinguer
les agences implantées dans la commune de celles qui revendiquent seulement la desservir.
Le bassin lyonnais puis Auvergne-Rhône-Alpes sont des élargissements possibles,
à découper ensuite en lots. Leurs limites ne sont pas assimilées à celles de la commune
ou de la Métropole de Lyon, et leur couverture n'est pas promise par le pilote.

**Demande utilisateur du 21 novembre :** inclure les agences qui remontent sur la
recherche même si elles ne sont pas implantées à Lyon. La politique `search_relevance`
de l'extension et des nouveaux lots requiert une offre WordPress sourcée, sans exiger une adresse lyonnaise.
La politique historique `observed_address` du premier lot reste dans son bilan ; elle
n'est pas réécrite rétroactivement. Une page SEO par ville est une revendication de
service, pas une adresse. Une implantation inconnue reste inconnue.

**Choix local réversible :** explorer les références publiées sans filtre géographique
sur le client. Sa localisation est une information séparée, éventuellement inconnue.
Approfondir d'abord les résultats déjà acquis, sans nouvelle recherche facturable,
avant les nouvelles recherches bornées par ville. Grenoble, Saint-Étienne et Annecy
sont un découpage local réversible pour le nouvel incrément autorisé ; ils ne constituent
ni une couverture de la région ni une décision de marché exclusive du propriétaire.

Défaut proposé pour le canal entreprises : vérifier un établissement dans la zone. Ne pas déduire sa localisation d'une adresse IP, d'une extension de domaine ou du seul terme de recherche. Distinguer siège et établissement lorsque cela devient utile.

L'outil ne doit pas promettre un recensement exhaustif. Les sources et requêtes produisent un échantillon dont la couverture doit être décrite.

## 5. Parcours prioritaire

1. Définir un lot de recherche et ses limites.
2. Obtenir des agences candidates depuis une source réelle configurée ou un import explicitement présenté comme tel.
3. Vérifier les indices d'implantation et de prestation WordPress, en conservant les inconnus.
4. Repérer les pages de références, réalisations et études de cas.
5. Parcourir les fiches pertinentes dans un budget défini.
6. Extraire les liens vers les sites et leur contexte ; conserver les noms/logos sans URL dans une file de résolution distincte.
7. Dédupliquer les identités sans perdre les provenances ni fusionner abusivement les sites.
8. Enregistrer les relations et les preuves ; permettre la revue et l'export.
9. Enrichir les sites retenus avec CMS et technologies datés, puis triage passif des
   anomalies publiques, sur les mêmes observations et identités.

La qualification WordPress de l'agence repose sur une offre explicite ou une prestation
de projet explicitement liée à WordPress, avec source et extrait. Une mention générique
dans un article, le CMS de son site ou le CMS actuel d'un client ne suffisent pas.
Conserver séparément `offre observée`, `indice ambigu` et `non observé`, avec revue humaine.

Une référence sans lien n'autorise pas à inventer un domaine à partir du nom de l'entreprise. Une recherche secondaire éventuelle doit être bornée, sourcée et pouvoir conclure « ambigu ».

Une référence peut porter sur du SEO, de la publicité, une identité graphique ou une intervention ponctuelle. Distinguer « cité au portfolio » de « création du site explicitement revendiquée ». La nature de la prestation et sa date restent inconnues en l'absence de preuve ; aucune de ces relations n'établit automatiquement la maintenance actuelle.

## 6. Architecture actuelle et extensions proposées

**Demande utilisateur :** un seul projet avec collecte commune et persistance.
**Choix locaux réversibles mis en œuvre :** Python et CLI, SQLite et exports JSON/CSV,
sans interface Web initiale. Les modules sont importables et les commandes s'exécutent
avec `python3 -m wp_public_triage`. Ces choix rendent provenance et reprise vérifiables ;
ils ne valent pas validation d'une architecture définitive. Ne créer des services indépendants qu'en présence
d'un besoin démontré.

| Composant | Responsabilité |
| --- | --- |
| Sources de découverte | Produire des candidats et leur provenance ; un connecteur réel au départ. |
| Explorateur commun | Télécharger les pages selon une politique de visite, avec limites, cache et motifs d'échec. |
| Extraction de références | Proposer des relations agence–site à partir des pages observées. |
| Base et suivi de tâches | Identités, listes, historique, reprises, budgets et décisions humaines. |
| Identification technique | CMS, technologies et état public, avec preuve et niveau d'incertitude. |
| Triage front passif | Disponibilité observée, messages d'erreur et indices faibles à revoir, sans cause ou compromission affirmée. |
| Observation navigateur facultative | Exécuter une page dans un contexte isolé et borné ; conserver un autre profil daté, sans remplacer l'observation HTML ou le CMS. |
| Analyses de sécurité ultérieures | Rapprochement documenté avec des vulnérabilités connues ; tests actifs dans un périmètre autorisé séparé. |
| Revue et rapports | Présenter les données communes ; ne pas recrawler par défaut ni maintenir une base parallèle. |

Séparer le moteur d'exploration, qui visite les pages, de la revue des résultats.
La CLI et les exports suffisent à la recette initiale ; une petite interface locale
est maintenant ajoutée à la demande du propriétaire pour faciliter cette revue.

**Modules implémentés :** `collection` pour le transport et les échéances ; `dataforseo`
pour le fournisseur ; `references` pour les propositions d'attribution ; `storage` et
`schema.sql` pour les identités, tâches et budgets ; `pipeline` pour découverte, import
et exploration ; `reporting` et `exporting` pour les vues et exports ; `cli` pour les
commandes ; `technology`, `qualification` et `site_reporting` pour l'analyse passive
versionnée et sa vue par site. `analyze_page` et les règles de diagnostic de la v0 restent disponibles,
sans nouvelle analyse de sécurité dans le pilote.

**Nouvelle livraison implémentée et vérifiée :** `growth` pour les portfolios déjà connus, `corpus`
pour la vue globale sans fusion d'alias, `front_analysis` pour les règles passives et
une orchestration d'inspection réutilisant le collecteur commun. La CLI et l'interface
lisent les mêmes observations et décisions ; aucune seconde base n'est créée.

**Version 0.7 livrée :** `browser_runtime`/`browser_worker` pour le contexte de rendu
isolé et son transport intermédiaire ; `browser_analysis` pour les règles pures ;
`browsing` pour stockage, reprise, faits et captures. Dépendances facultatives dans
l'environnement local du dépôt, sans installation globale ou nouvel accès payant.
La suite finale passe 502 tests dans chacun des deux chemins prescrits, avec Chromium
isolé sur fixtures sans réseau cible, interface ordinateur/mobile, lectures strictement
sans écriture et jobs UI en processus CLI dédié vérifiés. Le bilan terrain 0.7 est
consigné dans [le guide navigateur](BROWSER.md).
La sélection globale peut réunir des sites de plusieurs lots/canaux dans un seul
contrôle borné (`render`, `inspect` ou `refresh`). Les plafonds sont communs et la
provenance reste attachée à chaque site ; les sous-sélections enfants ne gagnent pas
de contexte supplémentaire. L'export sépare les fiches actuelles du corpus et les
observations exactes du contrôle choisi.

Le nouveau parcours nécessite Linux/Unix avec `fork` et `fcntl`, sans dépendance externe.
La base par défaut est `data/triage.sqlite3`, les exports `data/exports/<lot>/` ; ces
fichiers restent locaux. Le plafond financier de 0,10 USD est partagé par tous les lots
de la même base. Les lots historiques gardent un plafond technique de 20 appels ; les
nouvelles campagnes explicites disposent de 100 appels maximum, calculés sur le même
total global, sans effacer les anciens appels. Ce quota local n'est pas celui du fournisseur.
Les réservations indéterminées restent comptées et les appels échoués ne sont pas répétés automatiquement.
Les 300 GET, 10 minutes cumulées par lot, 60 secondes par tâche, 1 Mio par réponse,
8 pages par agence, jusqu'à 5 fiches et 5 sites clients par agence et profondeur 2
bornent le pilote initial. L'extension explicite autorise 20 pages, 12 fiches, 12 URL
clients et profondeur 3, tout en conservant 300 GET et 10 minutes par lot. Les limites
atteintes restent visibles, sans promesse de couverture exhaustive.

La collecte commune partage observations, comptage, erreurs et échéances. Elle ne signifie
pas autoriser les POST ou identifiants API sur les sites visités : adaptateur fournisseur
sur hôte fixe avec ses méthodes nécessaires ; visites des pages en GET, sans session ni
identifiants, avec protections DNS/IP/TLS/redirections préservées. Les robots non
interprétables sont désormais refusés et les échéances bornent les processus de collecte,
y compris DNS et lectures lentes. L'audit conserve le constat initial antérieur à ces corrections.

Les exports et la revue réutilisent les observations sans trafic réseau. Reprendre un
lot ne refait pas ses tâches terminées. `extend` crée un lot borné à partir des résultats
exactement conservés, avec lien vers leur lot et appel fournisseur d'origine. Il
réutilise les observations directes récentes, y compris les refus, avec leur date et
expiration originales ; l'extraction est réévaluée selon le rôle de la page. La fenêtre
du cache de l'extension est de 48 heures pour réutiliser le pilote de la veille ; les
autres lots utilisent 24 heures par défaut. Un cache n'est pas une nouvelle observation
du site à la date de l'extension. Une inspection ou actualisation ajoute son lot et ses
dates ; elle ne réécrit pas les résultats historiques. Dans la vue globale, une copie
de cache sans analyse ne masque pas sa source analysée si le lien de réutilisation,
l'URL, la date et l'empreinte prouvent qu'il s'agit de la même réponse. Une nouvelle
collecte bloquée ou non analysée reste au contraire la dernière observation.

**Approfondissement 0.7 par choix explicite :** `grow --new --entry-policy
proven_reference_urls` prend comme entrée des URL de fiches déjà prouvées par les
observations conservées et recale leur profondeur à zéro dans ce nouveau lot. Les
arêtes vers les pages et dates historiques restent attachées ; aucune visite
intermédiaire n'est inventée. Cette politique ne s'applique pas silencieusement à une
reprise et ne fait aucun appel fournisseur ; ses GET, temps et quotas restent bornés.
L'option `--completion-policy stop_at_client_quota`, elle aussi réservée à `--new`,
arrête les GET de fiches au quota choisi (40 par défaut) d'identités clientes nouvellement
observées, refus compris. Ce nombre n'est ni un total de nouvelles découvertes ni un
compte de WordPress confirmés. Le travail restant est conservé et le lot reste `limited` ;
`resume` n'ajoute pas de quota. La politique `collect_backlog` reste disponible et
inchangée sur les lots historiques.
Le nouveau lot peut abaisser son quota avec `--client-quota N` (1 à 40, défaut 40),
notamment pour un reliquat limité. Cette option exige aussi `--new` ; aucun changement
de quota n'est appliqué à une reprise.

## 7. Objets métier à préserver

Ce sont des concepts à maintenir ; ils n'imposent pas un schéma SQL définitif.

| Objet | Rôle |
| --- | --- |
| Organisation | Agence, entreprise ou autre acteur ; rôles non exclusifs. |
| Site | Unité d'observation technique stable, distincte de l'organisation. |
| URL et alias | Adresses observées, chemins, redirections et regroupements justifiés. |
| Relation | Référence de portfolio, réalisation revendiquée, propriété déclarée, maintenance déclarée, relation non résolue. |
| Preuve | URL source exacte, extrait/contextualisation, date, méthode et éventuellement empreinte. |
| Lot et tâche | Périmètre de recherche, source, paramètres, progression et résultat de l'exécution. |
| Observation | Résultat daté sur une URL et un profil, avec limites de couverture. |
| Liste et revue | Sélections de fiches existantes et décisions humaines persistantes. |

Une organisation peut exploiter plusieurs sites ; un site peut être cité par plusieurs agences. Les listes référencent ces objets, elles ne les copient pas.

La fusion des identités est une décision distincte de la découverte. Ne pas fusionner systématiquement tous les sous-domaines ou tous les sites d'une plateforme. Un domaine enregistré aide au regroupement, mais ne prouve ni identité commune ni autorisation de visiter tous ses sous-domaines.

**Limite vérifiée de la consolidation 0.7 :** Vinothentik existe sous deux IDs stables
452/454 avec une redirection canonique 301 racine→racine prouvée, alias 66. Le compteur
294 WordPress détectés désigne des identités exactes ; le rapprochement de cette seule
paire donne 293 sites dans ce groupe. Aucune fusion persistée ni indépendance canonique
universelle n'est déclarée. Préserver sources, relations et décisions avant toute fusion explicite.

Préserver première découverte, dernière observation et périodes des relations connues. Une nouvelle analyse ne doit pas effacer une opposition, un rejet humain ou un contact déjà effectué.

### Minimum du premier stockage — recommandation de mise en œuvre

| Ensemble | Données minimales à conserver |
| --- | --- |
| Lot et recherche | Identifiant, canal, zone demandée (texte et identifiant géographique si disponible), pays/langue, requêtes exactes et paramètres, fournisseur, version de configuration, limites, date UTC, coût et statut. |
| Résultat fournisseur | ID de requête/tâche, rang/type, URL exacte, titre/extrait nécessaires si conservation permise, date, lien vers le lot et restrictions de conservation applicables. |
| Organisation et site | Identifiants distincts, nom observé et source ; rôles non exclusifs ; adresses/implantations sourcées et zones revendiquées distinctes. Organisation exploitante d'un site encore inconnue tant qu'elle n'est pas établie. |
| URL et observation | Href brut, URL résolue exacte, URL demandée/finale, chaîne de redirection, profil, date, statut HTTP/erreur, troncature, empreinte et couverture. Clé normalisée séparée ; ne pas supprimer la preuve originale. |
| Référence et attribution | Agence déclarante, page portfolio, fiche projet, nom/logo et lien sortant, extrait de contexte, nature/date de prestation si explicite, site/organisation cible ou inconnus, méthode/version d'extraction et état de revue. |
| Preuve | Chaîne résultat de recherche → agence → portfolio → fiche → lien ; dates de chaque observation, extrait relisible et localisateur dans la page, empreinte de la réponse. Les maillons absents restent indiqués, sans être inventés. |
| Tâche et revue | Étape, URL, tentatives, prochain essai, échéance, compteurs, erreur et statut ; décision humaine datée, auteur et motif séparés des observations automatiques. |

La référence n'est pas obligatoirement une fiche intermédiaire : conserver le parcours
réel, y compris un lien directement publié sur la page de réalisations. Une référence
sans URL doit pouvoir exister sans créer artificiellement un site. Un lien peut suffire
à identifier un site candidat, sans identifier avec certitude son organisation exploitante.

**Choix local réversible :** identité technique prudente par origine observée au départ,
avec URL distinctes ; regroupements `www`/sans `www`, HTTP/HTTPS et domaines différents
seulement sur indices explicites, en gardant alias et historique. Un domaine enregistré
n'est jamais une clé d'organisation. Un hébergement à chemins partagés peut exiger
des sites distincts par chemin : en cas de doute, séparer les candidats pour revue.
Une redirection externe est un alias possible à revoir, pas un ordre de visite ou de fusion.

Une observation possède plusieurs preuves entrantes. La relance d'une même tâche ne
recrée pas ses arêtes de provenance ; une nouvelle actualisation ajoute des observations
datées. Insérer résultat, preuves et état terminé de tâche dans une transaction.
Une tâche en cours interrompue est récupérable ; ne pas relancer silencieusement une
requête payante à résultat incertain après timeout. La marquer `résultat indéterminé`
et comptabiliser son coût possible avant un éventuel nouvel essai.

Pour le pilote, garder les preuves textuelles nécessaires et les réponses autorisées
comme données inertes locales ; rétention du brut proposée à 30 jours maximum, sous
réserve des droits de la source. Ne pas inventer ce droit pour une source restrictive.
Les métadonnées/preuves autorisées restent attachées au corpus ; les bases, caches,
secrets et sorties ne sont pas versionnés. Les fixtures versionnées restent synthétiques
ou explicitement autorisées.

## 8. Politiques d'exploration

Les trois usages réutilisent le transport, mais n'ont pas le même parcours :

- Références d'agence : liens internes pertinents, fiches de projets puis adresses des clients ; profondeur bornée.
- Identification technique : petit échantillon de pages choisies, réutilisation des observations disponibles.
- Vérification d'anomalie : URL concernée et profils nécessaires, avec budget distinct.

Conserver des raisons d'échec précises : refus explicite, indisponibilité, challenge, réponse robots non interprétable, portfolio JavaScript, absence de références, référence sans domaine. Ce ne sont pas des équivalents de « aucun client » ou « site sain ».

Prévoir reprises, délais de nouvelle tentative, plafond de retries, durée globale des tâches et consommation par source. Un serveur lent ne doit pas bloquer indéfiniment tout le lot.

Le rendu navigateur est un complément ciblé dont le bénéfice reste à mesurer. Les
pages et preuves restent des données inertes dans la revue ; l'exécution JavaScript
est limitée au contexte isolé du mode de rendu explicite. Respecter les conditions
de conservation et borner la rétention des contenus bruts.

## 9. Triage public autorisé et sécurité séparée

Séparer trois sorties : état de fonctionnement, indices publics de compromission, correspondances potentielles avec une base de vulnérabilités.

**Demande utilisateur mise en œuvre dans le nouvel incrément :** trouver les fronts
qui méritent une revue. `unknown` signifie que la couverture ne permet pas de conclure ;
`no_signal` que les règles étroites n'ont rien relevé ; `needs_review` qu'une preuve
précise doit être examinée. Aucun de ces états ne certifie un site sain ou piraté.
La lecture HTML et, sur une sélection explicite, deux ressources déclarées locales
par page ne vérifient pas le rendu, l'exécution JavaScript, les interactions ou les
redirections conditionnelles. Voir [les règles et faux positifs](FRONT_TRIAGE.md).

Une empreinte de version incertaine, une extension détectée sans version ou un paramètre d'asset ne suffit pas à établir qu'une faille s'applique. Une correspondance de version ne démontre pas une exploitation.

La prospection s'appuie sur l'observation publique. Un audit actif avec tests supplémentaires est un autre mode, attaché à un périmètre et une autorisation explicites. Ne pas le laisser se déclencher comme effet secondaire de la découverte régionale.

Les rapports sont des vues sur les observations et preuves. Une première fiche de provenance est utile avant même l'existence d'un rapport de sécurité.

## 10. Critères du premier jalon utile

- Chaque domaine exporté possède une URL source, un contexte de référence et une date.
- Les références ambiguës restent identifiables et ne deviennent pas automatiquement des clients vérifiés.
- Un même site trouvé dans deux lots conserve les deux provenances.
- Une actualisation enrichit l'historique ; une reprise ne duplique pas les mêmes relations ni preuves.
- Une interruption permet une reprise sans tout recommencer.
- Une collecte bloquée est distinguée d'une absence de résultat.
- Un import manuel et une découverte automatisée réelle sont clairement distingués dans le bilan.
- Le bilan rapporte domaines uniques attribués, diversité des agences contributrices, motifs d'échec, temps de revue et coût par résultat utile.

## 11. Décisions et validation restante

| Statut / décision | Recommandation ou choix retenu | Impact / ce qui manque |
| --- | --- | --- |
| **Demande utilisateur : DataForSEO et plafond de 0,10 USD** | Standard normal, profondeur 10, budget global persistant ; aucune recharge. | Bilan 0.7 : 53 appels, 0,0074 USD confirmés + 0,004 USD réservés = 0,0114 USD décomptés. Bilans historiques conservés ; [résultat consolidé](BROWSER.md). |
| **Choix local réversible : quota technique des nouvelles campagnes** | 100 appels par défaut calculés sur le total de la base, contrôles et récupérations gratuits inclus ; anciennes limites conservées. La chasse du 25 novembre est explicitement amendée à 1 000 appels. | Le plafond financier global reste 0,10 USD. Ce garde local n'est ni un quota fournisseur ni une preuve de panne ; [historique et motif](HUNT.md). |
| **Demande utilisateur : agences hors de Lyon admises et croissance autonome** | Toute agence pertinente remontant peut être explorée, offre WordPress et implantation séparées ; clients sans filtre géographique. | Portfolios connus et campagnes régionales exécutés ; les lots, premières observations et candidats déjà connus restent distingués dans le bilan. |
| **Choix local réversible 0.6 : vue globale et front HTML** | Une fiche par site_id, toutes les provenances et décisions ; HTML et deux ressources déclarées locales au plus pour l'inspection. | Réduire les doublons sans fusionner les alias et présenter les cas à revoir. Aucun verdict de compromission ; ce profil n'exécute pas JavaScript. |
| **Choix local réversible 0.7 mis en œuvre : rendu facultatif** | Un à cinq sites connus, navigateur isolé, GET protégés, DOM/PNG/réseau/console datés et stockés séparément. | Recette réelle bornée validée ; les preuves complètent le CMS et l'état HTML sans les remplacer. Refus et ressources bloquées restent des limites, pas des pannes induites. |
| **Décision ouverte : preuve terrain de précision du triage** | Comparer sur cas confirmés sains et cassés, puis revue humaine des alertes. | Les tests synthétiques valident le logiciel ; ils ne mesurent pas faux positifs, faux négatifs ni rentabilité. N'empêche pas l'incrément borné. |
| **Recommandation différée : contact commercial** | Choix par dossier, indépendant de la provenance. | N'empêche pas découverte et stockage ; à préciser avant toute prospection. |
| **Choix local réversible : extraction** | Règles explicables, pas de modèle ni navigateur au premier incrément. | Mesurer les cas non résolus avant d'ajouter coût et complexité. |

La configuration et le plafond sont établis ; l'ancien refus n'empêche plus la recherche.
Le lot terrain démontre la chaîne de provenance et la reprise ; il ne mesure ni l'exhaustivité
ni la rentabilité commerciale. Le bilan distingue `processing_finished` de `acceptance.met`,
qui requiert aussi une décision humaine sur une référence avec site cible observable.
La réanalyse conserve les anciennes extractions et propositions, avec des appréciations
automatiques distinctes des décisions humaines. Lyon reste la provenance du pilote ;
les nouvelles villes sont des requêtes distinctes dans une campagne bornée, sans
contrainte d'implantation de l'agence.
La revue humaine du corpus reste à faire.

**Résultat consolidé historique 0.7 :** 413 candidats et 11 ambigus, 294 identités WordPress
détectées et huit probables. Parmi les trois cas navigateur à revoir, le filtre
WordPress historique isole ACL26 : une URL de service HTTP 404, avec preuves WordPress
conservées sur d'autres URL. Aucun état de panne de tout le site ou de compromission
n'est établi. Le runtime est opérationnel dans sa recette bornée ; reprises, intégrité,
preuves et limites sont dans [le bilan 0.7](BROWSER.md). Le [bilan 0.6](FRONT_TRIAGE.md)
reste historique. Les deux anciennes échéances sans GET restent de cause précise inconnue.

**Poursuite réelle du 25 novembre, 15:48 UTC :** le même registre et la même chasse
comptent 46 sites WordPress distincts avec anomalie publique datée, dont cinq sites
d'agences. Les constats sont surtout des liens ou pages manquants ; six sites ont
une réponse 5xx sur une URL et un autre expose des avertissements PHP sur son
entrée de commande. La cause et l'impact fonctionnel restent à confirmer. Les
rapports conservent type, portée et preuves, avec un CSV d'une ligne par site.
Les 681 tests passent depuis les deux chemins prescrits. La cible de 50 reste en
cours, avec 0,021 USD engagés ; [guide et bilans de la chasse](HUNT.md).

**Objectif numérique atteint le 25 novembre à 18:52:39 UTC :** la chasse s'arrête
automatiquement à **50 sites WordPress distincts avec anomalie publique sourcée**
(45 dossiers du corpus, cinq sites d'agences). 40 concernent des pages manquantes,
sept des réponses 5xx et trois des avertissements PHP visibles ; 38 dossiers
n'ont qu'une URL signalée. Le seuil ne signifie ni 50 sites indisponibles ni 50
infections ou besoins de nettoyage. Le budget conservateur final est de
**0,0342 USD / 0,10 USD**, pour 225 appels, réserves historiques incluses.
Les 714 tests passent dans les deux chemins prescrits, avec audit indépendant des
nouveaux cas et intégrité SQLite vérifiée. Les exports de 50 sites / 71 URL,
la portée du cas KingHome et les améliorations différées sont détaillés dans le
[bilan de chasse](HUNT.md). L'objectif de collecte est atteint ; précision terrain,
recette humaine, impact fonctionnel et valeur commerciale restent à établir.

## 12. Sources de référence

La [comparaison des sources](DISCOVERY_SOURCES.md) regroupe les liens officiels
effectivement consultés pour cette revue, leur date et leurs limites. Le contrôle de
la prise en charge des skills et les lectures effectives sont consignés dans
[l'audit](AUDIT.md). Les autres liens techniques du README v0 restent des références
héritées, sans nouvelle validation de leurs tarifs ou de leurs conditions pendant cet audit.

## 13. Reprise et ordonnanceur local — 1 décembre 2026

**Demande explicite du propriétaire :** reprendre après le relèvement des limites
dans l'interface et DataForSEO, et permettre aux recherches de progresser pendant
les parcours de sites. Les campagnes observées avaient épuisé la durée de leurs
lots publics ; leur source API avait déjà terminé. Le bouton proposé par
l'interface ne permettait pas de sortir de l'état terminal `limited`.

**Choix local mis en œuvre :** une continuation explicite crée un lot fini pour
les pages restantes admissibles. Les lots précédents, leurs compteurs, tentatives,
refus et preuves restent conservés. Le plafond de pages porte sur toute la lignée,
avec les limites actuelles éventuellement plus basses. La recherche payante n'est
pas répétée. Une continuation sans page admissible est refusée avec un motif.

Un seul orchestrateur reste propriétaire de la base. Il limite les tours publics
gérés à huit pages et peut préparer les sources API d'autres campagnes pendant
les téléchargements publics déjà lancés. Soumission Standard, attente et lecture
des résultats sont persistantes ; les phases API ne créent pas un deuxième pool
public ni un budget supplémentaire. Les écritures et analyses restent successives.
Les connexions HTTP de réservation et les actions UI n'exécutent plus la maintenance
du stockage à chaque ouverture ; le démarrage conserve cette maintenance.

Le [guide du suivi](MONITORING.md#continuer-après-une-limite-et-suivre-les-deux-files)
décrit les états et les limites de cette séparation. La recette complète et la
reprise réelle sont consignées dans la roadmap ; ce changement reste local et
ne constitue pas un déploiement VPS.
