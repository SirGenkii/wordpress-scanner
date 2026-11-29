# Premier incrément — livraison du 20 novembre, extension du 21 novembre 2026

La progression suivante autorisée par le propriétaire est documentée dans
[Qualification passive](QUALIFICATION.md). Elle réutilise la base et les observations
de cette livraison, sans relancer de collecte ni changer les décisions humaines.

## Résultat et preuve réelle

**Demande utilisateur :** implémenter le premier incrément, scripts propres et réutilisables,
avec un plafond de **0,10 USD** sur le crédit d'essai DataForSEO et Lyon comme premier lot.

**Implémenté et testé :** paquet Python modulaire, connecteur DataForSEO Live et Standard,
collecte HTTP bornée, extraction contextualisée, base SQLite, provenance, déduplication
prudente, reprise, réanalyse locale historisée, décisions de revue et exports. Aucun modèle,
navigateur, diagnostic de sécurité ou envoi commercial n'est déclenché.

**État actuel : le parcours terrain fonctionne après validation du compte et passage au
mode Standard ; la recette humaine reste à faire.** Un lot a effectivement recherché
des candidats, parcouru des pages de références puis observé des sites cibles. Trois cas
avec une revendication publiée et une page cible HTTP 200 ont été examinés par Codex.
Cette revue automatique ne crée aucune décision humaine `accepted` et ne démontre ni
le rendement commercial ni une maintenance actuelle.

Les noms, URL, adresses et extraits du corpus restent dans la base et les exports locaux
exclus de Git. Ce document ne versionne que les résultats techniques agrégés.

### Extension réelle du 21 novembre

**Demande utilisateur :** récupérer davantage de sites et admettre les agences hors de
Lyon qui remontent dans les recherches. **Choix local réversible :** approfondir les
résultats existants avant de payer une autre recherche. La commande `extend` crée un
lot lié au parent, sans charger d'identifiants ni contacter le fournisseur.

| Vérification de l'extension `cf9ccbf379e4` | Résultat observé |
| --- | --- |
| Source et géographie | Résultats exacts du lot `2b0ecec52f77`, requête/date/API d'origine conservées. Politique `search_relevance` : offre WordPress requise, adresse lyonnaise non obligatoire. |
| Collecte | 100,376 secondes actives, 82 tentatives GET ; 66 observations, dont 28 réutilisées et 38 nouvelles. |
| Tâches | 62 terminées, 2 bloquées, 2 partielles. Les refus récents sont réutilisés, sans nouvelle tentative. |
| Sites candidats | **23 distincts** : 4 conservés, 6 anciens ambigus mieux extraits, **13 domaines supplémentaires**. Répartition entre les trois agences contributrices : 1, 11 et 11. |
| Observation des cibles | 21 complètes HTTP 200 ; une bloquée par robots illisible ; une HTTP 200 tronquée/partielle. |
| Ambiguïtés | 3 présentations conservées séparément ; les références sans cible incluent cartes répétées et cartes résolues ailleurs, sans promesse de nouveaux clients. |
| Offre et implantation | 5 agences avec offre WordPress observée, dont 2 avec indice d'adresse dans la zone. Ces dimensions restent distinctes. |
| Provenance et alias | Chaque tâche client remonte au résultat fournisseur ; dates des pages réutilisées identiques aux sources, expiration inchangée, alias datés conservés sans fusion automatique. |
| API et budget | Toujours 12 appels et 0,0066 USD décomptés au sens conservateur ; **aucun coût API supplémentaire**. |
| Revue humaine | Toujours 0 décision ; la recette humaine reste ouverte. |

Les contrôles de contenu distinguent créations WordPress, migrations depuis d'autres
CMS, migrations vers du statique et architecture headless. Les 23 références ne sont
pas présentées comme 23 WordPress actuels. Cette identification technique viendra
enrichir la même base dans un incrément ultérieur.

**Bornes de l'extension :** 20 pages, 12 fiches et 12 URL clients par agence,
profondeur 3 ; toujours 300 GET et 600 secondes par lot explicite. Cache inter-lots
48 heures, y compris refus, avec dates et expiration initiales ; l'extraction est
réévaluée selon le rôle courant. Le plafond financier reste partagé entre tous les lots.

