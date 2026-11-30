# Roadmap proposée — découverte avant diagnostic avancé

Statut : cadrage revu le 29 novembre 2026. **Demande utilisateur actuelle :** augmenter
le corpus WordPress et préparer des dossiers de réparation avec défaut public
vérifiable, parcours publié et portée précise, avec progression autonome par
incréments bornés. Le parcours d'agences et références reste le canal
prioritaire d'acquisition. Ce fichier est la seule roadmap
active ; [celle de la v0](wp_public_triage/ROADMAP.md) conserve l'ancien ordre à titre historique.
Le [cadrage](docs/PROJECT.md) distingue demandes, recommandations et décisions ouvertes.

**Premier parcours terrain exécuté ; validation humaine restante.** Après validation
du compte, le lot Standard a obtenu les cibles et parcouru des références jusqu'aux
sites clients candidats. Voir les preuves, coûts et limites dans [IMPLEMENTATION.md](docs/IMPLEMENTATION.md).

## Jalon 0 — Audit et décisions de départ

**Audit réalisé ; Lyon retenu comme premier lot.** L'utilisateur a ensuite fourni
l'accès DataForSEO et autorisé l'implémentation avec un plafond de 0,10 USD sur l'essai.

- [x] Code, tests, documents et consignes lus ; [audit factuel](docs/AUDIT.md).
- [x] 24 tests réellement exécutés avec succès ; sondes locales de provenance, interruption,
  troncature et robots. Aucun appel de collecte de sites effectué.
- [x] Trois sources examinées dans leur documentation officielle ;
  [coûts, quotas, conservation et recommandation conditionnelle](docs/DISCOVERY_SOURCES.md).
- [x] Minimum de données, réutilisation de la v0 et recette définis.
- [x] Convention `.agents/skills` vérifiée dans la documentation ; énumération locale des
  skills fonctionnelle. Aucun skill de dépôt créé ni annoncé chargé.
- [x] Zones proposées par le propriétaire : Lyon, Lyonnais ou Auvergne-Rhône-Alpes ;
  premier lot borné à Lyon par choix local réversible, élargissements possibles ensuite.
- [x] DataForSEO retenu pour préparer l'essai ; compte, accès API et crédit d'essai de
  1 USD déclarés par le propriétaire, sans vérification depuis le projet.
- [x] Identifiants configurés localement et plafond de 0,10 USD autorisé explicitement.
- [x] Connecteur implémenté ; contrôle réel du compte réussi, coût retourné 0 USD.
- [x] Accès à la recherche et coût réel vérifiés après validation du compte ; URL finales
  obtenues en Standard. La couverture globale et la rentabilité restent non mesurées.

Ne pas déclarer l'acquisition opérationnelle sur la seule base de cette étude documentaire.

## Jalon 1 — Agence → référence → site, avec persistance

**Implémenté et exécuté sur un lot réel ; validation humaine à faire.** Une seule chaîne,
avec CLI, SQLite, import et connecteur réel. Aucun diagnostic de sécurité n'est ajouté.

- [x] Code réutilisable séparé de l'exemple v0 ; transport partagé, extraction, stockage,
  API, orchestration, vues et commandes dans des modules distincts.
- [x] Reprise, attribution prudente, preuves multiples, décisions humaines et exports
  vérifiés par tests synthétiques ; résultat final dans le rapport de livraison,
  dont les 24 cas v0 conservés.
- [x] Plafond financier transactionnel partagé entre lots, requêtes et durée persistantes.
- [x] Lot réel `693b21c7f087` : authentification contrôlée ; échecs de recherche consignés.
- [x] Reprise réelle du lot : aucun nouvel appel, compteurs conservés.
- [x] Lot Standard `2b0ecec52f77` terminé : 99 tentatives GET, 265 secondes actives ;
  deux agences avec indices d'offre et d'adresse, quatre sites candidats à la première livraison.
- [x] Références publiées et pages cibles réelles examinées par Codex ; extraction
  corrigée sur cache avec historique, sans requête supplémentaire.
- [x] Demande d'approfondissement et d'admission des agences hors de Lyon traduite en
  commande réutilisable `extend`, provenance de recherche conservée et adresse séparée.
- [x] Extension réelle `cf9ccbf379e4` terminée : 23 sites candidats (13 nouveaux,
  6 anciens ambigus reclassés, 4 conservés), 82 GET et 28 observations réutilisées,
  100,4 secondes. Aucune nouvelle dépense API ; 21 cibles complètes, une partielle,
  une bloquée. Trois présentations ambiguës restent à part.
- [ ] Au moins une relation explicitement acceptée par le propriétaire ; aucune
  décision humaine n'est remplacée par une revue automatique.

Au bilan du premier parcours : 0,0026 USD confirmés ; réserve historique inconnue : 0,004 USD ;
total conservateur 0,0066 USD sous le plafond autorisé de 0,10 USD. Les détails du
corpus restent locaux et hors Git. Le jalon n'est pas déclaré achevé humainement.

### Limites du pilote — implémentées

- Lyon, France, langue française. Trois formulations préparées pour Live ; une seule
  requête initiale pour le pilote Standard après constat des liens intermédiaires.
- Source actuelle : DataForSEO Google Organic Standard normal, `depth=10`, résolution
  des liens GoTo par le fournisseur. **20 appels API au total pour ces lots historiques**, contrôles gratuits compris. Les résultats
  SERP sont des candidats, jamais des preuves suffisantes d'implantation ou de prestation.
- Au plus 10 agences candidates, 8 pages HTML par agence dont au plus 5 fiches de références,
  profondeur interne 2 depuis l'entrée de l'agence. Les pages de qualification consomment
  le même budget que le portfolio ; les pages omises restent `budget épuisé`.
- Au plus 5 URL clients visitées par agence ; toutes les autres références extraites
  restent dans les preuves, sans être présentées comme visitées.
- Une visite au plus de l'URL client sélectionnée par référence pour observer l'identité
  publique actuelle, sans analyser tout le site ; redirection externe consignée sans suivi.
- **300 GET de sites pour tout le lot**, incluant robots, redirections et retries ;
  1 Mio par réponse, délai par hôte conservé/augmenté selon robots. Une seule tentative
  supplémentaire pour erreur transitoire, jamais pour contourner un refus ou challenge.
- Échéances effectives : 60 s par tâche de collecte, 10 min pour le lot hors revue humaine,
  DNS et lecture inclus. L'atteinte d'un plafond laisse les tâches restantes reprenables,
  sans prétendre avoir parcouru tout le portfolio. Un arrêt brutal ne remet pas le
  compteur de durée à zéro. Le parcours borné nécessite Linux/Unix (`fork`, `fcntl`).
