# Observation du rendu navigateur — version 0.7

**Demande utilisateur :** continuer l'outil de découverte WordPress et d'analyse des
fronts cassés. **Choix local réversible :** ajouter un rendu ciblé d'URL déjà connues,
en complément du HTML et de l'inspection de deux ressources de la version 0.6.

**Statut au 24 novembre 2026 : runtime opérationnel, recette réelle bornée validée.**
Le moteur, la persistance, l'analyse pure, les commandes et l'interface sont intégrés.
Les 502 tests ont été exécutés dans les deux chemins prescrits ; les résultats réels
ci-dessous sont distincts des fixtures et du cache HTML.
L'historique de la [livraison 0.6](FRONT_TRIAGE.md) reste conservé.

## Pourquoi une nouvelle observation distincte

Le rendu charge une page et ses ressources autorisées, puis conserve DOM visible,
géométrie, erreurs de console/JavaScript, décisions réseau et capture PNG. Il s'agit
d'un autre profil et d'une autre date : le résultat ne remplace pas la page HTML,
son CMS, son triage, les relations d'agence ou les décisions humaines.

L'audit en lecture seule des 13 WordPress dont le front HTML était `unknown` a montré
**une limite du parseur, aucun refus ou squelette JavaScript démontré**. Les 13 réponses
étaient HTTP 200, complètes, avec du texte visible : onze contenaient de longs tracés
SVG, une un attribut `iframe.srcdoc` et une un `script.src` en `data:`. Le parseur
déclassait la page entière lorsqu'un attribut dépassait 4 096 caractères.

`front-2` ignore les attributs hors de son périmètre sans décoder ou exécuter leur
contenu. Les attributs réellement utilisés pour contexte, visibilité et URL restent
bornés ; en cas de dépassement critique, la couverture reste inconnue. Taille, nombre
de nœuds, profondeur et autres protections ne sont pas relevés.
Une vérification pure sur ces mêmes 13 réponses produit `no_signal`, sans nouvelle
collecte ni nouvelle fraîcheur. Cela ne démontre pas le rendu de ces sites.

## Environnement facultatif du projet