### Première exécution du 20 novembre

Le tableau suivant conserve le bilan à sa livraison initiale. La réanalyse ultérieure
a retrouvé six cibles dans le cache et la reprise a traité quatre tâches clients
supplémentaires grâce au cache de l'extension, sans nouveau GET ni appel API ; les
bilans courants restent consultables dans `status` et les exports locaux.

| Vérification réelle initiale | Résultat observé |
| --- | --- |
| Authentification et contrôle du compte | Réussis ; réponse applicative valide, coût retourné 0 USD. Identifiants jamais affichés. |
| Lot Standard terminé | `2b0ecec52f77` ; 265,145 secondes actives, attente fournisseur comprise. |
| Collecte des pages | 99 tentatives GET, robots et redirections compris. |
| État des tâches | 42 terminées, 5 bloquées, 1 partielle, 13 écartées automatiquement. |
| Candidats et qualification | 9 organisations candidates initiales ; 2 possèdent des preuves automatiques d'offre WordPress et d'adresse dans la zone. Cela reste une qualification à revoir. |
| Appels API persistants | **12 au total dans la base**, lots et contrôles précédents compris. |
| Coût global | **0,0026 USD confirmé**, plus **0,004 USD réservés** pour les échecs initiaux sans coût connu : **0,0066 USD engagés au sens conservateur**, sous le plafond de 0,10 USD. |
| Reprise réelle | Interruption par SIGINT, puis reprise avec les observations et compteurs conservés, sans nouvelle soumission ni coût API supplémentaire. |
| Revue humaine | 0 décision enregistrée ; le critère de recette exigeant une référence acceptée humainement reste non validé. |

### Historique conservé, sans réinitialisation du budget

1. Le lot initial `693b21c7f087` a réussi le contrôle du compte mais rencontré des refus
   de recherche, dont un HTTP 403 confirmé. Il n'avait collecté aucune page de site.
   Ses deux réservations de recherche sans coût connu restent comptées, soit 0,004 USD.
2. Le propriétaire a ensuite indiqué avoir validé son compte. Le nouveau lot Live
   `9373ec2e0507` a obtenu une première recherche réelle à 0,002 USD et dix URL indirectes
   de moteur ; la deuxième recherche a échoué avec un coût retourné nul. Les liens
   indirects n'ont pas été transformés en identités d'agences.
3. Le lot Standard `2b0ecec52f77` a soumis une tâche normale à **0,0006 USD**, effectué
   trois contrôles de disponibilité gratuits, puis récupéré gratuitement les résultats.
   Il a obtenu des cibles directes et exécuté le parcours de pages.

Le choix Standard et la distinction entre URL de moteur indirecte et cible directe
s'appuient sur la [mise à jour officielle DataForSEO du 2 novembre 2026](https://dataforseo.com/update/new-goto-url-limits-and-how-this-affects-your-results).
Les URL indirectes restent des découvertes non résolues, avec leur provenance ; elles
ne constituent ni une agence ni une autorisation de contourner un refus réseau.

Le ciblage implémenté est **France dans les paramètres du moteur, Lyon dans les requêtes**,
sans prétendre que le moteur filtre strictement les agences implantées dans la commune.
L'implantation et l'offre WordPress sont observées séparément sur les pages visitées.

Le HTTP 403 initial n'est plus le blocage courant : des recherches ont réussi après la
validation du compte. L'historique ne prétend pas identifier à lui seul la cause technique
exacte de l'ancien refus. Les diagnostics affichent HTTP et code applicatif numérique
lorsqu'il existe, sans recopier les réponses brutes ni les identifiants. Aucune recharge
n'a été effectuée.

## Code réutilisé et découpage livré

