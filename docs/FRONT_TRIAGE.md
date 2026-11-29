# Croissance du corpus et triage public du front — 23 novembre 2026

**Demande utilisateur :** poursuivre de façon autonome pour obtenir davantage de sites
WordPress et repérer les fronts cassés qui pourraient, entre autres causes, avoir été
compromis. Les agences pertinentes hors de la ville recherchée restent admises.

**Choix locaux réversibles :** utiliser les références encore inexploitées, puis une
campagne sur trois villes, et présenter tous les canaux dans une seule vue du corpus.
Analyser d'abord les réponses déjà conservées ; inspecter une sélection dans des lots
distincts avec HTML et deux ressources déclarées locales au plus par page.

**Statut : découverte réelle, inspection bornée et recette locale validées.**
Les deux commandes de tests prescrites par `AGENTS.md` passent chacune 372 tests.
Les résultats de découverte ci-dessous sont consolidés après réextraction V10, sans
nouveau réseau. La validation humaine des relations et la précision terrain des règles
restent ouvertes ; aucune panne ou compromission n'est confirmée par cette livraison.

## Augmenter le corpus

Depuis la racine, avec la même base `data/triage.sqlite3` :

```bash
python3 -m wp_public_triage grow IDENTIFIANT_LOT_PARENT
python3 -m wp_public_triage discover-wp --cities Grenoble Saint-Étienne Annecy
python3 -m wp_public_triage status IDENTIFIANT_DU_LOT
python3 -m wp_public_triage resume IDENTIFIANT_DU_LOT
```

`grow` crée un lot d'extension à partir des découvertes réellement conservées et donne
priorité aux fiches liées encore jamais observées. Les arêtes gardent les vraies pages,
dates et lots d'origine. Une relance reprend le même lot ; `--new` crée explicitement
un autre budget de collecte. Les références dépassant les quotas restent des preuves.
Les URL de catégories ou de services peuvent ressembler à des fiches : leur visite
ne doit pas être comptée comme un nouveau client sans référence exploitable.

`discover-wp` accepte une à trois villes et exécute une requête Standard
`agence WordPress <ville>` par ville, avec dix résultats demandés par requête. Le même
périmètre reprend sa campagne existante ; `--new` demande une nouvelle campagne.
Le choix des trois villes est technique et réversible, sans exhaustivité régionale
promise. La requête et le résultat moteur ne prouvent ni implantation ni prestation.

| Parcours | Bornes de la nouvelle politique |
| --- | --- |
| Portfolios connus, `grow` | 50 pages internes dont 30 fiches au plus par agence, profondeur 3 ; 40 identités clientes admises par lot ; 500 GET et 900 secondes cumulées, 30 secondes par tâche. |
| Cache de `grow` | Jusqu'à 7 jours, refus inclus, sans redater la réponse ni prolonger la rétention du brut. Ce choix réduit les relectures ; il ne démontre pas l'état actuel du front. |
| Campagne `discover-wp` | 1 à 3 requêtes, 20 agences au plus, 20 pages dont 15 fiches et 15 URL clientes par agence, profondeur 3 ; 500 GET, 900 secondes cumulées, 30 secondes par tâche, cache 48 h. |
| Financement | 0,10 USD maximum décompté sur toute la base, réserves indéterminées incluses ; aucune recharge. |
| Quota technique API | 100 appels maximum sur le total du registre pour les nouvelles campagnes explicites ; les lots historiques gardent leur limite de 20. Appels précédents, contrôles et récupérations gratuites compris. |

Le quota technique local ne constitue pas un nouveau budget financier. Les deux bornes
sont contrôlées avant chaque appel ; créer un lot ou relancer la commande ne remet
aucun compteur à zéro. Les limites restent visibles et les tâches interrompues restent
reprenables dans leurs budgets persistants.

## Voir les sites, leurs sources et leur fraîcheur

```bash
python3 -m wp_public_triage serve
```

Un serveur déjà ouvert garde le code chargé à son démarrage. Pour utiliser la version
**0.6**, l'arrêter dans son terminal puis relancer cette commande ; le seul rechargement
de la page ne met pas à jour le processus Python. Aucun ancien serveur de travail
n'est arrêté automatiquement par cette livraison.

