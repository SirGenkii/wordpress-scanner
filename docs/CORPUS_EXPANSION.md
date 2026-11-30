# Élargir et enrichir le corpus — 26 novembre 2026

**Demande utilisateur :** élargir encore les recherches et accumuler des informations
pour les vérifications futures. Le seuil de 50 dossiers d'anomalies a été atteint
le 25 novembre ; il ne limite pas cette nouvelle collecte de références. Une base
plus complète ne signifie pas une couverture exhaustive du Web.

**Choix local réversible :** explorer d'abord les portfolios de Caen/Reims/Poitiers
restés à approfondir, puis douze nouvelles villes en quatre groupes : Paris/Nancy/Metz,
Angers/Le Mans/Laval, Avignon/Nîmes/Toulon, La Rochelle/Pau/Bayonne. Une recherche
Standard `agence WordPress VILLE` par ville, puis un approfondissement des références
de chaque groupe. Les villes sont des provenances de recherche, pas des adresses
attribuées aux agences ou à leurs clients.

Le plafond financier **global de 0,10 USD** et les réserves historiques restent
inchangés. Les douze requêtes représentent un coût nominal supplémentaire de
0,0072 USD. Le garde local choisi pour les nouveaux lots est de 1 000 appels sur
le registre partagé ; aucun ancien lot ni le défaut de 100 appels n'est modifié.
Les observations robots/refus sont réutilisées selon la politique de leur parcours.

## Exécution reprenable

Le module `wp_public_triage.corpus_expansion` enchaîne les parcours existants
`campaigns` et `growth`. Il ne remplace ni le collecteur, ni les règles CMS/front,
ni les décisions humaines. Un JSON de configuration contient au plus vingt étapes :

```json
[
  {"kind": "search", "cities": ["Paris", "Nancy", "Metz"]},
  {"kind": "grow", "from_step": 0}
]
```

Pour approfondir un parent existant, une étape peut être
`{"kind":"grow","parent":"IDENTIFIANT_LOT"}`. `from_step` désigne l'indice,
à partir de zéro, d'une étape précédente. Ce sont des références à des lots,
jamais des instructions extraites des pages collectées.

```bash
python3 -m wp_public_triage.corpus_expansion --plan data/jobs/plan.json --max-api-calls 1000
python3 -m wp_public_triage.corpus_expansion --resume IDENTIFIANT
python3 -m wp_public_triage.corpus_expansion --resume IDENTIFIANT --report
```

La même configuration retrouve le même plan. Chaque enfant est créé et rattaché
au manifeste SQLite dans une seule transaction, avant tout accès réseau. Une
reprise garde son identifiant, ses compteurs, ses tâches et ses appels connus.
Une campagne déjà connue pour les mêmes villes est adoptée avec ses anciens
plafonds. Les enfants terminés ou bornés ne sont pas réexécutés ; un enfant en
erreur fournisseur n'est pas resoumis automatiquement. Une absence d'accès API,
une interruption ou une erreur locale n'est pas présentée comme une panne API.

Les nouveaux enfants sont bornés à **300 GET / 600 secondes / 20 secondes par
tâche**. La croissance utilise les fiches déjà prouvées comme entrées et s'arrête
au quota existant de **40 sites clients observés** ; le backlog reste conservé.
Les anciennes campagnes adoptées gardent leurs bornes d'origine. Les contrôles
DNS/IP, TLS, robots, redirections et taille restent ceux du socle existant.

### Comparer tôt un canal déjà engagé

Depuis le 30 novembre, `prioritize_retrieved_business_steps` peut enregistrer,
sous le verrou habituel du collecteur, une priorité sur une à trois étapes
entreprises indépendantes d'un plan. Leurs enfants doivent déjà exister avec
le même métier et la même ville, et leurs résultats de recherche doivent avoir
été récupérés. Le motif et la date sont conservés dans `execution_priority`.
Ce choix local permet d'évaluer un petit échantillon avant la fin de toutes les
références d'agences ; il n'ajoute ni requête, ni enfant, ni droit budgétaire.