Les commandes de découverte, qualification et revue restent utilisables avec Python
et sa bibliothèque standard. Le rendu utilise l'environnement local `.venv` et le
fichier [requirements-browser.txt](../requirements-browser.txt), sans installation globale :

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-browser.txt
PLAYWRIGHT_BROWSERS_PATH=.cache/playwright .venv/bin/python -m playwright install chromium
```

Le chemin du navigateur est local au projet. Le moteur exige Linux, un utilisateur
non root, un namespace réseau distinct et la sandbox Chromium. Si ces protections
ou l'environnement ne sont pas disponibles, il s'arrête sans abaisser les protections.
La tâche reste reprenable ; aucun abonnement ou service payant n'est ajouté.

## Commandes et interface

```bash
python3 -m wp_public_triage render IDENTIFIANT_LOT_PARENT --sites ID_SITE_1 ID_SITE_2
python3 -m wp_public_triage render all --sites ID_SITE_1 ID_SITE_2
python3 -m wp_public_triage resume IDENTIFIANT_LOT_NAVIGATEUR
python3 -m wp_public_triage browser all
python3 -m wp_public_triage browser IDENTIFIANT_LOT_NAVIGATEUR --reanalyze
python3 -m wp_public_triage export all
```

`render` est une nouvelle visite explicite : un à cinq sites déjà présents et une URL
cliente déjà observée par identité. Il ne reçoit pas d'URL arbitraire et ne découvre
pas de nouvelle agence. `all` accepte des sites de lots ou canaux différents : un seul
lot est créé, avec les mêmes plafonds partagés et la provenance propre à chaque site.
Cette sélection globale est aussi disponible pour `inspect all` et `refresh all`.
Un sous-lot enfant reste limité aux sites et contextes de sa sélection parente.
Une nouvelle commande `render`
crée un nouveau lot ; pour reprendre sans nouveaux quotas, utiliser `resume` avec
l'identifiant créé.

`browser` relit les captures persistées sans navigateur, réseau ou analyse implicite.
L'option `--reanalyze` calcule seulement les versions d'analyse manquantes sur ces
captures. Les anciennes versions et leurs dates restent conservées.

Dans le tableau local, sélectionner au plus cinq sites puis **Observer le rendu JS**.
Le filtre **Tous les rendus JS** et le bloc **Rendu navigateur** distinguent ce profil
du triage HTML. La fiche présente les preuves, ressources et capture PNG disponibles.
Un serveur déjà ouvert doit être redémarré pour charger la version 0.7 ; le seul
rechargement du navigateur ne met pas à jour le processus Python.

## Collecte et limites

Le navigateur s'exécute dans un processus avec namespace réseau séparé et sandbox.
Il n'a aucun accès direct au Web : les requêtes autorisées passent par un intermédiaire
du projet qui utilise le collecteur protégé et le registre persistant des GET.
Les règles DNS/IP publiques, TLS, robots, redirections, taille et délais restent actives.

Les méthodes autres que GET, formulaires, frames, workers, popups, téléchargements
et WebSockets ne deviennent pas des visites supplémentaires. Les feuilles CSS,
scripts, images et polices peuvent provenir d'autres hôtes publics ; tous passent
par le même transport protégé et ses contrôles robots. Les appels `fetch`/XHR sont
limités aux GET de l'origine autorisée. Une navigation principale supplémentaire
hors de la liste de documents autorisés reste bloquée. Les ressources refusées ou
omises par la politique limitent la couverture, sans prouver une panne du site.
Les réponses fournies au moteur sont bornées et les scripts de la page s'exécutent
uniquement dans ce contexte isolé, sans identifiants fournisseur ou session utilisateur.

Un garde-temps autonome peut arrêter le seul groupe de processus du worker si son
parent ne le nettoie plus : durée restante bornée à 60 secondes, puis au plus deux
secondes de nettoyage. Il vérifie groupe, session et namespace séparés, et s'annule
en fin normale. Un test Chromium en boucle JavaScript, avec transport simulé et
parent fermé, a vérifié cet arrêt sans toucher le processus appelant ou un témoin
indépendant. Cette protection ne détermine pas la cause d'une panne du site.

| Borne | Politique |
| --- | --- |
| Lot | 1 à 5 sites connus, 300 GET et 600 secondes cumulées. |
| Site | 60 secondes, 80 GET et 12 Mio cumulés de corps de réponse au maximum ; 1 Mio par réponse, compteurs du lot prioritaires. |
| Capture DOM | 20 000 éléments, 32 000 caractères de texte, 40 titres et 30 images maximum. Une limite atteinte réduit la couverture. |
| Événements | 160 faits réseau maximum ; une réponse de cache ou une redirection peut produire un événement sans nouveau GET. |
| Cache robots | Privé au rendu, valable 60 secondes, borné à 80 origines ; règles, refus et cadence par hôte restent respectés. |
| Capture PNG | Image bornée, stockée localement avec chemin autorisé, empreinte et date d'expiration. |
| Profil | Vue ordinateur 1280 × 900, capture du viewport, session neuve et animations réduites ; aucun parcours ni rendu mobile du site cible. |
| Coût API | Aucun appel DataForSEO ; le budget financier global de 0,10 USD n'est pas relevé. |

Un refus récent de moins de 48 heures reste respecté avec sa date et sa provenance.
Une erreur plus récente ne constitue pas une preuve de rétablissement. Reprendre un
lot conserve tâches terminées, tentatives, temps et GET consommés ; les quotas ne
sont pas recréés. Si l'environnement est indisponible avant rendu, aucune observation
de navigateur n'est inventée.

**Évolution `browser-3` vérifiée :** le chargement réseau dispose d'une échéance
plus courte que la limite totale, afin de réserver une tranche pour relever le DOM
et produire le PNG. Les plafonds de temps, GET et octets ne sont pas relevés ; si des
ressources restent incomplètes, le profil conserve son état partiel et ses limites.
Une capture obtenue ainsi n'est pas présentée comme un chargement complet. Les
observations des moteurs précédents restent conservées avec leur version et leur date.
La réserve vaut le minimum de 8 secondes, la moitié du temps total et le maximum
de 3 secondes ou 20 % de ce temps : **8 secondes réservées pour un rendu de 60 s**.
Les redirections déjà reçues peuvent être rejouées en mémoire sans nouveau GET.

**Correction `browser-4` vérifiée :** la capture conserve aussi `document_url`.
Un PNG n'est pas attribué au site si le document principal n'a pas été reçu, ou si
le navigateur affiche `about:blank`/un écran interne d'erreur. Les anciens artefacts
sans document principal reçu sont masqués ; ils ne prouvent pas un écran blanc du site.
Une vraie réponse HTTP 404/500 reste un fait daté indépendant de la disponibilité du PNG.

## Interprétation prudente

L'analyse `browser-analysis-3` traite les faits de la capture sans relancer de navigateur,
ouvrir de fichier, exécuter de code ou transformer le texte global en faux HTML.
Elle conserve le contexte éditorial des titres : un exemple de tutoriel ou un article
ne doit pas devenir un message d'erreur du site hébergeant ce contenu.

| État | Sens |
| --- | --- |
| `unknown` | Capture partielle, limitée, refusée ou insuffisante, sans autre fait indépendant justifiant une revue. Les ressources bloquées par nos règles ne démontrent pas un front cassé. |
| `no_signal` | Aucun signal des règles bornées ; cela ne valide ni les interactions, ni les formulaires, ni le bon fonctionnement complet. |
| `needs_review` | Une preuve précise mérite une revue. Une demande de navigation externe ou un statut d'erreur du document principal peut être établi même si le rendu reste partiel ; le problème et sa cause restent à confirmer. |

Les corroborations prises en charge sur une capture complète sont volontairement
étroites : page sans contenu visible et exception JavaScript locale attribuée ; image
visible non chargée avec une vraie réponse image HTTP 404/410/5xx ; large débordement
horizontal comme indice faible ; titre ou H1 déclarant une erreur, maintenance ou
défiguration hors contexte éditorial. Une maintenance peut être prévue et une mise
en page débordante peut être volontaire.
L'indice de page vide exige aussi des compteurs explicitement nuls pour images,
fonds CSS, SVG, canvas et vidéos ; l'absence de texte ne suffit pas à exclure une
page graphique. Un compteur manquant ne devient pas une preuve d'absence.

Une erreur de publicité, de suivi, une simple ligne `console.error`, une image hors
écran/en chargement ou un blocage décidé par notre politique ne produit pas de
diagnostic de panne. Les erreurs de page et de console restent des faits consultables.
Il n'existe aucun score de piratage et aucun rapprochement automatique de vulnérabilité.

**Fait distinct de l'état de rendu :** une demande datée de navigation du document
principal vers un autre hôte peut produire le signal faible
`external_main_navigation_requested`, même sur une capture partielle. La règle exige
`document`, `is_main_frame=true`, méthode GET, décision `policy_blocked` et date
`requested_at` avec fuseau. Les alias `www`, frames, popups et simples requêtes
`fetch` ne sont pas assimilés à cette navigation. La destination n'est pas visitée.

Ce signal décrit la demande reçue avant blocage, sans l'attribuer automatiquement
à JavaScript, à une intention malveillante ou à une compromission ; une migration
légitime reste possible. Le rendu conserve son état partiel et sa couverture inconnue.
`requested_at` est la date d'intention, pas celle d'une réponse distante. Les anciennes
captures sans cette date ne reçoivent aucune preuve de navigation inventée.

**Autre fait indépendant du rendu :** `main_document_http_error` conserve une vraie
réponse HTTP 404/410/5xx du document principal, méthode GET, décision `fetched`, sans
erreur de transport et avec date de réponse valide. Le résumé porte sur cette URL,
sans conclure à l'état des autres pages ou à une cause. Les robots, sous-ressources,
403/refus et erreurs réseau ne sont pas assimilés à cette panne observée.

Une demande principale plus récente HTTP 200 écarte un ancien 500 dans la même capture.
Les états partiels, limites et raisons de couverture restent conservés ; l'observation
HTML plus ancienne et sa qualification CMS ne sont pas écrasées. Les versions d'analyse
précédentes restent dans l'historique après la réanalyse locale.

## Données et preuves

Les tâches et arêtes conservent le parent, le site, l'URL et l'observation HTML d'origine.
`browser_observations` stocke capture et dates ; `browser_analyses` conserve les
résultats par observation et version. Le rendu n'écrit pas dans `observations`,
`technical_analyses`, les revendications ou les revues humaines.

Les corps CSS/JS/images et le HTML brut ne sont pas copiés dans la base navigateur.
Les faits réseau conservent URL, méthode, type, statut, taille, empreinte, date et décision.
Les PNG locaux sont servis uniquement depuis le dossier d'artefacts autorisé, avec
contrôle du format, de l'empreinte et de l'échéance. Les bases, artefacts, exports,
environnement et cache du navigateur restent hors Git.

La conservation des PNG est de **30 jours**. Une capture réutilisée garde l'échéance
de sa source, sans prolongation. La purge intervient à l'ouverture en écriture,
à la maintenance ou au démarrage du serveur ; les GET de revue restent strictement
en lecture seule et masquent le lien expiré sans déclencher de purge. L'empreinte,
les faits et les analyses restent consultables. Une réponse partielle en échec DNS/TLS ne lève pas un refus récent :
seul un document réellement reçu en HTTP 200 sans erreur établit le rétablissement.

Les exports d'un lot de contrôle distinguent le **contexte actuel du corpus** des
**données exactes du contrôle choisi**. Les fiches sélectionnées et leurs vraies
relations gardent les lots de découverte d'origine ; les rubriques propres au profil
conservent séparément les observations datées du contrôle. Dans l'export d'un lot
navigateur, `browser` reste limité à ce lot et sa capture n'est pas remplacée par une capture
ultérieure. Les relations commerciales et sources d'autres lots ne sont pas
réattribuées artificiellement au lot de contrôle.

## Notes de qualification attribuées

Une contradiction d'identité ou d'activité peut être consignée sans décider d'une
relation d'agence et sans déclarer de piratage :

```bash
python3 -m wp_public_triage note ID_SITE --body-file chemin/constat.txt --actor codex --once
```

Le fichier est du texte UTF-8 inerte. `--once` réutilise une note du même site, avec
le même contenu validé et le même auteur ; un autre contenu ou auteur reste distinct.
L'auteur est affiché dans la fiche. Une analyse ajoutée par Codex porte ainsi
`actor=codex`, sans être présentée comme une décision humaine.

**Cas réel conservé localement :** le site 243, référence VertEvent, possède la note
Codex n°1. La référence observée n°710 présente une activité liée aux vélos, tandis
que la page cliente observée n°774 porte un titre de casino (« Avis TipTop Casino »).
La note conserve sources, dates et empreintes ; elle a été produite depuis les
preuves existantes sans nouvelle collecte. C'est une contradiction d'activité à
qualifier, dont la cause reste inconnue : migration, réattribution du domaine ou
compromission ne sont pas départagées. Aucune revue humaine ni confirmation de
piratage n'a été créée.

**Autre note automatique :** la note n°2, d'auteur `codex`, porte sur l'opérateur de
« Plombier Grenoble SAM » (site 480). L'accueil déclare une marque et une adresse à
Grenoble ; les mentions légales désignent un éditeur dont le siège est à Marseille.
Les observations 1109 et 1115 et la source légale sont conservées dans la note.
Une marque différente de la raison sociale ou un établissement distinct du siège
peuvent être légitimes : cela ne certifie ni un établissement ni une intermédiation.
Le rôle de l'opérateur reste à qualifier ; aucune exclusion ou décision humaine
n'est ajoutée par cette note.

## Validation de cette livraison

Les tests ciblés de l'analyse pure et du front sont verts : absence d'I/O, non-mutation
des captures, erreurs tierces sans alerte, couverture insuffisante, ressources réellement
en erreur, dates, géométrie, contexte éditorial et limites.
Les tests d'orchestration passent, dont refus suivi d'erreur de transport,
expiration non prolongée, purge du PNG avec empreinte conservée et retrait du lien expiré.
Une régression avec Chromium réel et transport simulé a consommé toute la fenêtre
réseau puis conservé DOM et PNG en 7,8 secondes sous un plafond total de 10 secondes.
Elle ne constitue pas une collecte de site cible ni une mesure de précision terrain.

**Suite finale : 502 tests ont réussi dans chacun des deux chemins `AGENTS.md`**
(48,467 s / 48,390 s), sans warning, test ignoré ou erreur. Elle inclut Chromium
réellement isolé sur fixtures sans réseau cible. `node --check` et `git diff --check`
sont verts. L'interface a été vérifiée sur ordinateur 1440 px et mobile 390 px sans
débordement ni erreur de console, avec les limites HTML et navigateur séparées.

Les jobs lancés depuis l'interface passent par un processus CLI dédié ; ils ne
forkent plus un collecteur depuis le thread serveur avec son contexte SQLite.
Les GET HTTP restent strictement en lecture seule : sous `BEGIN IMMEDIATE`, les
lectures de révision et d'état ont répondu HTTP 200 en environ 4 ms et 1,109 s.
Deux anciennes échéances sans GET n'établissaient aucun chargement du site ; leur
cause précise reste ouverte. Le correctif n'est pas présenté comme une explication rétroactive.

### Collecte réellement exécutée pour la version 0.7

Ces compteurs portent sur les lots nommés et leurs limites propres.
Les identités nouvellement créées, candidats déjà référencés et premières observations
ne s'additionnent pas pour produire un nombre de clients ou de WordPress uniques.

| Parcours et lots | Preuve observée |
| --- | --- |
| Approfondissements de `49a71e3853a5` : `ceb91cc739ac`, `cc42d06ffa27`, `eacce7df7eb3` | 616 GET et 781,21 s actives ; 97 identités ajoutées et 97 sites auparavant non observés, via 98 URL ; aucun appel API. |
| Campagne Chambéry / Clermont-Ferrand / Valence `791cf32762fa` | 449 GET, 826,90 s ; 29 résultats sources : 17 agences candidates, cinq annuaires et un éditorial exclus, six relais Google non résolus conservés. 92 observations URL clientes : 86 complètes, cinq bloquées, une partielle. Trois soumissions Standard nominales à 0,0018 USD au total, sans resoumission après interruption/reprise. |
| Entreprises `plombier Grenoble`, `07f3348dbed2` | 20 GET, 260,98 s ; trois candidats actifs dont deux WordPress détectés et deux cibles historiques exclues (Bilik/Indeed). Une soumission nominale à 0,0006 USD. Aucune relation d'agence ou identité juridique certifiée inventée. |
| Récolte du reliquat prouvé : `738c0bfaab70`, `5e2eea2eca41`, `bd8777fd566f`, `b89627df78a8` | Quotas 40/40/40/26 : 146 identités déjà référencées nouvellement observées via 157 URL, 323 GET et 369,04 s ; aucun appel API. Les quatre lots restent `limited` à leur quota, tâches et liens conservés. Leurs reprises CLI n'ajoutent ni GET, observation ou quota. Aucun cinquième lot n'est inclus. |

La réextraction V12 de la campagne a relu 255 observations locales sans réseau.
Les quatre derniers lots ont observé le stock connu (Coqpit/Ici-et-Là) ; les fiches
profondes restantes ne sont pas assimilées à des sites acquis ou à un Web épuisé.

**Cas utile ACL26, site 457 :** les observations 1255 (accueil) et 1256 (service)
portent des preuves WordPress. L'URL de service
`/curage-debouchage-canalisation-montelimar/`, observation 1257, répond HTTP 404.
Le PNG examiné par Codex affiche « Aucun résultat » et un texte de page introuvable,
ce qui corrobore cette réponse sur cette URL. Le CMS de la dernière observation
reste `unknown`, et les preuves WordPress des autres URL restent dans l'historique.
Cela n'établit ni une panne de tout le site, ni une compromission ou une validation
complète de la mise en page.

### Identités et doublon canonique connu

Les compteurs du registre utilisent les identités exactes `site_id`, sans fusion
implicite. L'audit en lecture seule a trouvé une paire canonique prouvée : Vinothentik,
sites 452 et 454, observations 1252/1253, avec redirection 301 racine→racine de
`http://www.vinothentik.fr/` vers `https://vinothentik.fr/` (alias 66).