La vue **Tous les sites** regroupe les sites candidats des agences et du canal direct,
ainsi que les présentations ambiguës clairement signalées. Un site d'agence seul ou
un annuaire retiré de la sélection entreprises n'est pas compté comme prospect.
Une relation rejetée humainement demeure consultable avec son motif ; une collecte
ou une réanalyse ne l'accepte pas de nouveau.

La clé de la vue est `site_id` : plusieurs lots ou agences ne créent pas plusieurs
lignes du même site. Les variantes `www`, les domaines et les alias ne sont pas fusionnés
implicitement. Chaque site conserve toutes les sources, les vraies relations d'agence,
les contextes distincts d'identification d'entreprise, listes, notes et historiques.
Un site découvert directement ne reçoit aucune relation commerciale inventée.

La synthèse suit la date de collecte, puis l'identifiant d'observation, pas la date
d'une réanalyse locale. Une réponse bloquée plus récente ne cède pas la place à un
ancien WordPress observable. Une copie de cache sans analyse peut réutiliser la
synthèse de sa source uniquement si lien explicite, URL, date et empreinte concordent ;
ses propres identifiants et son absence d'analyse restent visibles dans l'historique.
L'historique WordPress conserve séparément chaque analyse `detected` ou `probable`,
avec observation, URL, date et preuves. Si le front répond désormais 5xx, le CMS actuel
peut rester inconnu et le WordPress antérieur reste retrouvable. Une migration vers
Shopify garde aussi cet historique, sans présenter WordPress comme actuel.
Le champ `current` de cet historique reflète uniquement la qualification CMS actuelle.
Les lots d'actualisation et d'inspection enrichissent la vue sans devenir des lots
de découverte sélectionnables ni réécrire leurs bilans historiques.

Exporter le corpus sans nouvelle collecte :

```bash
python3 -m wp_public_triage export all
```

Les fichiers vont par défaut dans `data/exports/all/` ; `--out PATH` change la destination.

| Fichier | Sélection |
| --- | --- |
| `sites.csv` | Tous les sites de la vue globale, présentations ambiguës signalées. |
| `wordpress.csv` | Sites candidats dont le CMS de la dernière synthèse est WordPress `detected`. |
| `wordpress-probable.csv` | Sites candidats dont le CMS de la dernière synthèse est WordPress `probable`, séparés des détections. |
| `wordpress-history.csv` | Sites candidats avec au moins une observation WordPress `detected` ou `probable`, même si le CMS actuel est inconnu ou différent. |
| `corpus.json` | Détail des sources, relations réelles, décisions, contextes et observations. |
| `summary.json` | Comptages de l'export et registre financier courant. |

L'export historique recoupe les listes actuelles ; ces nombres ne s'additionnent pas.
Les colonnes CMS/date d'observation et WordPress historique/date historique restent
distinctes pour éviter de présenter une ancienne détection comme une preuve actuelle.

## Analyser le cache ou inspecter une sélection

```bash
python3 -m wp_public_triage front all
python3 -m wp_public_triage front IDENTIFIANT_DU_LOT
python3 -m wp_public_triage inspect IDENTIFIANT_LOT_PARENT --sites ID_SITE_1 ID_SITE_2
python3 -m wp_public_triage resume IDENTIFIANT_LOT_INSPECTION
```

`front` analyse les observations clientes déjà enregistrées, sans appel réseau,
fournisseur ou chargement d'identifiants. Les résultats sont versionnés par
observation ; une reprise réutilise les analyses de cette version. La date de leur
calcul n'est pas une nouvelle visite du site.

`inspect` sélectionne des identités du corpus parent et crée un lot distinct : une URL
cliente déjà observée par site, puis au plus une feuille CSS et un script déclarés dans
le HTML de cette page. Les URL sont résolues depuis les attributs réellement observés,
sur l'hôte local autorisé, en excluant les exemples, scripts de suivi et ressources
externes. Le sélecteur ne cherche pas de chemins administratifs ou de fichiers cachés.
Chaque GET utilise les protections DNS/IP/TLS, robots, redirections, taille, délais et
compteurs du collecteur commun. Les refus récents restent des refus ; il n'y a pas
de contournement, de session authentifiée ou d'exécution de script.