- Coût nominal de la soumission Standard : 0,0006 USD ; disponibilité et récupération
  gratuites mais comptées parmi les 20 appels. Live reste à 0,002 USD par recherche.
  Plafond autorisé de 0,10 USD partagé par tous les lots de la base, sans recharge.

**Extension demandée le 21 novembre :** reprendre les résultats acquis avec `extend`,
sans nouvelle requête fournisseur. Maximum 20 pages, 12 fiches et 12 URL clients par
agence, profondeur 3 ; 300 GET et 600 secondes par nouveau lot explicite. Cache des
pages directes jusqu'à 48 heures, refus inclus, dates et expiration conservées. Les
agences hors de Lyon sont admises sur pertinence de recherche ; l'offre WordPress
doit rester sourcée. Les références clients n'ont pas de filtre de localisation.

### Réalisation dans cet incrément

1. Corriger uniquement les lacunes de collecte nécessaires : robots non interprétables,
   échéances, états partiels ; préserver protections DNS/IP, TLS, taille et redirections.
   Exclure du suivi Git sorties, caches, bases et secrets.
2. Persister lot, tâches, résultats de recherche, identités distinctes et preuves ;
   enregistrer chaque étape dans une transaction. Conserver URL exactes et alias possibles.
3. Brancher le fournisseur réel retenu ; garder l'import clairement étiqueté et utilisable
   sans clé. Journaliser coût et résultats indéterminés sans relance payante silencieuse.
4. Vérifier offre WordPress et implantation sur les pages de l'agence ; explorer ensuite
   portfolio et fiches. Extraire le contexte de prestation et proposer des relations,
   y compris références sans URL et cas ambigus, sans inférer une maintenance actuelle.
5. Livrer exécution/reprise, revue minimale (acceptation/rejet avec motif persistant),
   export de fiches avec chaîne de preuves et bilan. Reporter les listes nommées et l'UI Web.

### Recette : ce qui prouve le parcours complet

| Critère d'acceptation | Preuve attendue |
| --- | --- |
| Découverte réelle | Recherche avec le fournisseur choisi, paramètres et coûts observés, ou extension traçable de ses résultats. Au moins une agence dont l'offre WordPress est sourcée, puis un site relié par une référence publique revue. L'implantation est conservée séparément ; obligatoire pour le lot historique `observed_address`, elle ne filtre plus l'extension `search_relevance` demandée par le propriétaire. Si aucun parcours aboutit, le jalon reste partiel. |
| Attribution prudente | Pour chaque site exporté : relation qualifiée ou explicitement ambiguë ; aucun fournisseur, réseau social ou démonstration de fixture promu client. La prestation et sa date restent inconnues si non explicites. Une agence au CMS autre que WordPress avec offre WordPress est admise ; une agence sous WordPress sans offre reste non qualifiée. |
| Provenance complète | Sur toutes les fiches : lot, résultat fournisseur/import, URL et date de chaque page intermédiaire réellement visitée, href/URL cible exacte, ancre et extrait contextualisé, statut de collecte et couverture. L'export ne réduit pas la chaîne à un domaine. |
| Déduplication sans perte | Cas contrôlé : même site trouvé via deux agences et deux lots, plusieurs URL/références dans une même page ; toutes les preuves subsistent, identités stables à la relance. `www` n'est fusionné que sur preuve ; deux sites d'une plateforme ne sont pas fusionnés par domaine parent. |
| Reprise | Arrêt après un commit puis pendant la tâche suivante : réouverture de la même base, tâches terminées non refaites, tâches en cours récupérées, compteurs conservés. Rejouer la tâche ne multiplie ni relations ni preuves ; une actualisation ajoute une observation. Aucun nouvel appel payant indéterminé n'est caché. |
| Refus et inconnus | Fixtures : robots refusé/absent/erreur JSON/texte, 403/429, challenge, TLS invalide, redirection non publique/externe, DNS lent, troncature, fiche sans URL, portfolio non exploitable. Ces cas restent bloqués/partiels/inconnus ; aucun n'est traduit en « aucun client ». |
| Décisions humaines | Une exclusion ou attribution rejetée avec motif survit à la reprise, au second lot et à une nouvelle observation. |
| Bilan honnête | Agences candidates/qualifiées, sites distincts avec références revues, ambiguïtés, échecs et plafonds atteints, coût observé, durée et temps humain. Conserver le dénominateur des agences bloquées ; ne pas sélectionner uniquement les portfolios faciles. |

Les cas difficiles peuvent être démontrés par fixtures synthétiques ; ils ne démontrent
pas une fréquence terrain. La découverte réelle et au moins une attribution sourcée
exigent des observations vivantes autorisées. L'import seul n'achève pas ce jalon.

## Jalon 2 — Revue et identification technique

**Progression autorisée par le propriétaire ; incrément local choisi par Codex.**
Identifier passivement les pages déjà collectées et faciliter leur revue avant de
multiplier les recherches. Les décisions humaines minimales existent dès le jalon 1.
Voir [qualification et limites](docs/QUALIFICATION.md).

- [x] Commande `qualify`, analyses versionnées par observation, reprise par checkpoint.
- [x] Séparation CMS, indices de technologies et état/limites de collecte, sans diagnostic de sécurité.
- [x] Vue `sites.csv` du lot, dédupliquée sans perte de provenances, états inconnus explicites.
- [x] Préservation des décisions humaines et de l'historique après expiration du brut.
- [x] Exécution sur les 23 observations clientes : 11 états CMS WordPress `detected`,
  un `probable`, huit sans marqueur et trois inconnus ; relance réutilisant les 23 analyses.
  Aucun trafic réseau ni coût supplémentaire. 196 tests passent ; revue détaillée dans
  [QUALIFICATION.md](docs/QUALIFICATION.md).
- [x] Tableau local, listes nommées partagées et notes datées ; décisions motivées par relation.
- [x] Actualisation explicite avec provenance et historique ; 10 sites/60 GET/180 secondes,
  refus récents conservés 48 h. Essai réel sur deux sites, 2 GET et 0 appel API ajouté.
  Guide et preuves dans [REVIEW.md](docs/REVIEW.md).
- [ ] Mesurer le bénéfice du rendu ciblé sur du contenu autorisé mais incomplet en
  HTML ; les refus d'accès restent des refus, sans contournement par navigateur.

Critères de sortie : les décisions humaines survivent à une relance ; plusieurs listes partagent une fiche ; les résultats expliquent leur origine et leur fraîcheur ; aucune absence d'indice n'est présentée comme une certitude.

## Jalon 3 — Entreprises directement par zone

**Implémenté et essayé réellement ; revue humaine et rendement ouverts.** Second canal réutilisant
DataForSEO Standard, la base et le collecteur ; [périmètre et limites](docs/BUSINESS_DISCOVERY.md).