| Fichier | Responsabilité |
| --- | --- |
| `collection.py` | HTTP public en GET, validation DNS/IP, connexion épinglée, TLS, robots, redirections, taille et échéance réelle. |
| `dataforseo.py` | Configuration inerte, authentification API sur hôte fixe, Live et soumission/récupération Standard, contrôle des réponses et coûts, sans répétition silencieuse d'une tâche facturable. |
| `discovery.py` | Sélection des candidats, distinction des annuaires et des redirections de moteur non résolues ; aucune identité créée depuis un simple relais. |
| `references.py` | Liens exacts, contexte et localisateurs, offres WordPress, adresses et références non résolues ; observations automatiques uniquement. |
| `schema.sql`, `storage.py` | Organisations, sites, tâches, arêtes de provenance, observations, relations, preuves et revue ; compteurs transactionnels. |
| `pipeline.py` | Parcours borné, extension des découvertes existantes, cache inter-lots et reprise sans remise à zéro du budget. |
| `reanalysis.py` | Réextraction des observations locales, versions conservées et évaluations automatiques des anciennes propositions, sans nouvelle requête. |
| `reporting.py`, `exporting.py` | Fin de traitement distincte de la recette, exports atomiques JSON/CSV avec provenance complète et historique des décisions. |
| `cli.py`, `__main__.py` | Commandes de lancement, import, reprise, extension, état, export, revue et `reextract`. |

Les protections réseau et les cas de test utiles de la v0 ont été réutilisés, puis corrigés.
Son script historique utilise maintenant le transport commun. Le nouveau parcours n'importe
ni ses détecteurs d'incident ni sa logique de découverte limitée aux liens directs.

## Vérifications locales

Commande exécutée depuis la racine :

```bash
python3 -m unittest discover -s wp_public_triage/tests -v
```

La suite étendue conserve les 24 tests v0 et ajoute des régressions sur les risques du
nouveau parcours. **152 tests passaient à la livraison de l'extension**, dans les deux
chemins indiqués par `AGENTS.md`. L'ajout suivant de la qualification porte la suite
courante à **196 tests réussis** ; voir [ses vérifications](QUALIFICATION.md).
La couverture du premier parcours comprend :

- chaîne agence → portfolio → fiche → client et preuves exactes ;
- deux agences, deux lots et plusieurs liens d'un même site, sans perte de provenance ;
- interruption, réouverture de la base et récupération d'une tâche en cours ;
- coût indéterminé, concurrence de réservations, plafond financier et limite d'appels partagés ;
- échéances couvrant DNS et lecture lente, fermeture des processus et grands résultats ;
- robots incompréhensibles, refus, troncature et limites du parseur ;
- absence de confusion entre CMS et offre, ou entre adresse de client et adresse d'agence ;
- survie des décisions humaines, export complet entre lots, neutralisation CSV, rétention du brut.
- soumission Standard conservée à la reprise, récupération gratuite et redirections de
  moteur non utilisées comme identités ;
- correction d'attributions depuis articles, cartes de services et liens cartographiques,
  avec historique des évaluations automatiques distinct de la revue humaine.
- extension sans API ni identifiants, découverte d'autres fiches, réutilisation des refus
  de la veille et renouvellement du cache expiré ;
- provenance réelle héritée entre lots, qualification géographique distincte de l'adresse,
  budgets clients/fiches séparés et survie des décisions humaines ;
- cartes visuelles nommées, études de cas sous rubrique d'actualités, catégories et archives.

La reprise du lot réel a été exécutée après une interruption SIGINT : aucun coût API
supplémentaire ni nouvelle soumission n'a été ajouté par cette reprise.
Les exclusions Git de `.env.local`, bases et sorties ont été vérifiées. Aucun secret ou
contenu collecté n'est ajouté au dépôt.

### Réanalyse et faux positifs observés

Le terrain a montré des attributions erronées : ressource cartographique présentée comme
site client, citation de prestataire dans un article de conseil, carte de service ou conseil
générique traité comme référence sans URL. Une réanalyse locale avec la version 2 de
l'extracteur a évalué **12 anciennes propositions comme exclues**, sans requête supplémentaire.
Les propositions et leurs preuves restent dans l'historique ; les évaluations automatiques
ne remplacent aucune décision humaine.