L'inspection reprend les bornes d'actualisation : **1 à 10 sites**, **60 tentatives GET**
au total (robots, redirections et ressources compris), **180 secondes cumulées** et
**30 secondes par tâche**. Les refus de moins de **48 heures** sont réutilisés avec
leur date d'origine. HTML et ressources partagent ces mêmes quotas persistants.

La sélection, les URL, les tâches parentes et les ressources déclarées restent traçables.
Un asset manquant ou mal servi décrit uniquement la réponse de cette ressource ; il ne
prouve pas que toute la page est cassée, ni que le site est compromis. Le navigateur
peut disposer d'autres ressources ou comportements que cette inspection ne voit pas.

## Ce que les états signifient

| État de triage | Signification et limite |
| --- | --- |
| `unknown` | Observation inexploitable, partielle, bloquée, expirée ou insuffisante, notamment un squelette JavaScript. La couverture ne permet pas de conclure. |
| `no_signal` | Aucun des signaux étroits pris en charge n'est relevé dans cette réponse. Cela ne certifie ni le rendu, ni l'absence de piratage. |
| `needs_review` | Une preuve précise mérite une revue : statut HTTP, message d'erreur, maintenance déclarée ou indice faible de contenu suspect. La cause reste inconnue. |

Les règles distinguent disponibilité, erreur d'exécution et indices faibles à revoir.
Un 404/410 concerne l'URL observée. Un 5xx peut provenir du serveur ou d'un intermédiaire.
Les erreurs PHP/WordPress ou de connexion à la base ne deviennent pas des indices
automatiques de malware. Une maintenance peut être prévue. Une déclaration de
défiguration ou plusieurs liens externes masqués restent des signaux faibles.

Les diagnostics cités dans du code, des articles, témoignages ou tutoriels sont écartés
autant que les règles le permettent. Du vocabulaire médical ou de casino n'est pas
suspect à lui seul. Cette prudence peut aussi manquer une vraie erreur publiée dans un
article ou derrière un titre éditorial : la sensibilité et la précision réelles ne sont
pas mesurées. Les preuves sont bornées et affichées comme texte inerte.

L'analyse ne rend pas le CSS et n'exécute pas JavaScript. Elle ne vérifie pas les
interactions, formulaires, pages non visitées, contenu conditionnel ou comportement selon
le visiteur. Aucun test d'exploitation, rapprochement automatique de version avec une
faille ou verdict de compromission n'est inclus. La validation d'un piratage nécessite
un dossier et, selon le besoin, des accès explicitement autorisés.

## Validation et résultats

### Découverte réelle consolidée

Le corpus global contient **118 fiches : 114 sites candidats et quatre présentations
ambiguës**. Parmi les candidats, **87 sont WordPress `detected` et six `probable`**,
contre 12 et un parmi 26 candidats avant cet incrément. Les autres états restent
visibles ; ce comptage utilise une identité par site et la dernière observation
technique, sans additionner les lots qui se recoupent. Les décisions humaines restent ouvertes.

| Exécution | Résultat observé |
| --- | --- |
| Croissance `648203bed19f` | Terminée en 66,244 s actives, 56 GET ; 29 candidats dont six nouveaux sites réels ; 14 WordPress détectés et un probable, dont trois nouvelles détections WordPress. |
| Campagne `49a71e3853a5` | Résultats des trois requêtes récupérés ; terminée en 862,013 s actives, 471 GET ; 82 candidats uniques et une citation ambiguë, 72 WordPress détectés et six probables ; sept agences contributrices, aucune tâche en attente. |
| Budget global | 33 appels API, 0,005 USD confirmés + 0,004 USD de réserve historique, soit **0,009 USD décomptés sur 0,10 USD**. L'inspection et l'analyse locale ne font pas d'appel fournisseur. |

La croissance a produit 30 observations clientes avant consolidation : une ressource
Google Play initialement attribuée à tort a été exclue par la nouvelle extraction.
Les 86 observations clientes de la campagne ne représentent pas 86 identités candidates.
La réextraction V10 a réutilisé les réponses et l'historique sans requête supplémentaire.
Les exclusions automatiques restent distinctes des revues humaines.