Les 294 identités WordPress détectées de la consolidation représentent donc **293
sites après rapprochement de cette paire connue**, sans fusion persistée dans la base.
Le compteur brut et les exports restent à 294 identités exactes. Les autres domaines
ne sont pas déclarés canoniquement indépendants au-delà des preuves disponibles.
Une fusion future devra préserver les deux IDs historiques, URL, liens, observations,
notes et décisions ; elle ne sera pas improvisée pour améliorer un chiffre.

### Bilan consolidé et rendu réel

L'export `all` du **23 novembre 2026 à 23:13:44 UTC** (24 novembre à Paris) contient
**424 identités : 413 candidats et 11 ambigus**, 294 WordPress détectés, huit probables
et 303 identités avec historique WordPress. La consolidation V12 a clarifié deux
anciennes présentations ambiguës sans nouveau réseau. Les nombres WordPress sont
des identités techniques ; le rapprochement canonique connu est expliqué ci-dessus.

Les CSV ont été contrôlés, en lignes de données hors en-tête : `wordpress.csv` 294, `wordpress-probable.csv` huit,
`wordpress-history.csv` 303 et `sites.csv` 424. Les 294 détections possèdent chacune
preuve locale/déclarée, observation, date et provenance ; aucune absence n'a été
trouvée dans cet audit de complétude. Cela ne mesure pas le taux de faux positifs.