La version 3 vérifiée et réappliquée au cache resserre aussi la distinction entre liens de prix,
profils d'intervenants et sites clients, ainsi qu'entre réalisations clients et sites conçus
pour illustrer une approche. Ces derniers peuvent constituer des créations revendiquées,
mais ne suffisent pas à établir une relation commerciale. Les résultats détaillés et
leur contrôle restent locaux ; le bilan ne doit pas compter ces catégories comme clients
acceptés par le propriétaire.

La version 4, utilisée pour l'extension, extrait les noms locaux des cartes visuelles,
conserve les vrais chemins d'études de cas sous les actualités et distingue catégories
de portfolio, pages de services et fiches. Les archives restent des ressources de
preuve ignorées comme cibles clients. Les six anciens domaines reclassés existaient
déjà dans le corpus : ce rattrapage ne devient pas une découverte de six nouveaux domaines.

La version 5, réappliquée aux deux lots sans trafic réseau, exclut également un bloc
introductif de catégorie pris à tort pour un client sans domaine. Les 23 cibles et les
19 cartes de réalisations de l'échantillon restent identiques. Les 35 relations sans
cible encore proposées comprennent des répétitions et des cartes dont une autre fiche
a déjà résolu le domaine ; elles ne représentent pas 35 clients supplémentaires.
L'ancienne proposition reste historisée avec une évaluation automatique d'exclusion.

## Utilisation et limites

Voir les commandes du [README](../README.md). Le collecteur borné et le verrou d'exécution
nécessitent Linux/Unix avec `fork` et `fcntl` ; aucune dépendance Python tierce n'est requise.
Les exécutions CLI d'une même base sont verrouillées. Un intégrateur appelant directement
`run_batch` doit lui aussi sérialiser les exécutions d'une base ; les réservations financières
restent atomiques indépendamment de cette sérialisation.

Le budget de 0,10 USD et la limite de 20 appels API s'appliquent à **tous les lots de la même
base**. Ne pas changer de base pour réinitialiser ce plafond. Les réservations sans coût
connu restent décomptées. Les tentatives GET, robots, DNS et redirections sont aussi comptées,
y compris en cas d'échec. Les comptes rendus distinguent coût confirmé et réserve inconnue.

Une interruption brutale débite conservativement le temps depuis le dernier checkpoint,
y compris un éventuel temps d'arrêt ; elle ne donne pas un nouveau budget de dix minutes.
Après une limite atteinte, la base conserve les tâches en attente ; étendre les limites est
une décision distincte, pas un effet automatique de `resume`.

Les alias de redirection sont conservés comme preuves, sans fusion automatique des identités
`www`/sans `www` ou de domaines différents. La syntaxe équivalente (IDNA, casse d'hôte,
port standard) est normalisée ; l'adresse exacte et le href restent dans les preuves.
Les espaces multi-sites à chemins partagés reconnus sont séparés. Les cas inconnus exigent
une revue avant toute fusion ; la fusion manuelle d'identités n'est pas encore une commande.

Les réponses brutes locales expirent au bout de 30 jours au prochain accès à la base ; les
extraits et métadonnées nécessaires restent attachés aux preuves. L'export exclut le HTML
brut. JavaScript n'est pas exécuté. Les références et qualifications automatiques doivent
être revues ; une décision acceptée atteste une lecture de la revendication publiée,
sans certifier la propriété actuelle ni la maintenance.

La commande `reextract IDENTIFIANT_DU_LOT` réévalue les observations locales disponibles,
sans nouveau trafic. Elle conserve les versions d'extraction et marque les propositions
automatiques exclues ou remplacées ; les décisions humaines gardent leur auteur, leur date
et leur motif. Les versions ne doivent pas être confondues avec de nouvelles observations
du site à une autre date.

**Prochaine étape utile :** revoir les exports de l'extension avec leurs sources,
états de collecte et appréciations automatiques, puis identifier le CMS actuel des
cibles utiles en réutilisant les observations disponibles.
Une revue humaine doit accepter ou rejeter les relations avant de considérer la recette
humaine comme achevée. Les lots et leurs compteurs historiques restent conservés dans
la même base. Les limites atteintes ne promettent pas un portfolio entièrement parcouru.