La campagne a été reprise réellement après interruption de l'exécuteur : les tâches
terminées ont été conservées et le compteur est resté à 33 appels avant et après cette
reprise. Aucun résultat de soumission indéterminé n'a été répété silencieusement.

### Vérifications locales et front

**Vérifié localement pour la vue globale :** dix tests synthétiques couvrent deux
agences/deux lots pour le même site, sources multiples, business et agence combinés,
contextes géographiques distincts, notes/rejets/listes conservés, ancien résultat
analysé plus tard, refus récent, copie de cache prouvée et non prouvée, alias et
annuaires exclus, ainsi qu'un front 5xx ou une migration Shopify conservant le WordPress
antérieur sans détection actuelle inventée. Les lectures passent avec SQLite en
`query_only` sans écriture.

**Vérification d'interface réalisée :** revue sur ordinateur et mobile des filtres,
preuves et ressources synthétiques, sur une copie de développement. Cette vérification
ne crée aucune décision métier dans le corpus principal.

**Suite complète exécutée :** 372 tests passent depuis la racine et 372 depuis le
paquet, avec les deux commandes exactes de `AGENTS.md`. La syntaxe JavaScript a aussi
été vérifiée avec `node --check`.

**Inspection réelle terminée :** lot `ed4f432e4a6d`, dix sites WordPress, dix réponses
HTML et vingt ressources déclarées locales (une feuille CSS et un script par page).
La première exécution a consommé **60 GET et 55,9 s actives**, sans appel fournisseur.
Les dix réponses HTML et les vingt ressources sont `no_signal` ; aucune anomalie
prise en charge n'a été observée. Le résumé et le détail de ce lot sont exportés.

**Reprise vérifiée en CLI puis par la bibliothèque :** les compteurs globaux sont
strictement restés à 33 appels API, 793 GET, 464 observations, 171 analyses techniques,
171 analyses front et vingt ressources. Aucun ajout de collecte, analyse, revue, liste
ou note ; aucune décision humaine inventée. L'intégrité SQLite est valide et le
contrôle des clés étrangères ne rapporte aucune erreur.

**Vue finale du corpus :** 118 fiches, 114 candidats et quatre ambigus ; les 87
WordPress `detected`, six `probable` et 93 sites avec historique WordPress sont inchangés
après inspection. Le front compte **92 `no_signal`, 26 `unknown` et aucun `needs_review`**.
Parmi les 93 WordPress détectés ou probables, 80 sont `no_signal` et 13 `unknown`.
Ces états ne démontrent ni le bon rendu ni l'absence de compromission. Le vieux 404
Google Play est hors du corpus actif et n'est pas compté comme panne d'un site client.

**Non validé :** exhaustivité du Web, rentabilité, identité commerciale de tous les
sites, validation humaine des relations et taux de faux positifs/faux négatifs du
triage sur des cas confirmés. Aucun bug visuel ni piratage n'a été confirmé. Les anomalies
automatiques ne déclenchent aucun envoi.

## Source externe et droits

Documentation officielle revérifiée le 23 novembre 2026 : Google Organic Standard
normal coûte 0,0006 USD pour dix résultats ; profondeur et paramètres payants peuvent
augmenter ce coût. La campagne utilise des requêtes simples sans opérateur payant.
Voir [les tarifs officiels](https://dataforseo.com/pricing/google-serp/google-organic-serp-api).
La limite générale publiée de 10 000 requêtes/minute est une limite fournisseur,
distincte de notre quota local de 100 appels sur la base.
Voir [l'annonce officielle](https://dataforseo.com/update/api-rate-limit-10000-requests-per-minute).

La FAQ permet au client de conserver ses propres copies sans durée imposée ni
effacement automatique à la fin du service, mais n'accorde pas la redistribution
brute dans les conditions standard. Les restrictions du §7.1 et les droits des sources
amont restent applicables ; cet outil conserve les preuves pour son corpus interne.
Voir [la FAQ juridique](https://dataforseo.com/help-center/quick-answers-to-frequently-asked-legal-questions)
et [les conditions de service](https://dataforseo.com/terms-of-service).
