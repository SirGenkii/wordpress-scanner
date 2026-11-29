# Contrôler les pages publiées et préparer des dossiers

Incrément du 24 novembre 2026. Choix local réversible dans la continuation autorisée :
compléter le contrôle d'une seule URL par quelques liens internes réellement publiés,
puis réunir les cas utiles dans des dossiers consultables hors ligne.

## Scripts réutilisables

Depuis la racine du dépôt, avec la même base et le même registre financier :

```bash
# Collecte des portfolios déjà acquis : aucune recherche API.
python3 -m wp_public_triage grow LOT_PARENT --new --entry-policy proven_reference_urls --completion-policy stop_at_client_quota --client-quota 40

# Contrôle public GET, sans URL libre ni point d'entrée deviné.
python3 -m wp_public_triage check-paths all --sites 457 480 --pages-per-site 5
python3 -m wp_public_triage resume LOT_CONTROLE

# Rapports sans nouvelle collecte ; HTML, CSV et JSON.
python3 -m wp_public_triage paths-report LOT_CONTROLE
python3 -m wp_public_triage shortlist
python3 -m wp_public_triage export all
```

`check-paths` crée un **nouveau lot explicite**. `resume` conserve son quota, ses tâches,
son temps et ses requêtes. Une reprise terminée ne crée aucun GET ou observation.
`--out DOSSIER` change la destination des rapports. `paths-report`/`export LOT_CONTROLE`
écrivent `index.html`, `paths.csv` et `paths.json`. `shortlist` écrit
`data/exports/shortlist/index.html`, `dossiers.csv` et `dossiers.json`.

Les cinq premiers dossiers rassemblent trois sites avec des alertes datées et deux
sites avec des notes Codex, sans transformer ces notes en diagnostics. Les alertes
HTML, navigateur et liens publiés gardent leurs URL et dates séparées. Un même
échec retrouvé par plusieurs contrôles n'est pas compté comme plusieurs sites.

## Politique de collecte

Un lot sélectionne de 1 à 10 sites ayant une provenance active et une URL cliente
déjà observée. L'entrée préférée est un accueil exact déjà reçu HTTP 200, sinon
l'URL connue la plus récente. Le programme ne construit jamais l'accueil à partir
du domaine. Un ancien succès ne lève pas un refus d'accès récent.

Au plus cinq pages par site, deux niveaux de liens, 200 tentatives GET et 600 secondes
cumulées ; 20 secondes et 18 tentatives au plus par tâche, plafonds globaux prioritaires.
Les robots, délais, TLS, redirections, tailles et protections IP du collecteur partagé
restent applicables. Les refus récents sont réutilisés avec leur date durant 48 heures.

Le parseur HTML est borné à 1 Mio, 20 000 nœuds, 128 niveaux et 500 ancres. Il conserve
les limites atteintes. Seules les ancres publiées dans du HTML observable autorisent
les pages suivantes : même origine exacte et même identité de site. Les alias,
autres sous-domaines, tenants de plateformes et destinations externes n'élargissent
pas ce périmètre. Une balise `base` est résolue avant ce contrôle, sans attribuer un
lien externe à l'hôte local.

La priorité va à l'accueil publié, au contact/devis et aux services, puis aux autres
pages ; les mentions légales viennent ensuite. Les query strings, fichiers, actions,
zones privées, liens `nofollow`, ancres de fragments et liens explicitement cachés ou
inertes sont exclus. Le classement est une heuristique de sélection, pas une preuve
de parcours essentiel. Une page omise par le quota n'est pas déclarée saine ou absente.
`complete` signifie que le plan borné est terminé, jamais que tout le site a été contrôlé.

Chaque lien conserve href exact, URL résolue, ancre, localisateur, URL source, date,
empreinte et observation source. Les nouvelles tâches `site_page` et analyses
`path_analyses` restent distinctes des visites clientes utilisées pour le CMS du corpus.
Elles ne créent aucune relation commerciale et ne remplacent ni décision ni note.
Les règles front et CMS existantes sont réutilisées, sans nouveau score de compromission.

## Consultation

Le tableau local ajoute un filtre « Liens internes » et une section par fiche avec
les statuts, dates et sources. Les observations HTML et navigateur précédentes
restent affichées séparément. Redémarrer un ancien serveur pour charger le nouveau code.
Le dossier HTML autonome échappe le contenu collecté et n'exécute aucun script ou
HTML du site cible. Le JSON contient des preuves et analyses, sans copie du HTML brut.
Les bases, rapports, captures et données collectées restent hors Git.

La shortlist sélectionne les sites portant un signal des règles existantes ou une
note attribuée. Elle n'est ni une liste de prospects validés ni un classement de
rentabilité. Les refus et états inconnus ne deviennent pas des alertes de panne.