- [x] CLI `business`, une requête par ville et activité, dix sites maximum.
- [x] Identité, activité, adresse et zone desservie sourcées séparément ; inconnus préservés.
- [x] Identités, listes, notes, CMS, observations, budgets et revues réutilisés.
- [x] Plusieurs rôles d'organisation et provenances, sans fabriquer de relation d'agence.
- [x] Revue d'identification distincte, reprise et réextraction locales sans perte.
- [x] Lot réel `6c4ee281aa7d` terminé : dix résultats, trois sites candidats actifs,
  sept annuaires/plateformes écartés, 23 GET et 0,0006 USD supplémentaire. Les cas
  d'intermédiation et d'implantation incertaine restent visibles ; aucune revue humaine créée.
- [ ] Comparer les canaux sur coût par site correctement attribué, part WordPress,
  ambiguïtés et temps de revue. Aucun rendement commercial n'est encore démontré.

Critère de sortie : le même site trouvé par une agence et une recherche d'entreprise partage ses observations et garde ses deux provenances.

## Jalon 3 bis — Croissance WordPress et vue globale

**Demande utilisateur du 23 novembre :** continuer de façon autonome pour constituer
le plus grand corpus WordPress utile possible. **Choix locaux réversibles :** approfondir
les portfolios acquis avant une campagne Standard sur Grenoble, Saint-Étienne et Annecy,
admettre les agences pertinentes sans imposer leur adresse dans la ville et partager
une seule fiche par identité de site.

Les fondations et chiffres ci-dessous correspondent au bilan historique 0.6 ; la
consolidation actuelle 0.7 est consignée ensuite et dans [son bilan](docs/BROWSER.md).

- [x] Module `growth` réutilisant le parcours commun et les vrais liens de fiches
  conservés ; bornes explicites, état et compteurs persistants.
- [x] Vue `corpus` globale : plusieurs agences/lots/contextes, décisions et notes
  conservés, aucune fusion implicite d'alias et aucun annuaire historique promu prospect.
- [x] Dix tests de la vue globale exécutés, dont copie de cache prouvée contre
  nouvelle observation bloquée/non analysée, ancien WordPress conservé après 5xx ou
  migration sans certifier le CMS actuel, et lecture SQLite sans écriture.
- [x] Vue globale et filtres/preuves/ressources synthétiques vérifiés dans le navigateur
  sur ordinateur et mobile ; décisions de développement sur une copie séparée.
- [x] Commandes et reprise réelles vérifiées : campagne interrompue puis reprise,
  tâches terminées conservées, 33 appels API avant/après ; 372 tests dans chacun
  des deux chemins prescrits et syntaxe JavaScript vérifiée.
- [x] Croissance `648203bed19f` et campagne `49a71e3853a5` terminées ; consolidation
  V10 sans réseau : 114 candidats et quatre ambigus au global, dont 87 WordPress
  détectés et six probables, inchangés après inspection. Budget global décompté : 0,009 USD,
  dont 0,004 USD de réserve historique ; [résultats détaillés](docs/FRONT_TRIAGE.md).

Le nouveau plafond technique est **100 appels calculés sur le registre global** pour
les nouvelles campagnes explicites ; les anciens lots restent à 20. Le plafond financier
autorisé reste **0,10 USD pour toute la base**, sans recharge ni effacement de réserve.
Les résultats moteur et domaines bruts ne prouvent pas un client, une prestation
WordPress ou un problème de réparation. Voir [les commandes et bornes](docs/FRONT_TRIAGE.md).

