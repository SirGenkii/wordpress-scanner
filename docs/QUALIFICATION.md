# Qualification passive — incrément du 21 novembre 2026

**Autorisation utilisateur :** continuer les briques utiles et améliorer la découverte
si nécessaire, avec les limites de budget et de permissions déjà établies.
**Choix local réversible :** identifier d'abord CMS, technologies et état public depuis
les pages clientes conservées. Aucun nouvel appel fournisseur ni nouvelle visite de
site n'est nécessaire à cet incrément. Le second canal de découverte et les analyses
de sécurité restent distincts.

## Parcours livré

```bash
python3 -m wp_public_triage qualify cf9ccbf379e4
python3 -m wp_public_triage export cf9ccbf379e4
```

`qualify` analyse uniquement les observations des tâches clientes du lot et actualise
ses exports. Il ne charge aucun identifiant API. Relancer la commande réutilise les
résultats existants pour la même version ; un commit par observation permet la reprise.
`export` lit les résultats sans lancer d'analyse ni de collecte.

Les résultats résident dans la même base SQLite. La table `technical_analyses` est
ajoutée de manière compatible au schéma existant, sans réinitialiser les budgets,
relations, observations ou revues. Une paire observation/version possède un résultat
immuable et une date d'analyse ; une nouvelle version ajoute son propre résultat.
La date d'observation publique reste distincte de la date du calcul local. L'expiration
du HTML ne supprime pas les analyses historiques ni leurs preuves nécessaires.

## Interprétation

| Sortie | Signification et limite |
| --- | --- |
| CMS `detected` | Marqueur déclaratif explicite ou plusieurs familles d'assets locaux concordantes dans cette réponse. Ce n'est pas une certification de l'installation actuelle. |
| CMS `probable` | Indice local moins complet, par exemple un chemin `wp-content` seul. Une exportation statique ou une architecture headless reste possible. |
| CMS `ambiguous` | Marqueurs contradictoires, dans une page ou entre plusieurs URL observées du même site dans le lot. |
| CMS `not_observed` | Aucun marqueur pris en charge trouvé dans un document complet exploitable ; ne signifie pas « pas de WordPress ». |
| CMS `unknown` | Contenu insuffisant, tronqué, bloqué, expiré ou inexploitable ; indices éventuels conservés, sans conclusion. |
| État public | Résultat de collecte et couverture de la page : observable, partielle, refusée, erreur de collecte/HTTP, redirection non suivie, format inexploitable ou non observée. HTTP 200 ne signifie pas « site sain ». |
| Technologies | Marqueurs de frameworks ou chemins d'assets de thèmes/plugins. Les indices locaux et externes sont séparés ; ni activité ni installation ne sont vérifiées. |
| Version | Déclaration explicite d'un générateur, avec sa preuve. Un paramètre d'asset `?ver=` ne devient pas la version du cœur ou d'un plugin installé. |

La détection utilise des balises structurées et bornées. Les liens éditoriaux, exemples
de code, commentaires et textes citant WordPress ne sont pas des empreintes CMS.
Un lien API sur un autre hôte et un asset distant ne suffisent pas à identifier le
CMS local. Les marqueurs sont des données non fiables, jamais des instructions.

Les mécanismes WordPress utilisés sont documentés par les sources officielles
consultées le 21 novembre : [générateur HTML](https://developer.wordpress.org/reference/functions/get_the_generator/),
[découverte de l'API REST](https://developer.wordpress.org/rest-api/using-the-rest-api/discovery/)
et [répertoires de contenu personnalisables](https://developer.wordpress.org/plugins/plugin-basics/determining-plugin-and-content-directories/).
Les chemins sont donc des indices observés ; leur absence n'exclut pas WordPress.
Les indices frontaux sont séparés du CMS :
[générateur Astro](https://docs.astro.build/en/reference/api-reference/#generator)
et [répertoire d'assets Nuxt configurable](https://nuxt.com/docs/4.x/api/nuxt-config#buildassetsdir),
également vérifiés dans leur documentation officielle le 21 novembre.

## Vue de revue par site

`sites.csv` contient une ligne par identité de site active dans le lot, candidats et
cas ambigus explicitement distingués. Il réunit agences contributrices, relations,
décisions humaines, indices CMS/technologiques, état de collecte, couverture, URL,
dates et sources. Les alias ne sont pas fusionnés automatiquement. Les références
sans domaine restent dans `references.csv` et dans le graphe JSON.

Cette vue est **celle du lot sélectionné**, pas un état global actuel garanti du site.
Les observations plus récentes d'un autre lot ne réécrivent pas ce bilan. Au sein du
lot, la dernière collecte d'une URL prime ; un blocage récent n'est pas remplacé par
une ancienne détection positive. Les observations et analyses antérieures restent
accessibles dans `corpus.json`, avec leurs identifiants et preuves.

`corpus.json` ajoute `qualification` et `sites` au graphe de provenance. Le HTML brut
reste exclu des exports ; les décisions humaines ne sont jamais créées ou remplacées
par l'analyse technique. Une référence rejetée reste rejetée même si son site présente
des marqueurs WordPress.

## Validation et suites

Les tests couvrent faux positifs, contradictions, refus/erreurs, troncature, expiration,
idempotence, interruption entre commits, historique des versions, séparation agence/client,
déduplication par site et conservation des décisions humaines. Les résultats du lot réel
ne sont pas déduits des fixtures : la commande a réellement été exécutée sur le cache
du lot `cf9ccbf379e4` avec `technology-1`.

| Contrôle réel du 21 novembre | Résultat |
| --- | --- |
| Analyses clientes | 23 créées, avec preuves et identifiants d'observation. |
| CMS de la réponse | 11 WordPress `detected`, un WordPress `probable`, 8 `not_observed`, 3 `unknown`. Cela ne certifie pas les installations actuelles. |
| Couverture | 21 pages observables complètes, une tronquée et une bloquée. Les trois CMS inconnus incluent aussi une page complète aux assets WordPress externes seulement. |
| Vue dédupliquée | 26 lignes : 23 sites candidats et 3 présentations ambiguës séparées. |
| Relance | 0 nouvelle analyse, 23 réutilisées ; pas de doublon ni modification de résultat. |
| Collecte et budget | Toujours 181 tentatives HTTP et 12 appels API historiques dans la base ; 0,0026 USD confirmé et 0,004 USD réservé, soit 0,0066 USD décomptés. Aucun trafic de qualification. |
| Corpus et revue | Identités, observations, preuves et décisions inchangées ; aucune décision humaine créée. Intégrité SQLite vérifiée. |
| Tests exécutés | 196 tests passent depuis la racine et depuis `wp_public_triage/` avec `-t ..`, dont 26 pour le détecteur, 10 pour la persistance et 8 pour la vue/CLI. |

La v0 sert d'inspiration pour les familles de marqueurs ; son analyseur mêlant CMS et
indices de compromission n'est pas appelé par `qualify`. Collecte, identités, budget,
revue et exports du socle sont réutilisés. Les noms, URL et extraits du corpus restent
dans les fichiers locaux exclus de Git ; les fixtures de régression sont synthétiques.

**Différé :** actualisation explicite avec budget et politique de fraîcheur, listes
nommées, éventuel rendu navigateur ciblé, canal entreprises par zone. L'absence d'indice
et les difficultés de collecte ne justifient pas une visite plus intrusive.
La qualification humaine des relations et l'utilité commerciale du corpus restent ouvertes.