## Résultats réellement observés

- Lot `83f781409cbe` : neuf sites, 37 pages observées, 81 GET ; 36 `no_signal` et une
  page `unknown`, aucune alerte des règles HTML. Ce résultat ne valide pas les formulaires,
  le rendu ni les pages non sélectionnées.
- Lot `23fc485a4892` : trois sites, trois pages observées, dix GET. L'accueil de Théâtre
  de Bulle répond HTTP 500 ; l'URL de référence Kiprun
  `/creations/lookbook-aw21-men/` répond HTTP 404. Le domaine entier de Kiprun n'est
  pas déclaré en panne. VertEvent est non observable, robots HTML/challenge : aucun
  contournement, nouveau contenu ou confirmation du précédent constat casino.
- ACL26 : les cinq URL du contrôle `83f781409cbe`, dont deux pages de service
  actuellement publiées, répondent HTTP 200. L'ancienne URL de service observée 404
  sous l'ID 1257 est distincte et conserve son alerte historique. Les succès sur ces
  autres URL ne prouvent pas son rétablissement ; elle n'a pas été retrouvée dans
  les liens sélectionnés de cet accueil.

Les contrôles de liens ne consomment aucune API. Le coût global reste décompté sur
la même base, avec sa réserve historique et son plafond autorisé de 0,10 USD.

Restent ouverts : revue humaine, mesure des faux positifs et faux négatifs sur un
échantillon indépendant, cause des erreurs, rendu et interactions, attribution et
besoin commercial de réparation. Aucun message commercial n'a été envoyé.

## Croissance et consolidation de cette continuation

Les lots de croissance réutilisent `growth`, le pipeline, le cache, les références et
la qualification existants ; aucune nouvelle source payante n'est ajoutée.

| Lot | Résultat daté |
| --- | --- |
| `7ea5c0733ab4` depuis `791cf32762fa` | 40 sites auparavant non observés ; 22 WordPress détectés dans ce contrôle, 113 GET, 125,09 s actives. |
| `7be896db031d` depuis `7ea5c0733ab4` | 40 autres sites auparavant non observés ; 33 WordPress détectés dans ce contrôle, 128 GET, 171,38 s actives. Parmi les 40 identités, une était déjà référencée sans observation cliente. |

Les deux lots sont `limited` au quota choisi de 40 ; leur reliquat n'est pas déclaré
épuisé. Les compteurs de candidats, d'identités ajoutées et de premières observations
ne sont pas interchangeables. La consolidation ne somme pas les totaux historiques
de lots qui se recoupent.

L'export `all` du **24 novembre 2026 à 22:37:32 UTC** contient **505 identités** :
493 candidates et 12 ambiguës ; 349 WordPress détectées, huit probables et 358 avec
historique WordPress. Cela représente **55 détections supplémentaires** depuis le
bilan 0.7, pas 55 besoins de réparation démontrés. La paire canonique Vinothentik
déjà prouvée ramène les détections à 348 sites après rapprochement, sans fusion
persistée ; aucune indépendance canonique exhaustive n'est revendiquée.

Le budget reste **53 appels API / 0,0114 USD décomptés**, dont 0,004 USD de réserve
historique. Cette continuation ajoute **332 GET** : 241 pour les portfolios et
91 pour les contrôles de pages, sans autre dépense API.

## Vérifications

- **517 tests passent dans chacun des deux chemins `AGENTS.md`** : 47,727 s à la
  racine et 47,258 s depuis le paquet, sans warning ni test ignoré. Les 15 nouveaux
  cas couvrent attribution, base externe, hôtes partagés, liens exclus, refus,
  interruption entre observation et analyse, budgets persistants, non-mutation du
  corpus, lecture seule, expiration et échappement des rapports.
- Reprise CLI réelle des deux lots de contrôle : code retour 0, observations,
  analyses, GET, API, décisions, notes et configurations inchangés ; aucun réseau.
- CSV contrôlés en lignes de données : 505 sites, 349 WordPress détectés, huit
  probables, 358 historiques. SQLite : intégrité valide, zéro violation de clé étrangère.
- Tableau réel : filtre sur les deux alertes récentes, fiche avec dates et preuves
  séparées, ordinateur 1440 px et mobile 390 px sans débordement ; aucune erreur
  de page lors de la recette. Shortlist HTML autonome : cinq dossiers, aucun script,
  aucun débordement aux deux largeurs. `node --check` et `git diff --check` passent.

La prochaine étape utile est de contrôler quelques URL de service supplémentaires
sur un échantillon indépendant et de confronter les dossiers à une revue métier,
sans payer de nouvelles recherches tant que les portfolios acquis restent productifs.