**Approfondissement 0.7 livré et exécuté :** nouveaux lots explicites depuis des URL de
fiches déjà prouvées, avec `grow --new --entry-policy proven_reference_urls`. La
profondeur est recalée depuis cette entrée et l'arête historique reste conservée ;
aucun appel API ni maillon de provenance inventé. Les anciens lots et les reprises
conservent leur politique. Les quatre dernières récoltes ont enregistré 146 identités
auparavant non observées via 157 URL, 323 GET et aucun appel API. Le bilan consolidé
compte 424 identités, 413 candidats et 11 ambigus ; 294 WordPress détectés exacts
(293 sites après rapprochement d'une paire canonique connue), huit probables et
303 identités avec historique WordPress. Budget global : 53 appels / 0,0114 USD.
Les nouveaux lots peuvent choisir explicitement `--completion-policy stop_at_client_quota`
pour arrêter les GET au quota choisi (40 par défaut) d'identités clientes nouvellement
observées, refus compris.
Un lot avec travail restant est `limited` ; les tâches/liens restent conservés et la
reprise n'apporte pas de quota supplémentaire. `collect_backlog` historique est inchangé.
Le quota d'un nouveau lot est abaissable par `--client-quota N` (1 à 40) ; les reprises
gardent leur valeur sans modification silencieuse.

## Jalon 4 — Anomalies publiques et fiches de diagnostic

**Demande utilisateur actuelle ; premier incrément implémenté et essayé réellement.** Repérer les observations
du front qui méritent une revue, sans conclure automatiquement à un piratage.
Voir [le guide du triage passif](docs/FRONT_TRIAGE.md).

- [x] Analyse passive HTML bornée et explicable : disponibilité, messages d'erreur
  et indices faibles à revoir ; versions logicielles sans verdict de vulnérabilité.
- [x] Persistance/versionnement, CLI `front`, historique et vue UI reliés à la même base ;
  analyseur couvert par tests locaux, preuves et ressources synthétiques revues dans le navigateur.
- [x] Inspection explicite d'une sélection : HTML et au plus deux ressources déclarées
  locales par page, GET protégés, budgets et refus préservés ; aucune exécution JavaScript.
- [x] Inspection `ed4f432e4a6d` terminée : dix pages HTML et vingt ressources locales,
  60 GET, 55,9 s actives, aucun appel API ; toutes `no_signal`, sans anomalie confirmée.
- [x] Reprise CLI puis bibliothèque sans nouveau GET, appel API ou analyse ; compteurs
  et décisions conservés ; intégrité SQLite et clés étrangères vérifiées.
- [ ] Tester la précision sur cas confirmés cassés et sains, avec un échantillon conservé
  à l'écart du réglage ; mesurer faux positifs, faux négatifs et temps de revue.
- [x] Auditer les 13 WordPress `unknown` avant d'ajouter un navigateur : tous étaient
  HTTP200 complets, limités uniquement par un attribut long hors périmètre. Correction
  `front-2` sur cache : 13 `no_signal`, aucune nouvelle collecte ou fraîcheur.
- [x] Runtime 0.7 opérationnel et recette réelle bornée du rendu ciblé, profil distinct du HTML/CMS :
  moteur isolé, DOM/PNG/réseau/console, analyse pure, reprise et interface ;
  [périmètre et validation](docs/BROWSER.md).
- [x] Sélection globale de sources différentes dans un seul lot, plafonds communs,
  provenance par site et enfants limités à leurs contextes ; exports du contrôle
  choisi distincts du contexte courant et des captures ultérieures, vérifiés par tests ciblés.
- [x] Recette finale 0.7 : 502 tests dans chacun des deux chemins `AGENTS.md`, Chromium
  isolé sur fixtures sans réseau cible, syntaxe JavaScript et interface mobile 390 px
  sans débordement vérifiées ; lectures strictement sans écriture et processus CLI
  dédié aux jobs UI testés réellement. Reprise sans nouveau GET/API ni changement de configuration.
- [x] Cinq lots navigateur : 14 observations sur huit sites, 494 GET, aucun appel API.
  Dernier état : trois cas à revoir, cinq inconnus. Le filtre WordPress historique
  conserve ACL26 et son URL de service 404 ; pas de conclusion de panne globale ou de piratage.
- [x] Exports et preuves contrôlés : 294/8/303/424 lignes CSV, neuf manifestes PNG,
  dont deux anciens non attribuables masqués ; intégrité SQLite valide, FK sans erreur,
  aucun dossier temporaire ni correspondance avec les identifiants configurés.
- [x] Notes CLI réutilisables avec auteur explicite et déduplication site/contenu/auteur.
  Cas réel VertEvent consigné depuis le cache : référence vélos contre titre client
  de casino, contradiction à qualifier, sans cause ni piratage affirmé et sans revue humaine.
- [ ] Mesurer le bénéfice réel du rendu sur des inconnus dus au JavaScript ou des
  anomalies confirmées ; ne pas déduire ce besoin des limites du parseur corrigées.
  Aucun contournement d'accès ; redirections conditionnelles et réputation externe différées.
- [ ] Fusion canonique explicite sans perte : paire Vinothentik 452/454 prouvée par
  redirection 301 (alias66), encore stockée sous deux identités. Distinguer compteur
  brut et rapprochement de cette paire avant d'annoncer des sites canoniques uniques.
- [ ] Établir, si nécessaire, la cause précise des deux anciennes échéances sans GET ;
  elles ne prouvaient aucun chargement ni panne du site. Les corrections de cycle
  de vie ne sont pas présentées comme une explication rétroactive.

Critère de sortie : chaque alerte est expliquée et reproductible lorsqu'elle est annoncée comme actuelle ; faux positifs et temps de revue sont mesurés. Les tests logiciels seuls ne valident pas la précision terrain.

## Jalon 5 — Vulnérabilités potentielles et liaison réparation

**Recommandation différée, non commencée.** Enrichir seulement si cela apporte une valeur
commerciale ou technique mesurable ; tests actifs soumis à un périmètre explicitement autorisé.

- Vérifier le niveau de certitude des empreintes et versions avant rapprochement avec une base de vulnérabilités.
- Vérifier la licence, la fraîcheur et les limites de cette source.
- Garder les hypothèses de vulnérabilité séparées des indices de compromission.
- Prévoir un dossier de diagnostic interne après accord et accès du client, relié à la toolbox de réparation.
- Isoler tout audit actif dans un mode autorisé et borné.

## Hors périmètre initial

Pas de couverture nationale exhaustive promise, de moteur de recherche maison, de microservices distribués, d'envoi commercial automatique, de collecte massive de coordonnées ou de création systématique d'un skill par cas. Les skills de développement apparaissent lorsque leur utilité devient concrète.

## Validation restante

**Objectif utilisateur suivant : environ 50 sites WordPress avec anomalie à vérifier,
ou indisponibilité réelle de l'API dans les limites persistantes.** Le plan
`a556a4cc81aa` est en cours ; son [guide](docs/HUNT.md) distingue le compteur strict,
les étapes gratuites et les causes d'arrêt. Le premier dossier strict est Aumélec,
avec trois liens actuellement publiés répondant 404, compté comme un seul site.
Le jalon de 50 n'est pas annoncé atteint. Les WordPress seulement probables, refus,
inconnus et anciennes références cassées sans republication actuelle restent séparés.

La reprise du 25 novembre a ajouté Subtill, Alma France et Feel de Soi au compteur
clients, soit quatre dossiers stricts datés, et récupéré les trois
recherches de messages d'erreur, sans nouveau cas qualifié sur ce canal. L'analyse
explicite hors ligne `source_triage` expose séparément cinq sites d'agences avec
erreur et lien publié récents ; elle ne crée aucun faux client ni ajout au compteur
clients. Les 607 tests passent dans les deux chemins prescrits. Les preuves,
limites et commandes sont dans [le guide de reprise](docs/HUNT.md).

**Poursuite explicite du 25 novembre après ce bilan intermédiaire :** maintenir
l'objectif de 50 ou d'une vraie panne API. Le garde local de la chasse est amendé
de 100 à 1 000 appels, avec conservation du registre global, des anciennes limites
de lots et du plafond de 0,10 USD. Les cinq cas sur sites d'agences sont intégrés
au même objectif après analyse explicite persistée, sans relations clientes créées.
Le rapport est republié aux checkpoints et accessible depuis le tableau local.

La seconde passe `path_expansion` ajoute des enfants bornés sur des URL publiées
restées non observées, avec affectation durable par URL, sources récentes vérifiées
et priorité aux contacts/services. L'inventaire réel compte 16 989 URL admissibles
sur 495 sites ; ce sont des possibilités de contrôle. Après préparation des analyses
sources, le compteur consolidé est à dix sites (cinq clients, cinq agences), avec
Atlantis Nantes en nouveau dossier client. Les 650 tests passent dans les deux
chemins prescrits ; l'exécution réelle se poursuit sur la même chasse.

La poursuite atteint ensuite 29 dossiers consolidés, avec corrections des pages
introuvables françaises en HTTP 200 et exclusion prouvée des helpers d'e-mail.
Un essai borné de vingt recherches directes activité/ville réutilise le canal
entreprises, intercalé avec les expansions gratuites, pour tester le biais des
portfolios. Premier Standard réellement soumis et en traitement ; aucun jalon de
rendement de ce canal n'est encore annoncé. Les 672 tests passent dans les deux
chemins prescrits. Les preuves et décomptes datés sont dans le guide de chasse.

Au checkpoint du 25 novembre à 15:48 UTC, le même plan atteint **46 dossiers** :
34 HTTP 404, cinq pages introuvables sous HTTP 200, six erreurs serveur 5xx et un
cas d'avertissements PHP visibles. La détection `front-5` corrige ce dernier faux
négatif à partir de deux diagnostics HTML natifs distincts, avec maintien des
gardes de citation, visibilité, longueur et collecte complète. Les 681 tests
passent dans les deux chemins prescrits ; la réanalyse et les exports conservent
les dates originales. Le budget engagé est de 0,021 USD, registre inchangé pendant
le rechargement. La collecte continue jusqu'à la cible autorisée ; ces dossiers
ne prouvent ni infection ni besoin de nettoyage.

**Limite terrain du canal entreprises :** les six premières cellules ont fourni
60 résultats tous enregistrés, mais 52 sont des annuaires, plateformes ou contenus
annexes ; trente passent encore le sélecteur `business_candidate`. Les huit
WordPress détectés ont bien reçu leurs contrôles et ne donnent aucun dossier strict.
Recommandation ouverte : mieux reconnaître les intermédiaires et mesurer une
requête plus ciblée avant de généraliser ce canal. Les [mesures par cellule](docs/HUNT.md)
distinguent ce bruit de source d'une panne API ou d'une omission du pipeline.

**Poursuite au 25 novembre, 17:06 UTC :** 47 dossiers stricts audités. Les trois
sondes d'erreurs supplémentaires n'apportent pas de nouveau dossier ; un cas de
navigation d'Aventure Coaching en 404 s'ajoute par l'expansion réelle. Le choix
local `prioritize_agency_sources` rend prioritaires les tours de croissance et
douze villes déjà autorisés, qui restaient derrière les expansions du corpus sain.
Les anciens plafonds et le registre restent conservés (169 appels, 0,024 USD).
Les 702 tests passent dans les deux chemins ; la collecte reprend le même enfant.
La cible de 50 reste ouverte. Amélioration différée constatée sur preuves : lire
les scripts différés LiteSpeed `data-src` comme ressources déclarées, avec mêmes
gardes de contexte/scope ; aucune reclassification de probable par simple convenance.

**Objectif de collecte atteint le 25 novembre, 18:52:39 UTC :** la même chasse
s'arrête automatiquement à **50 identités WordPress avec anomalie publique datée**,
dont cinq sites d'agences. Répartition : 35 HTTP 404, cinq pages introuvables sous
HTTP 200, sept dossiers HTTP 5xx et trois avec avertissements PHP visibles.
38 dossiers ne signalent qu'une URL ; aucune panne globale ni compromission n'est
déduite de ces décomptes. Le dernier cas, KingHome, distingue un lien mobile
`/contact#estimation` en 500 de la variante `/contact/` fonctionnelle.
`front-6` et les **714 tests dans les deux chemins** sont validés, avec audit
indépendant des nouveaux cas et conservation des preuves. Le budget global est
de **0,0342 USD décomptés** (0,0296 confirmés + 0,0046 réservés historiques),
225 appels sous le plafond de 0,10 USD. Rapports HTML/JSON et CSV de 50 sites /
71 URL publiés localement ; [bilan, portée et limites](docs/HUNT.md).
La cible numérique est terminée ; la qualification commerciale et la revue
humaine des réparations utiles restent ouvertes. L'omission des avertissements
natifs sur les pages longues est documentée pour un prochain incrément, sans
modification supplémentaire du détecteur pour gonfler le résultat final.

**Continuation du 24 novembre :** le contrôle borné `check-paths` et l'export
`shortlist` sont implémentés et réellement exécutés. Les 40 pages observées sur
12 sites conservent URL, dates et sources : deux échecs HTTP sont retrouvés, deux
observations restent indéterminées, 36 n'ont aucun signal des règles HTML.
Le tableau affiche ces preuves dans un filtre et une section distincts du HTML/CMS
et du navigateur. Les 517 tests passent dans chacun des deux chemins prescrits.
Deux approfondissements ont observé 80 sites supplémentaires avec 55 détections
WordPress ; le corpus consolidé compte 505 identités, dont 493 candidates et
12 ambiguës, 349 WordPress détectées (348 après la paire canonique connue), huit
probables et 358 avec historique. Aucun appel API ajouté : le total global reste
53 appels / 0,0114 USD. Les cinq dossiers regroupent trois sites avec signal et
deux sites avec note attribuée, sans créer de décision humaine.
La précision et les besoins commerciaux ne sont pas validés par ces tests.
Voir [le périmètre et les preuves](docs/PATH_CHECKS.md).

**Revue humaine du corpus et précision du triage.** L'accès est opérationnel après validation du compte.
Les références publiées sont des revendications à examiner, pas des clients ou contrats
de maintenance automatiquement certifiés. Examiner les sites de la vue globale
avec leurs sources ; traiter séparément les présentations ambiguës et les observations
partielles ou bloquées. Les références sans URL comprennent des doublons de cartes
résolues ailleurs : leur nombre ne mesure pas des clients distincts restant à trouver.

Lyon reste la provenance du pilote. **Demande utilisateur :** explorer aussi les agences
hors de la ville recherchée qui remontent, sans attribuer une implantation au seul résultat moteur.
Leurs références sont conservées sans filtre de localisation client par choix local.
La nouvelle campagne est bornée à trois villes d'Auvergne-Rhône-Alpes par choix local,
sans promettre la couverture du bassin lyonnais ou de toute la région.

Tous les lots restent dans **la même base**, avec leurs réservations.
`resume` conserve leurs progrès ; `reextract` réévalue le cache sans nouvelle requête.
Une nouvelle recherche partage le plafond restant ; elle n'est pas nécessaire pour
la revue ou l'analyse locale du cache. Les comptages finaux de la nouvelle livraison
sont consignés dans [le bilan 0.7](docs/BROWSER.md), sans additionner les totaux de lots qui se recoupent.
Python, SQLite et CLI/exports restent les choix actuels.

**Nouvelle passe demandée le 26 novembre :** enrichir encore le corpus, sans
filtrer les références selon une anomalie. L'approfondissement gratuit
Caen/Poitiers/Reims est terminé : 31 nouveaux sites clients observés, 29 WordPress
détectés. Le plan `1e5db46f163e` enchaîne ensuite douze villes supplémentaires et
leurs portfolios avec `corpus_expansion`, en réutilisant `campaigns`/`growth`.
Création et rattachement transactionnels des enfants, reprise sans nouvelle
soumission, ancien registre/plafonds conservés, refus et états non observés séparés.
Les 724 tests passent dans les deux chemins. La collecte du nouveau plan est en
cours, sous 0,10 USD global ; [périmètre, commandes et bilan](docs/CORPUS_EXPANSION.md).

**Bilan réel de cette passe du 26 novembre :** douze villes / 118 résultats de
recherche, huit étapes finies ou bornées. Le corpus passe de **1 177 à 1 620 fiches**,
avec **443 ajouts dont 124 nouveaux candidats WordPress détectés** ; total
WordPress détecté : **802**, probables séparés : 20. Sur les ajouts, 273 ont une
observation et 170 restent à visiter ; les 76 présentations ambiguës ne deviennent
pas automatiquement des prospects qualifiés. Les ajouts WordPress ont leur CSV
distinct, sources et dates conservées. Le correctif `references-14` retire des
lecteurs vidéo mal attribués, sans effacer preuves ni revues. **728 tests dans les
deux chemins**, intégrité SQLite et conservation des anciens registres vérifiées.
Coût supplémentaire : 0,0072 USD ; global : **0,0414 USD / 0,10 USD**, 275 appels.
La collecte est arrêtée à la fin de cette passe ; la couverture nationale et la
qualification commerciale restent ouvertes. [Résultats et fichiers](docs/CORPUS_EXPANSION.md).

**Continuation suivante du 26 novembre, en cours :** la demande explicite porte
sur l'analyse des références et l'élargissement aux régions/métiers pour les
vérifications de dépannage. Le plan local reprenable réutilise collecte, croissance,
qualification, contrôles de liens et exports. Il reprend aussi les références
publiées non visitées et teste un petit import de sites officiels publiés dans
des fiches, sans fournisseur supplémentaire. Les corrections de références,
de sélection des sources et de détection sont validées par **868 tests dans les
deux chemins prescrits** ; [méthode et preuves terrain](docs/SMART_PROSPECTING.md).
Les **97 nouvelles soumissions** sont engagées à **0,0996 USD global** à 19:08 UTC,
incluant les réserves historiques ; leurs résultats et références continuent
d'être exploités. Ce n'est ni une panne API ni une livraison finale de ces vagues.

**Reprise du 29 novembre :** le processus arrêté est relancé sans réinitialiser
ses enfants. L'instruction nouvelle délègue la limite financière au compte
fournisseur configuré par le propriétaire : mode explicite, preuve de limite
quotidienne conservée, défaut historique inchangé sans amendement. **874 tests
dans les deux chemins** ; anciens appels, configurations et notes conservés.
Les **55 recherches régionales acquittées** sont maintenant récupérées : 523
résultats bruts dans 19 lots, coût supplémentaire nul, sans visites de sites.
Trois recherches inédites Antibes/Cannes/Grasse sont soumises pour 0,0018 USD.
La collecte des références reste en cours. Les anciens contrôles devenus périmés
restent planifiés après la découverte ; les nouveaux WP gardent leurs contrôles
immédiats. [Résultats datés, portée et limites](docs/SMART_PROSPECTING.md#continuation-du-29-novembre).

**Continuation à 14:27 UTC :** 32 nouveaux sites WP canoniques depuis la reprise
du jour ; corpus de 2 491 fiches / 1 162 candidats WP détectés. Analyse indépendante
du premier groupe de17, 85 réponses de parcours200, deux activités actuelles à
vérifier commercialement, sans en déduire une panne. `references-19` corrige une
attribution de profil tiers : revendications ambiguës conservées, CMS réel intact,
aucune revue humaine effacée et aucune nouvelle collecte pendant la réanalyse.
**879 tests dans les deux chemins** ; collecte et analyses des vagues suivantes
toujours en cours. [Preuves et périmètre](docs/SMART_PROSPECTING.md#continuation-du-29-novembre).

**Priorité de réparation, vérifiée à 15:40 UTC :** deux lots ciblés terminés,
16 sites et 76 observations, avec douze défauts de nouveau admissibles. L'inventaire
courant passe de sept à **19 dossiers** : 17 du canal client et deux agences.
Les cas franchise La Boucherie (500), inscription Families (503), contact/devis
Aumélec (404), Commander My Little Warung (avertissements PHP) et devis Château
Martinay (404) sont documentés avec les autres pages observées et leurs limites.
Les anciennes destinations ne sont pas retrouvées dans les sources fraîches de
Super Logis et Koesio. Chez M2S, les anciens href restent présents dans le HTML
d'un bloc « Retour à l'Accueil » / « Quote box », sans visibilité CSS vérifiée ;
leurs destinations ne sont pas recontrôlées dans cette passe bornée. Aucun de ces
cas n'est déclaré réparé. La découverte principale a repris après ces contrôles.

L'option `priority_urls` réutilise `paths` pour ordonner les liens effectivement
republiés, sans élargir les quotas, deviner des URL ni contourner un refus. Les
**883 tests passent dans les deux chemins prescrits** (67,992 s / 68,163 s).
La qualification commerciale et la confirmation humaine des interventions
restent ouvertes ; [constats et critères de revue](docs/SMART_PROSPECTING.md#dossiers-de-réparation-prioritaires-du-29-novembre).

**Livraison de qualification à 15:49 UTC :** 14 propositions de réparation et cinq
revues séparées sont exportées dans `data/exports/qualified-repairs/` :
`dossiers.json`, `dossiers.csv` et `revues-separees.csv`. Les preuves et limites de
chaque cas restent jointes ; `recontroles.json` et `recontroles.csv` distinguent
les quatre résultats des 16 contrôles. La génération vérifie 82 empreintes de
corps sans nouveau GET, appel API ou écriture en base. Aucun interlocuteur ni
besoin commercial n'est confirmé ; la collecte continue.

**Piste de contenu séparée à 15:53 UTC :** Galaxi affiche du conseil/coaching et
contient sur accueil/contact un bloc de liens casino avec CSS inline de clipping
et dimensions 1px ; trois articles liés répondent 200. Les sept corps vérifiés
sont conservés dans l'audit daté ; `contenus-a-verifier.json` et `.csv`, sous
`data/exports/qualified-repairs/`, proposent une vérification de l'intention de
l'éditeur. Aucun verdict de piratage ni changement du compteur strict ou du triage
automatique ; le rendu effectif et le besoin d'intervention restent à confirmer.

**Provenance corrigée à 16:00 UTC :** `references-20` reclasse dix modèles que
Gradly Concept présente explicitement comme des entreprises fictives, sans
supprimer leurs relations ou preuves. Les quatre modèles déjà détectés WordPress
restent avec leur CMS réel, hors des candidats clients automatiques. Les treize
autres références, dont Bresse Couverture, gardent leur qualification ; aucun
filtre global de domaine ou de suffixe n'est ajouté. La réextraction de 98
observations sans réseau conserve anciens appels, configurations, notes,
revendications, corps, dates et analyses. Douze contrôles de conservation et
**889 tests dans les deux chemins** passent (68,334 s / 68,598 s). La collecte
reprend les mêmes enfants et quotas ; [preuve et périmètre](docs/SMART_PROSPECTING.md#dossiers-de-réparation-prioritaires-du-29-novembre).

**Nouvelle grande vague préparée à 19:07 UTC :** le propriétaire demande une
collecte et une analyse plus larges, et annonce qu'il contactera lui-même six
sites. Trois plans totalisent **78 nouvelles recherches dédupliquées** : 54 villes
d'agences et 24 cellules métier/ville, réparties entre Nord/Normandie/Centre,
Ouest/Sud-Ouest et Méditerranée/Provence/Alpes. Les 25 recherches antérieures déjà
payées restent conservées. La préparation réelle et son deuxième passage
idempotent n'effectuent aucun appel API ; 78 requêtes préparées ne signifient
pas 78 soumissions effectuées. Le nominal de 0,0468 USD reste une estimation dans
le mode de budget fournisseur autorisé.

Le collecteur alterne deux enfants de qualification/contrôle avec une étape
d'expansion et fait tourner les plans actifs, sans changer leur ordre interne,
leurs limites ou l'ordre historique des plans sans cet amendement. Les urgences
restent prioritaires. **904 tests dans les deux chemins** passent (72,086 s /
72,672 s). Au checkpoint de **19:08:48 UTC**, 18 soumissions de H1 sont confirmées
pour 0,0108 USD supplémentaires, sans résultat encore récupéré. La pause du
pré-envoi après 18 soumissions est une borne locale, pas une panne API.
`progress.json`, `scope.json` et le CSV des 78 recherches prévues sont disponibles
dans `data/exports/large-wave-20261129-live/`. L'export final reste prévu après
toutes les étapes ; [plans, preuves et méthode de comparaison](docs/SMART_PROSPECTING.md#grande-vague-de-collecte-et-danalyse-du-29-novembre).

**Réception vérifiée à 19:19:48 UTC :** 24 requêtes sur 78 sont soumises et trois
recherches H1 récupérées donnent 29 résultats moteurs bruts, pour 0,0144 USD
supplémentaires confirmés. Les 24 observations de sources conservées, cache
éventuellement réutilisé avec sa date d'origine, ne constituent pas 24 nouveaux
sites clients WordPress. Le contrôle de démarrage conserve anciens appels,
configurations et données humaines, sans erreur de clé étrangère ; le collecteur
continue la première étape H1 et la qualification.

L'analyse structurelle du cache de 19:16 UTC couvre aussi 310 racines WordPress
admissibles et leurs empreintes concordantes, parmi 538 dernières racines
considérées. Galaxi reste le seul bloc comparable retrouvé ; aucune nouvelle
piste de ce type n'est ajoutée. Ce contrôle HTML ne démontre pas l'absence de
contenus à nettoyer et n'effectue aucun nouveau GET, changement de base ou revue
humaine ; [couverture, limites et audit](docs/SMART_PROSPECTING.md#grande-vague-de-collecte-et-danalyse-du-29-novembre).

**Reprise de 21:16 UTC :** aucun nouveau dossier strict depuis le gel de départ ;
le rapport reste à **23 sites / 35 URL**. Les 357 pages de parcours de 73 sites
comprennent 349 états sans signal et huit indéterminés. Les réponses 503 Coolpac
ENR et 404 Lovable restent hors compteur faute de preuve WP. L'export de 21:19 UTC
compte 66 nouvelles fiches WP canoniques, incluant aussi les vagues antérieures ;
ce ne sont pas 66 besoins de réparation.

À **21:28:45 UTC**, les **78 recherches H sont récupérées**, avec 733 résultats
moteurs bruts. Les 69 dernières requêtes déjà payées sont lues par 108 appels API
gratuits, sans nouveau POST, visite de site ou observation ; registre historique
conservé à 0,1482 USD. La qualification des sources et des clients reste en cours.

La campagne existante `c84f1ac9fc05` passe au premier plan pour contrôler les
parcours de 100 sites en dix groupes : aucune nouvelle campagne ni quota créé,
compteurs et alternance 2:1 conservés. La sélection s'appuie sur une provenance
active, l'absence de recoupement avec les dossiers actuels et les parcours connus,
sans garantie de rendement. Le collecteur reprend à 21:29 UTC son approfondissement
H3 puis ces contrôles en alternance ; les 100 sites ne sont pas déclarés déjà
contrôlés. [Audits, limites et preuves](docs/SMART_PROSPECTING.md#grande-vague-de-collecte-et-danalyse-du-29-novembre).

**Suivi local et agents, implémentation du 30 novembre :** `/monitor` complète le
tableau existant avec l'état du plan, la présence du travailleur, l'activité
récente, les recherches récupérées, les contrôles, les files et les anomalies.
La présence non confirmée reste inconnue ; un checkpoint ancien ou un enfant
`paused` ne signifie pas à lui seul que le collecteur est arrêté. Les recherches
reçues et la fin de toutes les visites et analyses restent distinguées.

Les vues structurées et la CLI `agent_watch` fournissent une liste paginée des
dossiers courants, des résumés récents avec curseur et les preuves d'une observation
sur demande. La veille Python est bornée et rend un seul résultat utile ; elle
n'appelle aucun modèle et évite d'envoyer les gros journaux ou le corpus complet
à chaque contrôle. Un curseur mémorise la présentation, pas une revue humaine.
Ces consultations restent en lecture seule, sans API fournisseur, collecte ou
modification de décision. Elles n'envoient pas de notification dans le chat et
ne démarrent pas un agent LLM autonome ; [mode d'emploi](docs/MONITORING.md).

**Validation logicielle vérifiée :** 46 tests ciblés passent en 4,802 s et les
950 tests complets passent à la racine et depuis `wp_public_triage/` (92,972 s /
93,123 s). Les journaux sont `data/jobs/monitor-integration-targeted-20261130.log`,
`data/jobs/monitor-full-root-20261130.log` et
`data/jobs/monitor-full-subdir-20261130.log`. Vérification navigateur effectuée à
320, 390 et 1 280 pixels sans débordement ni erreur console ; navigation vers les
rapports, preuve datée, copie des commandes et file dépliable vérifiées. Les états
terminaux et incertains ont été vérifiés sur des données synthétiques côté
navigateur. Le collecteur réel a repris le même plan avec son identité de
processus et sa phase ; sa progression a été observée après la reprise. La CLI
réelle a rendu cinq dossiers en 2 661 octets, un résumé inchangé en 244 octets et
une attente expirée explicitement distincte d'une fin de collecte. Captures
locales : `data/jobs/monitor-desktop-20261130.png`,
`data/jobs/monitor-mobile-20261130.png` et
`data/jobs/monitor-evidence-mobile-20261130.png`.

**Rendement et optimisation, 30 novembre :** à la demande d'estimation et
d'amélioration du ciblage, un audit en lecture seule distingue les nouvelles
références H des anciennes vagues. Les références H comprennent 106 sites avec
preuve WordPress, dont 82 nouveaux depuis le gel de départ, sans dossier strict
encore attribuable à ces références au relevé. Trois dossiers courants relèvent
du contrôle ciblé de 100 sites connus. La prévision H est de 12 à 24 heures
supplémentaires, avec faible confiance ; le plan complet continue d'ajouter du
travail. [Mesures et limites](docs/SMART_PROSPECTING.md#rendement-et-ordre-de-travail--audit-du-30-novembre).

Trois ajustements réutilisent les parcours existants : priorité explicite à un
échantillon métier dont les recherches sont déjà récupérées, sélection
`business-selection-7` écartant 13 profils intermédiaires supplémentaires sur les
215 résultats métier H, et filtre des ressources statiques publiées dans les
liens internes des agences. Les URL exactes et provenances restent conservées,
les anciens constats et décisions humaines ne sont pas remplacés. Les étapes,
dépendances, identifiants, registres et plafonds des enfants restent inchangés.

**Validation et activation :** 30 tests de priorité/expansion, 53 tests de
ressources/pipeline/growth et 38 tests business passent. Les **968 tests complets
passent dans les deux chemins** (79,649 s / 80,213 s), journaux
`data/jobs/relevance-full-root-20261130.log` et
`data/jobs/relevance-full-subdir-20261130.log`. L'amendement des trois pilotes
Valenciennes, Saint-Malo et Thonon est idempotent et vérifie par empreintes la
conservation des configurations, tâches, positions d'observations, registres
API/HTTP et données humaines. Il n'effectue aucun appel fournisseur ni GET.
L'audit est `data/jobs/relevance-optimization-20261130.json` ; le registre conserve
797 appels et 0,1482 USD historiques. Le collecteur reprend le même plan à
00:12 UTC ; le suivi local confirme son identité et sa phase actives. Les
résultats comparatifs des pilotes et le gain de durée restent à mesurer.

**Console privée VPS, demande du 30 novembre :** implémentation de la gestion
web des campagnes, revérifications, tâches persistantes, exports agents, clés et
limites. La page principale sépare six dossiers PHP/5xx et 22 cas de 404 mineures ;
les revues de redirection/contenu et la maintenance restent distinctes. Les
propositions automatiques n'entraînent aucun contact. Le détecteur prudent de
source PHP utilise `front-8` ; aucun nouveau cas réel de source PHP n'est annoncé.

Le serveur HTTP et le worker sont des processus séparés. La collecte garde un
seul exécuteur et ses enfants/compteurs à la reprise ; le plan historique est
repris par `research_runner`. Les requêtes de création sont idempotentes et les
pauses sont coopératives au prochain checkpoint. Les exports demeurent possibles
pendant une pause de collecte ; JSONL/CSV, liens, dates, décisions et empreintes
se transmettent localement aux agents, avec pages et captures disponibles sur
option. Sources PHP sensibles, coffre, clés et réponses de compte sont exclus.

Les identifiants sont chiffrés dans un coffre ; la clé maître runtime reste
séparée de la base. L'UI remplace/désactive un accès sans réafficher sa valeur.
Les limites journalières UTC sont auditées et les dépenses/réservations restent
conservées. Une limite quotidienne atteinte met la tâche en attente ; les
plafonds historiques/fournisseur ne sont pas effacés. Les nouveaux quotas API
des campagnes gérées portent sur leurs enfants, sans réinitialiser le registre.

**Validation :** 1 082 tests complets passent depuis la racine et le sous-dossier
(82,125 s / 82,424 s). Journaux `data/jobs/console-full-root-20261130.log` et
`data/jobs/console-full-subdir-20261130.log`. 92 tests de la pile web dans l'image
passent aussi. Le test du conteneur non root vérifie 401 anonyme, UI authentifiée,
CSRF, coffre, file, limites et archive conservés après redémarrage, avec zéro
appel fournisseur (`data/jobs/docker-console-smoke-20261130.json`). Les formulaires
réels ont été testés sur une base isolée, sans mutation de production
(`data/jobs/console-real-ui-fixture-qa-20261130.json`).

Un premier export réel complet pèse 166 971 717 octets pour 432 373 lignes
structurées. Ses 33 fichiers ont été vérifiés par empreinte et par absence des
identifiants DataForSEO : `data/jobs/full-agent-export-qa-20261130.json`. L'index
de conservation évite le scan de la table de 6,2 Go à chaque ouverture écrivain
(création 9,196 s, réouverture 0,0009 s au relevé). Les analyses et rapports client
ne chargent plus tous les HTML en mémoire ; 78 tests ciblés vérifient la lecture
d'une seule page manquante et la conservation des résultats.

Le relais local vers la console et son worker est effectif à 01:11 UTC : accès
DataForSEO conservé dans le coffre, même plan et exclusions opérationnelles
conservés, traitement réellement actif. Le paquet Docker/Coolify et les outils
de sauvegarde/restauration sont prêts ; [guide de déploiement](docs/DEPLOYMENT.md).
**Déploiement distant encore en attente de la cible et du domaine du propriétaire.**

**Unification de l'interface, demande suivante du 30 novembre :** les vues
console, corpus et suivi utilisent un menu et des fondations visuelles communs
(`workspace.js` / `workspace.css`). Les liens vers les incidents, campagnes,
exports et paramètres sont identiques ; le corpus conserve filtres, listes,
notes et fiches. Le suivi explique les parcours publics bornés et la mise en
file alternée des nouvelles campagnes. Les anciens rapports restent des pièces
exportables, sans servir de navigation principale concurrente.

La liste du corpus utilise `/api/state?view=compact` ; fiches, anciens appels
complets et CSV conservent leur contrat. Sur 4 748 sites, la réponse réelle passe
de 362 525 316 à 4 506 363 octets, environ 80 fois moins. Le contrôle des copies
de cache recherche les origines par identifiant uniquement lorsque nécessaire,
avec mêmes preuves URL/date/empreinte. Aucun lot ni compteur n'est réinitialisé.
**Limite mesurée :** l'agrégation historique reste lente, 27,2 s en lecture directe
et 38,2 s pour la réponse navigateur pendant la validation. La pagination ou un
cache incrémental n'est pas annoncé comme réalisé.

**Validation de cette passe :** 1 091 tests passent dans les deux chemins
prescrits (100,316 s / 100,224 s), dont les régressions de projection, de
réutilisation des preuves et d'adoption après interruption. Journaux
`data/jobs/workspace-final-release-root-20261130.log` et
`data/jobs/workspace-final-release-subdir-20261130.log`. Les 18 cas navigateur
(six rubriques à 320, 390 et 1 440 px) ont la même navigation et aucun débordement
de page. Filtres, fiche et création de liste sont vérifiés sur base isolée ;
la liste compacte, le filtre WordPress et le suivi sont également vérifiés sur
la base réelle, sans modification de ses données de revue ni nouvelle campagne.
Le service local reprend le même plan et le même collecteur après redémarrage
coopératif. L'adoption conserve aussi l'identifiant d'une tâche interrompue à
reprendre ; une enveloppe de reprise créée en doublon lors de la validation a
été annulée, le plan original reste actif. Aucun nouveau plan de découverte ni
appel fournisseur n'a été ajouté par cette passe d'interface. Le déploiement
VPS reste distinct de cette mise à jour locale.
