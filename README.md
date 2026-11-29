# WP Public Triage

Outil Python de découverte et de qualification de sites pour une activité de réparation
WordPress. Le premier parcours recherche des agences autour d'une ville, examine leurs
références et conserve les sites clients candidats avec leurs preuves dans SQLite.

**Priorité utilisateur du 23 novembre 2026 :** augmenter le corpus de sites WordPress
et repérer les anomalies publiques utiles à une réparation, avec progression autonome
par lots bornés. Les agences hors de la ville recherchée restent admises ; leur CMS
ne sert jamais de preuve de leur offre WordPress.

**Poursuite du 26 novembre :** analyser le corpus, élargir les régions et les
métiers, et contrôler les parcours publics des nouveaux WordPress. Le seuil
historique de 50 dossiers est déjà atteint ; cette passe conserve le plafond
global de **0,10 USD**. Le [guide de prospection ciblée](docs/SMART_PROSPECTING.md)
décrit les scripts, les reprises, les preuves et les mesures en cours. Dans le
tableau local, `/reports/repairs` présente les vérifications prioritaires ; les
dates du rapport font foi pour l'état des constats.

**Continuation du 29 novembre :** les limites de consommation configurées par
le propriétaire dans le compte fournisseur font désormais foi pour la base
courante (limite quotidienne observée : **0,20 USD**). Le plafond de 0,10 USD reste
le défaut sans amendement explicite ; les anciens coûts et réservations ne sont
pas remis à zéro. Les recherches déjà payées sont récupérées et les nouvelles
références sont prioritaires sur le recontrôle complet des anciennes fiches.
Voir [la reprise et ses résultats](docs/SMART_PROSPECTING.md#continuation-du-29-novembre).

**Bilan du 24 novembre : 505 identités, dont 493 candidates et 12 ambiguës ;
349 identités WordPress détectées (+55), huit probables et 358 avec historique
WordPress.** La paire canonique déjà prouvée ramène les 349 détections à 348 sites
après rapprochement, sans fusion persistée. Deux approfondissements ont observé
80 sites auparavant non observés, sans nouvel appel API. Le coût décompté reste
**0,0114 USD sur 0,10 USD**, réserve historique comprise.

**Nouveau : contrôles des liens internes et dossiers de revue.** La commande
`check-paths` parcourt au plus cinq pages publiées par site ; `shortlist` produit
un rapport HTML autonome, CSV et JSON réunissant alertes et notes attribuées.
Ouvrir [`data/exports/shortlist/index.html`](data/exports/shortlist/index.html)
pour les cinq premiers dossiers réels. Le tableau ajoute un filtre et les preuves
des liens internes sans remplacer l'historique HTML/CMS/navigateur.
Voir [commandes, bornes et résultats terrain](docs/PATH_CHECKS.md).

**Objectif historique atteint le 25 novembre : 50 dossiers WordPress avec anomalie
publique sourcée.** Le tableau conserve ce suivi daté et un filtre dédié. La commande
`python3 -m wp_public_triage anomalies` exporte le compteur strict, distinct de la
shortlist historique. Voir [exécution, reprise et limites de la recherche](docs/HUNT.md).

**Version 0.7 livrée le 24 novembre 2026 :** la base compte **424 identités**, dont
**413 candidats et 11 présentations ambiguës**. Elle conserve **294 identités WordPress
détectées et huit probables** ; une paire canonique prouvée ramène le premier groupe
à **293 sites après rapprochement**, sans fusion des données. L'historique WordPress
conserve 303 identités. Les CSV sont dans `data/exports/all/`.

Le rendu navigateur facultatif est opérationnel sur une sélection bornée, avec PNG
et faits DOM/réseau/console séparés du HTML et du CMS. La recette réelle porte sur
14 observations de huit sites : trois cas à revoir, cinq autres sites au rendu
indéterminé. Parmi les WordPress historiques, seul ACL26 reste dans ce filtre : une
URL de service répond 404, sans panne globale ou piratage démontré. Le budget global
est de **0,0114 USD sur 0,10 USD**, réserve historique comprise.
Voir [les preuves, limites et 502 tests de la livraison](docs/BROWSER.md).

**Bilan de la version 0.6 :** approfondissement des portfolios connus, nouvelles
recherches WordPress par ville et triage passif du front. La vue **Tous les sites**
réunit les canaux dans une identité commune, avec toutes les provenances, listes,
notes et décisions. Les présentations ambiguës restent signalées séparément.
Voir [le parcours croissance et triage front](docs/FRONT_TRIAGE.md) pour les commandes,
les limites et l'état de validation. La base contenait **114 sites candidats**, dont
**87 WordPress détectés et six probables**, plus quatre présentations ambiguës séparées.
Le coût global décompté était de **0,009 USD sur 0,10 USD**, réserve historique comprise.

Une inspection réelle de dix sites et vingt ressources déclarées locales a terminé
sans signal d'anomalie parmi les règles prises en charge. Le triage global comptait
92 `no_signal` et 26 `unknown` : ni bon rendu ni absence de piratage certifiés.

Les parcours précédents ont démontré découverte réelle, références, persistance,
qualification CMS, revue et canal direct d'entreprises. Leurs bilans datés restent dans
les guides ci-dessous. Leur validation humaine et le rendement commercial restent ouverts.
Une panne ou une déclaration suspecte produit une observation à revoir, jamais une
conclusion automatique de piratage.

- [Consignes](AGENTS.md)
- [Cadrage, statuts et limites](docs/PROJECT.md)
- [Roadmap et critères de recette](ROADMAP.md)
- [Rapport de livraison et preuves de validation](docs/IMPLEMENTATION.md)
- [Qualification passive et vue par site](docs/QUALIFICATION.md)
- [Tableau local, listes et actualisation](docs/REVIEW.md)
- [Croissance du corpus et triage du front](docs/FRONT_TRIAGE.md)
- [Rendu navigateur ciblé, preuves et limites](docs/BROWSER.md)
- [Contrôles des liens internes et dossiers utiles](docs/PATH_CHECKS.md)
- [Découverte directe d'entreprises](docs/BUSINESS_DISCOVERY.md)
- [Élargissement du corpus du 26 novembre](docs/CORPUS_EXPANSION.md)
- [Prospection ciblée et vérifications prioritaires](docs/SMART_PROSPECTING.md)
- [Sources et résultat de l'essai DataForSEO](docs/DISCOVERY_SOURCES.md)
- [Audit initial de la v0](docs/AUDIT.md)
- [Commandes historiques de diagnostic](wp_public_triage/README.md)

## Installation et accès API

Python 3.10 ou supérieur, sans dépendance externe pour le socle découverte/HTML. Le parcours borné nécessite
Linux/Unix avec `fork` et `fcntl` : les processus fils imposent les délais, le verrou
empêche deux exécutions concurrentes d'un même registre.
Le rendu JavaScript facultatif utilise Playwright dans `.venv`, le cache navigateur
du projet et des protections Linux supplémentaires ; [installation et limites](docs/BROWSER.md).

À la racine du dépôt, renseigner les valeurs de [API Access](https://app.dataforseo.com/api-access)
dans `.env.local`, exclu de Git :

```dotenv
DATAFORSEO_LOGIN=identifiant_api
DATAFORSEO_PASSWORD=mot_de_passe_api
```

Le mot de passe API est distinct du mot de passe du compte. Le fichier est lu comme
configuration inerte, sans expansion de variables ni exécution shell ; des variables
d'environnement de même nom peuvent remplacer ses valeurs. Ne pas copier les
identifiants dans la conversation, les exemples ou les rapports. Sur un autre checkout,
copier le modèle vide `.env.example` vers `.env.local`.
Voir [l'authentification officielle](https://docs.dataforseo.com/v3/auth/).

Le propriétaire a autorisé l'implémentation et un plafond de **0,10 USD sur le crédit
d'essai de 1 USD**, sans recharge. Le registre financier est commun à tous les lots
**dans la même base** : conserver `data/triage.sqlite3` pour préserver les compteurs.
Changer ou supprimer cette base ne transfère pas les autorisations et ne constitue
pas une manière de recommencer le budget. Un plafond quotidien peut aussi être fixé
côté fournisseur dans [API Settings](https://dataforseo.com/help-center/limit-my-payments).

## Commandes

Depuis la racine du dépôt. La base par défaut est `data/triage.sqlite3` ; l'option globale
`--db PATH`, si nécessaire, se place avant la commande.

Ouvrir le tableau local :

```bash
python3 -m wp_public_triage serve
```

Puis ouvrir `http://127.0.0.1:8765`. Le tableau lit les preuves existantes ; une collecte
exige une action explicite sur les sites sélectionnés. La vue globale conserve les
lots de découverte comme sources et superpose leurs observations datées. Les notes et listes ne
remplacent pas les décisions humaines sur chaque relation agence–client.
Si un ancien serveur local est déjà ouvert, l'arrêter dans son terminal puis relancer
la commande pour charger la version **0.7** ; recharger le navigateur seul ne remplace
pas le processus Python en cours.

Augmenter le corpus et qualifier le front :

```bash
python3 -m wp_public_triage grow IDENTIFIANT_LOT_PARENT
python3 -m wp_public_triage discover-wp --cities Grenoble Saint-Étienne Annecy
python3 -m wp_public_triage front all
python3 -m wp_public_triage inspect IDENTIFIANT_LOT_PARENT --sites ID_SITE_1 ID_SITE_2
python3 -m wp_public_triage export all
```

`grow` réutilise les résultats fournisseur acquis et les références conservées, sans
recherche API. `discover-wp` crée ou reprend des recherches Standard bornées par ville.
`front all` analyse uniquement les observations déjà enregistrées ; `inspect` collecte
les URL clientes sélectionnées et au plus deux ressources déclarées locales par page,
avec le transport protégé commun. Aucun rendu JavaScript, test actif de sécurité ni
verdict de compromission. Voir [les bornes et la reprise](docs/FRONT_TRIAGE.md).
L'export global sépare WordPress détecté, probable et historique. Un ancien WordPress
dont le front répond maintenant en erreur reste retrouvable, avec ses dates distinctes.

Rendu navigateur ciblé et relecture locale de ses preuves :

```bash
python3 -m wp_public_triage render all --sites ID_SITE_1 ID_SITE_2
python3 -m wp_public_triage browser all
python3 -m wp_public_triage resume IDENTIFIANT_LOT_NAVIGATEUR
```

Le rendu est une visite distincte, limitée à cinq sites connus. Il ne remplace ni les
états HTML/CMS ni les décisions humaines ; une ressource bloquée reste une limitation.
`render all`, `inspect all` et `refresh all` acceptent une sélection de sources
différentes, avec un seul lot et des plafonds communs ; chaque site garde sa provenance.
Voir [la recette bornée 0.7 et les règles prudentes](docs/BROWSER.md).

Conserver un constat daté attribué à Codex, sans décider d'une relation :

```bash
python3 -m wp_public_triage note ID_SITE --body-file chemin/constat.txt --actor codex --once
```

`--once` réutilise le même contenu pour ce site et cet auteur. L'auteur reste visible
dans la fiche ; une note automatique n'est pas une validation humaine.

Actualisation explicite et reprise en CLI :

```bash
python3 -m wp_public_triage refresh IDENTIFIANT_DU_LOT --sites ID_SITE_1 ID_SITE_2
python3 -m wp_public_triage resume IDENTIFIANT_LOT_ACTUALISATION
```

Limites : 10 sites déjà connus, 60 GET, 3 minutes, 30 secondes par tâche. Aucun appel
DataForSEO ; les refus récents restent conservés pendant 48 heures.

Découvrir directement des entreprises dans une zone :

```bash
python3 -m wp_public_triage business --city Lyon --activity plombier
```

Une requête Standard, dix sites candidats maximum, trois pages par site ; le budget
global de 0,10 USD reste partagé avec les lots précédents. Le quota technique de ce
parcours historique est de 20 appels comptés sur le registre commun. La ville
dans la recherche ne prouve pas une adresse. Les annuaires sont conservés comme sources
écartées, sans devenir des entreprises. La commande reprend le lot de même ville et
activité par défaut ; `--new` crée explicitement une autre recherche. `resume` et
`reextract` choisissent le parcours correspondant au type du lot.

Une nouvelle campagne directe peut demander explicitement le quota technique 100,
sans relever le plafond financier ni modifier un lot historique :

```bash
python3 -m wp_public_triage business --city Grenoble --activity plombier --max-api-calls 100
```

Une limite différente de celle d'un lot existant exige une nouvelle campagne explicite,
pas une modification silencieuse à la reprise. Voir [le guide du canal direct](docs/BUSINESS_DISCOVERY.md).

Par défaut, `pilot` reprend le dernier lot de la ville et conserve sa configuration
et son registre. À la création d'un lot, le mode par défaut est `standard` :

```bash
python3 -m wp_public_triage pilot --city Lyon --max-cost-usd 0.10
```

Lancer une nouvelle recherche Standard explicitement avec `--new` :

```bash
python3 -m wp_public_triage pilot --new --city Lyon --search-mode standard --max-cost-usd 0.10
```

Un nouveau lot partage toujours le plafond des lots précédents dans la même base.
Le choix `--search-mode standard|live` s'applique à sa création ; une reprise conserve
le mode du lot existant. Le premier pilote Standard ne soumet qu'une requête, avec
priorité normale, profondeur de dix résultats et résolution GoTo demandée explicitement.
La soumission coûte au maximum 0,0006 USD selon le tarif retenu. La liste des tâches
prêtes et la récupération sont gratuites, mais chaque appel compte dans le plafond
technique de vingt appels des lots historiques. La campagne explicite `discover-wp`
utilise un plafond de 100 appels sur le même total de la base, anciens appels inclus ;
elle ne remet aucun compteur à zéro et ne relève pas le plafond financier de 0,10 USD.
Le traitement est différé ; l'attente et le polling sont bornés.
Le mode Live reste disponible, mais ses URL GoTo non résolues restent des preuves
en attente de résolution, jamais des identités d'agences.

Examiner un lot et reprendre ses tâches disponibles :

```bash
python3 -m wp_public_triage status
python3 -m wp_public_triage status IDENTIFIANT_DU_LOT
python3 -m wp_public_triage resume IDENTIFIANT_DU_LOT
```

Une reprise ne répète pas les recherches échouées ou indéterminées et ne refait pas les
pages terminées. Elle conserve les compteurs de requêtes, de coût et de durée. Une
nouvelle recherche exige un nouveau lot, dont le coût partage le même plafond global.
Les lots historiques restent consultables : `693b21c7f087` conserve le refus initial
avant validation du compte ; `9373ec2e0507` conserve la recherche Live et ses liens GoTo.
Le lot Standard `2b0ecec52f77` a ensuite été soumis pour la suite de la recette réelle.

Approfondir les résultats d'un lot existant, sans nouvelle recherche API :

```bash
python3 -m wp_public_triage extend 2b0ecec52f77
```

`extend` crée un nouveau lot et affiche son identifiant ; `resume` reprend ensuite cet
identifiant en cas d'interruption. Les résultats de recherche conservent leurs dates,
requêtes et liens vers l'appel fournisseur d'origine. Les pages directes de moins de
48 heures, refus compris, sont réutilisées avec leur date originale. L'extension
privilégie portfolios et fiches, avec 20 pages, 12 fiches et 12 URL clients maximum par
agence, profondeur 3. Les plafonds restent 300 GET et 10 minutes pour ce lot ; la limite
financière est commune à la base. `extend --help` permet de réduire ces bornes.

Si des URL de fiches déjà prouvées restent hors de la profondeur héritée, créer un
nouveau lot avec cette politique explicite :

```bash
python3 -m wp_public_triage grow IDENTIFIANT_LOT_PARENT --new --entry-policy proven_reference_urls --completion-policy stop_at_client_quota
```

La profondeur repart de l'URL de fiche connue ; l'arête et les observations historiques
restent attachées. Aucun appel API, URL ou visite intermédiaire inventée. `resume`
conserve ensuite cette politique et ses quotas.
La politique `stop_at_client_quota` arrête les nouveaux GET au quota choisi (40 par
défaut) d'identités clientes nouvellement observées, refus compris ; le lot reste `limited` s'il reste
du travail. Les tâches et liens sont conservés. `collect_backlog` reste disponible
pour poursuivre les fiches après le quota et n'est pas modifié sur les anciens lots.
Ces deux options de politique exigent `--new` ; une reprise ne reçoit aucun quota nouveau.
`--client-quota N`, également réservé à `--new`, permet de réduire ce quota de 1 à 40
(40 par défaut), par exemple `--client-quota 10` pour un dernier reliquat. Une reprise
conserve la valeur choisie et ne peut pas la modifier.

**Demande utilisateur :** les agences présentes dans la recherche peuvent être retenues
même hors de Lyon. Cette politique `search_relevance` n'invente pas d'adresse lyonnaise :
l'offre WordPress et l'implantation restent deux observations distinctes. Elle s'applique
aussi aux nouveaux lots ; les configurations historiques sont conservées.

Importer des URL sources explicites, sans recherche Web par le fournisseur :

```bash
python3 -m wp_public_triage import --input chemin/vers/agences.txt
```

Le fichier contient une URL par ligne ; lignes vides et commentaires `#` ignorés.
L'import reste identifié comme tel et ne valide pas le critère de découverte automatique.

Revoir une relation puis exporter un lot, sans nouvelle collecte :

```bash
python3 -m wp_public_triage review IDENTIFIANT_RELATION --decision accepted --reason "Référence et identité actuelle examinées"
python3 -m wp_public_triage export IDENTIFIANT_DU_LOT
python3 -m wp_public_triage export IDENTIFIANT_DU_LOT --out chemin/vers/export
```

Les autres décisions sont `rejected` et `ambiguous`. Chaque décision possède un motif
et une date ; les propositions automatiques et les relances ne remplacent pas cet historique.

Réévaluer une extraction à partir des pages déjà enregistrées, sans nouvelle requête :

```bash
python3 -m wp_public_triage reextract IDENTIFIANT_DU_LOT
```

L'historique conserve les extractions et propositions antérieures. Les exclusions
automatiques restent distinctes des décisions humaines ; le CSV de revue ne reprend
que les propositions encore actives, le JSON garde aussi les anciennes preuves.

Identifier CMS, technologies et état public depuis les observations clientes du lot :

```bash
python3 -m wp_public_triage qualify IDENTIFIANT_DU_LOT
```

Cette commande est entièrement locale : aucun appel API, aucune nouvelle visite, aucun
identifiant chargé. Les analyses sont conservées par observation/version et réutilisées
à la reprise. `--out chemin/vers/export` permet de choisir le dossier des résultats.
Les marqueurs décrivent la réponse à sa date d'observation ; un CMS inconnu ne devient
pas « non-WordPress », et HTTP 200 ne certifie pas le bon fonctionnement du site.

## Résultats et limites

Les exports par défaut sont dans `data/exports/<identifiant_du_lot>/` :

| Fichier | Usage |
| --- | --- |
| `summary.json` | État des tâches, compteurs, limites et critères d'acceptation. |
| `agencies.csv` | Candidats agences, site, indices d'offre WordPress et d'implantation avec sources, zone recherchée et politique géographique. |
| `corpus.json` | Agences, références, décisions et graphe de provenance, sans HTML brut. |
| `references.csv` | Revue des références avec URL exacte, ancre, contexte, source et date ; formules neutralisées. |
| `sites.csv` | Une ligne par site du lot : agences, décisions, CMS avec état d'incertitude, indices locaux/externes, couverture et dates. |

Les URL, pages intermédiaires, alias possibles et preuves multiples sont conservés.
Un lien de portfolio décrit une revendication publiée ; il ne démontre pas une
maintenance actuelle. Le CMS du site de l'agence ne qualifie pas son offre WordPress.
La localisation observée est distincte de la zone recherchée : ce pilote utilise un
ciblage moteur **France**, avec **Lyon dans la requête**, puis des indices d'adresse.

Limites du pilote historique : 20 appels API au total dans le registre, plafond de 0,10 USD ;
300 GET par lot, robots et redirections compris ; 8 pages par agence, jusqu'à 5 fiches
et 5 sites clients à observer par agence, profondeur interne 2 ; 60 secondes par tâche,
10 minutes cumulées par lot, réponses de 1 Mio maximum. Les réservations financières
indéterminées restent comptées. Refus, challenges et réponses robots non interprétables
sont conservés comme limites ; ils ne deviennent pas des résultats vides concluants.
Le rendu JavaScript, les analyses de sécurité et l'envoi commercial sont hors de ce parcours.

`processing_finished` signifie que le traitement disponible est terminé ; `acceptance.met`
exige aussi un parcours issu de la recherche automatique, une offre WordPress sourcée,
une référence revue et un site client observable. La politique initiale `observed_address`
exige en plus une adresse dans la zone ; `search_relevance` l'observe sans l'exiger.
Les fixtures logicielles ne prouvent pas cette réussite sur le Web réel.

## Vérifications et organisation du code

```bash
python3 -m unittest discover -s wp_public_triage/tests -v
```

La suite finale **0.7** a exécuté **502 tests** avec succès dans chacun des deux
chemins de `AGENTS.md` (48,467 s et 48,390 s), sans erreur, warning ou test ignoré,
dont Chromium isolé réel sur fixtures sans réseau cible. Syntaxe JavaScript, interface
sur ordinateur 1440 px et mobile 390 px sans débordement, reprise et intégrité SQLite
ont été vérifiées. Le bilan est dans [le guide navigateur](docs/BROWSER.md).
Les rapports du [premier parcours](docs/IMPLEMENTATION.md)
et de la [qualification passive](docs/QUALIFICATION.md) consignent les preuves.
Cette suite a été étendue pour la [revue et l'actualisation](docs/REVIEW.md).
Les tests couvrent notamment les protections réseau, l'attribution, les doublons, la conservation
des preuves, les budgets concurrents, la reprise et les exports. La couverture du Web,
le rendement commercial et la précision terrain des détecteurs restent non validés.
La recette historique 0.6 et ses 372 tests restent consignées dans
[le bilan croissance/front](docs/FRONT_TRIAGE.md).

Les responsabilités réutilisables sont séparées dans `collection`, `dataforseo`, `discovery`,
`references`, `storage` et `schema.sql`, `pipeline`, `reporting`, `exporting`, `cli`.
`technology` identifie les empreintes passives ; `qualification` persiste les analyses
et `site_reporting` construit la vue du lot par identité de site.
`growth` approfondit les références connues, `corpus` réunit les provenances et
`front_analysis` porte les règles de triage passif ; les commandes réutilisent le transport
et le stockage existants. Voir [l'état de recette](docs/FRONT_TRIAGE.md).
Le rendu facultatif ajoute `browser_runtime`/`browser_worker`, l'analyse pure
`browser_analysis` et l'orchestration persistante `browsing`, sur la même base.
La v0 conserve ses commandes de diagnostic et partage le transport protégé ; elle n'est
pas la structure imposée au nouveau parcours. Bases, caches, exports et secrets restent
locaux et exclus du suivi Git.