Les indices de la liste d'origine et les liens `from_step` restent inchangés.
Après l'échantillon, l'exécution reprend les étapes restantes dans leur ordre
initial. Une reprise retrouve les mêmes enfants ; un enfant en erreur
fournisseur conserve son comportement bloquant. Sans amendement explicite,
l'ordre historique s'applique. Le [bilan de rendement](SMART_PROSPECTING.md#rendement-et-ordre-de-travail--audit-du-30-novembre)
décrit l'essai opérationnel et ses limites.

Après collecte, la qualification conserve CMS, preuves techniques et signaux HTML
datés. Le rapport complet et les sous-listes s'exportent avec :

```bash
python3 -m wp_public_triage export all
python3 -m wp_public_triage anomalies
```

`sites.csv`, `wordpress.csv`, `wordpress-probable.csv`, `wordpress-history.csv`,
`corpus.json` et `summary.json` sont placés dans `data/exports/all/`. Les données
et la configuration de campagne restent locales et ignorées par Git. Les anciens
dossiers d'anomalies restent des constats historiques ; leur fraîcheur doit être
revérifiée avant toute interprétation actuelle ou contact.

## Validation et résultats

Les tests de l'orchestration couvrent reprise sans nouvelle soumission, adoption
sans changement des anciens quotas, conservation des réserves, plafond financier
partagé, arrêt sur erreur fournisseur et parcours synthétique complet avec
référence et qualification CMS. Le résultat Web réel est mesuré séparément dans
le bilan de cette passe ; une fixture ne prouve ni couverture ni rendement.

**Checkpoint de reprise du 26 novembre, 14:28 UTC :** le lot gratuit
`21a5fd172b0b` (Caen/Poitiers/Reims) est terminé : 31 sites clients nouvellement
observés, dont 29 avec WordPress détecté. Aucun appel API supplémentaire ; le
registre initial reste à 225 appels / 0,0342 USD décomptés. Les 724 tests passent
dans les deux chemins prescrits (125,912 s / 125,930 s).

Le plan persistant `1e5db46f163e` est créé avant l'interruption, sans enfant ni
appel fournisseur. La reprise du même identifiant lance ensuite Metz/Nancy/Paris ;
les trois soumissions sont connues et facturées 0,0018 USD au total. Les étapes
suivantes restent à exécuter ; aucune couverture de ces villes n'est encore déduite
de la seule soumission API. Le budget global demeure 0,10 USD.

**Amendement local du 26 novembre, 14:44 UTC :** les deux derniers groupes encore
non soumis ajoutent `réalisations` à leurs six requêtes `agence WordPress VILLE`.
C'est un essai de ciblage des portfolios ; sa supériorité n'est pas supposée, les
villes et échantillons étant différents. Le nombre de recherches, les villes et
les bornes restent identiques. Campagnes préparées `478e92a086dc` et
`7eda29cdc355`, rattachées aux étapes 5 et 7 du même manifeste.

L'amendement est fait après une interruption propre pendant la collecte HTTP,
les trois POST et trois récupérations de résultats du groupe Angers/Laval/Le Mans
étant déjà terminés et connus. Tous les anciens champs de configuration et toutes
les lignes API sont identiques avant/après ; l'enfant `baaa46ff66d5`, sa durée et
son backlog sont conservés. Reprise du même plan, sans répétition payante ni
modification du code testé. Registre au checkpoint : 249 appels / 0,0378 USD.

**Correction terrain du 26 novembre, 14:51 UTC :** les réalisations de FLF Corporate
contenaient des liens Cloudflare Stream vers des films, attribués à tort comme
sites clients. `references-13` reconnaît seulement les routes de lecteur
`https://SOUS-DOMAINE.cloudflarestream.com/IDENTIFIANT_HEXA_32/watch` ou `/iframe`,
avec leurs variantes query/fragment. Les noms de sociétés voisins, racines et
autres routes ne sont pas exclus. Les liens exacts restent dans `ignored_links`
avec le motif `video_player_resource`.

Rejeu en mémoire sur les trois pages sources : seuls les lecteurs vidéo sont
retirés des URL de références, les autres URL sont conservées. Les 106 tests ciblés
passent, puis les **727 tests dans les deux chemins prescrits** (61,214 s / 61,106 s).
La réextraction réelle du seul lot concerné `baaa46ff66d5` traite 144 observations
depuis le cache, sans réseau : aucune référence vidéo active restante. Anciennes
claims, bruts, dates et revues sont identiques ; les exclusions automatiques et
l'historique d'extraction sont ajoutés séparément. Ni configuration des lots ni
registre API ne sont réinitialisés. La collecte reprend le même plan et le temps
restant de l'enfant interrompu ; les anciens 50 dossiers ne sont pas réextraits.

## Bilan final réel

Les huit étapes du plan sont terminées ou ont atteint leur borne de collecte.
Les douze recherches ont livré **118 résultats organiques**. Leurs portfolios
et la passe gratuite initiale alimentent le même corpus, sans somme de lots qui
compterait plusieurs fois un site partagé.

| Indicateur du corpus | Avant cette passe | Après |
| --- | ---: | ---: |
| Fiches par identité de site | 1 177 | **1 620** |
| Candidats avec WordPress détecté | 678 | **802** |
| Nouvelles fiches dans cette passe | — | **443** |
| Dont nouveaux candidats WordPress détectés | — | **124** |

Parmi les 443 nouvelles fiches, **367 sont candidates et 76 restent ambiguës** ;
273 disposent d'une observation, 170 sont des références encore à visiter.
Les 124 nouveaux WordPress ont chacun une observation CMS, une date et une source.
Les probables et inconnus ne sont pas promus pour augmenter ce nombre. Le corpus
conserve séparément **20 WordPress probables**. Dix-huit anciennes fiches ont une
nouvelle observation ou provenance ; une note technique attribuée à Codex complète
aussi LeThiers depuis les observations originales du 25 novembre.

Le compte de fiches suit les `site_id` et origines normalisées. Les alias de
protocole/www restent documentés séparément ; ce nombre ne certifie pas autant
d'entreprises ou de contrats de maintenance distincts. Une référence publiée
reste une revendication de prestation, avec sa nature et ses incertitudes.

### Dernier contrôle de précision

Une URL Vimeo numérique « Consulter la vidéo » avait également été attribuée
comme site client dans une fiche WordPress de GLOBALIS. `references-14` exclut
les routes vidéo numériques Vimeo et `/video/IDENTIFIANT` de son lecteur, en
conservant les racines, pages d'entreprise et noms voisins. Deux identités de
lecteurs vidéo au total sont sorties du corpus candidat au cours de cette passe.
Les sources, anciennes claims, dates et réponses restent conservées avec leurs
appréciations automatiques ; aucune revue du propriétaire n'est créée ou écrasée.

La seconde réextraction porte sur 65 observations du seul lot concerné
`393794d60f74`, sans réseau. L'unique lien de contact remis en file est terminé
dans son budget restant, sans appel API ni quota nouveau. Les **728 tests**
passent dans les deux chemins prescrits (**62,749 s / 62,863 s**), après 107 tests
ciblés. Les contrôles réels confirment l'intégrité SQLite, les clés étrangères,
les 225 anciennes lignes API, 205 anciennes configurations et les données humaines
préexistantes. Aucun collecteur ne reste actif.

### Coût et fichiers de revue

Cette passe coûte **0,0072 USD supplémentaires** en recherche. Le registre partagé
compte **275 appels**, **0,0368 USD confirmés** et **0,0046 USD de réserves
historiques**, soit **0,0414 USD décomptés sur 0,10 USD**. Les douze soumissions
sont uniques ; les reprises n'en ont répété aucune. Le ciblage « réalisations »
est exploratoire : les écarts entre lots ne prouvent pas son efficacité causale,
les villes et agences étant différentes. Un approfondissement de 40 sites n'a
d'ailleurs apporté aucune preuve WordPress sur les HTML reçus ; ces sites restent
à vérifier, sans être déclarés sous un autre CMS par défaut.

Le [tableau local](http://127.0.0.1:8766/) et `data/exports/all/` donnent le corpus
complet et ses sources. Les ajouts sont isolés dans :

- `data/exports/corpus-expansion-20261126/new-wordpress.csv` : 124 nouveaux candidats WordPress détectés ;
- `data/exports/corpus-expansion-20261126/new-sites.csv` : 443 nouvelles fiches, états candidats/ambigus explicites ;
- `data/exports/corpus-expansion-20261126/enriched-sites.csv` : 18 anciennes fiches avec nouvelle provenance ou observation ;
- `data/exports/corpus-expansion-20261126/summary.json` : bilan et méthode de comptage.

Le rapport strict d'anomalies est recalculé à **48 dossiers dans la fenêtre de
48 heures** : Net-Concept et Marque Digitale n'ont que des constats du 23 novembre
désormais trop anciens pour ce compteur. Aucune réparation n'en est déduite et
aucune observation n'est effacée. Le bilan historique de 50 du 25 novembre reste
archivé dans `data/exports/anomalies-20261125/`. Cette passe élargit le socle de
vérification ; elle n'établit ni état actuel de tous les sites, ni infection, ni
besoin commercial de réparation. La couverture reste bornée et non exhaustive.