| Vue | Résultat daté |
| --- | --- |
| Front HTML visible | 347 `no_signal`, 67 `unknown`, sept `not_analyzed`, trois `needs_review`. |
| Navigateur, toutes les observations | 14 observations sur huit sites : trois `needs_review`, onze `unknown`. |
| Navigateur, dernière observation par site | Trois `needs_review`, cinq `unknown`. Le filtre combiné avec WordPress historique conserve uniquement ACL26. |
| API globale | 53 appels ; 0,0074 USD confirmés + 0,004 USD de réserve historique = **0,0114 USD décomptés sur 0,10 USD**. |
| Réseau et revue | 2 695 tentatives HTTP comptabilisées ; deux notes `codex`, aucune décision de revue humaine. |

Cinq lots navigateur ont utilisé **494 GET et environ 610,98 secondes actives**, sans
appel API. Ils restent des observations limitées, pas une validation de huit sites complets.

| Lot navigateur | Résultat observé |
| --- | --- |
| `3eab24d1b7c4` | Cinq observations partielles, 273 GET, 289,654 s ; deux PNG. |
| `46dce1f3d10c` | Deux observations partielles, 92 GET, 89,351 s ; un PNG. |
| `c049e2cf11dc` | Quatre sites de sources différentes dans un seul lot, 20 GET, 117,38 s. Quatre anciens manifestes PNG, dont deux sans document principal reçu et désormais masqués. Les faits HTTP 500 et ACL26 HTTP 404 restent à revoir sur leurs URL précises. |
| `f4a0ce3a50b3` | Superlogis en CLI : 51 GET, 52,93 s ; DOM et PNG conservés, état partiel/inconnu car des ressources restent limitées. La page est réellement rendue ; son fonctionnement complet n'est pas certifié. |
| `bc46729bb315` | Nouveau processus CLI depuis l'UI : deux sites, 58 GET, 61,670 s. Superlogis conserve DOM/PNG partiels ; Kiprun répond réellement 404, mais son document navigateur `chrome-error` ne produit aucun PNG attribué au site. L'alerte reste uniquement celle du statut HTTP. |

La reprise CLI réelle du dernier lot terminé conserve strictement compteurs, tâches
et configuration, sans GET ou appel API supplémentaire. Neuf manifestes PNG ont été
vérifiés, sept avec document principal reçu ; les deux anciens non attribuables sont
masqués. La capture locale ACL26 a été chargée à 1280 px. Aucun dossier temporaire
de navigateur ne reste. SQLite signale une intégrité valide et zéro violation de clé étrangère.

Enfin, 99 fichiers au total (code/documentation et six exports) ont été recherchés
pour les identifiants configurés, sans correspondance ; données, secrets, `.venv`
et `.cache` restent ignorés.

**Toujours ouvert :** mesure des faux positifs/faux négatifs sur cas confirmés, revue
humaine des relations, vérification des parcours métier et validation d'une cause de
panne ou de compromission. Aucun rendu automatisé ne les remplace.
