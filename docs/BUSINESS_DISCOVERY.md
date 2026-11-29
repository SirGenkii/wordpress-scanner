# Découverte directe d'entreprises — 23 novembre 2026

**Demande utilisateur :** poursuivre de façon autonome avec le second canal de découverte
directe par activité et zone, réutilisant le corpus et le tableau existants.
**Choix local réversible :** premier essai `plombier Lyon`, au plus dix sites candidats.
Le métier n'est pas une préférence commerciale confirmée ; il reste un paramètre.

## Parcours réutilisable

```bash
python3 -m wp_public_triage business --city Lyon --activity plombier
python3 -m wp_public_triage business --city Grenoble --activity plombier --max-api-calls 100
python3 -m wp_public_triage resume IDENTIFIANT_DU_LOT
python3 -m wp_public_triage serve
```

La commande reprend par défaut le dernier lot de même ville et activité, avec ses
résultats et compteurs. Une nouvelle recherche exige `--new`. `--max-cost-usd 0.10`
reste le plafond global autorisé, partagé avec les lots d'agences dans la même base.
Ni la création d'un lot ni sa reprise ne réinitialisent ce budget.
L'activité attend un métier en texte simple : les opérateurs de recherche susceptibles
de majorer le coût ne sont pas une option de ce parcours.

**Option explicite des nouvelles campagnes :** `--max-api-calls 100` choisit une
borne technique allant jusqu'à 100 appels sur le total du registre, anciens appels
compris ; elle n'ajoute pas 100 appels au compteur et ne relève pas le plafond financier.
Les lots historiques gardent leur configuration à 20. Si un lot de même ville/activité
existe avec une limite différente, la commande refuse de la modifier silencieusement :
reprendre ce lot avec ses paramètres ou demander explicitement `--new` pour un autre lot.

1. Une requête Google Organic Standard normale, dix résultats, France et français.
2. Résultats exacts conservés ; annuaires, plateformes, réseaux sociaux, emplois et
   pages éditoriales repérées comme tels. Un lien moteur non résolu ne devient pas un site.
3. Pour chaque candidat, page d'entrée puis jusqu'à deux pages internes de qualification.
4. Identité affichée, offre d'activité, adresse et zone desservie extraites avec preuves.
5. CMS et état public de la page d'entrée analysés par la brique passive commune.
6. Même tableau, mêmes identités de sites, notes et listes ; provenance du canal explicite.

## Limites et fournisseur

| Paramètre | Borne du premier incrément |
| --- | --- |
| Recherche | Une requête par lot ; dix sites maximum. Les exclusions peuvent réduire ce nombre. |
| Pages | Trois par site, 100 tentatives GET au total, robots et redirections compris. |
| Temps | 600 secondes cumulées, attente fournisseur comprise ; 30 secondes par tâche de page. |
| Source | Connecteur DataForSEO Standard existant, sans nouvelle option payante ni nouveau compte. |
| Coût/appels | Plafond partagé 0,10 USD ; 20 appels API pour le pilote historique, jusqu'à 100 par option explicite des nouvelles campagnes, toujours calculés sur le total de la base. Réservations indéterminées comptées. |
| Attente | Contrôle de disponibilité toutes les 120 secondes, borné par les limites persistantes. Une soumission payante n'est jamais répétée silencieusement. |
| Reprise | Résultats API et tâches terminées réutilisés ; une limite atteinte n'est pas augmentée par la reprise. |
| Cache/accès | Cache direct de 24 heures, dates et expiration conservées, refus inclus. Protections publiques DNS/IP/TLS/robots/taille du collecteur réutilisées. |

Une vérification préalable réserve la place nécessaire aux appels avant une nouvelle
soumission ; elle évite de payer une tâche impossible à récupérer sous le plafond.
Une soumission déjà enregistrée peut encore utiliser les appels restants pour sa récupération.

Sources officielles revérifiées le 23 novembre :
[tarification Organic](https://dataforseo.com/pricing/google-serp/google-organic-serp-api),
[résolution GoTo](https://dataforseo.com/update/new-goto-url-limits-and-how-this-affects-your-results),
[FAQ juridique](https://dataforseo.com/help-center/quick-answers-to-frequently-asked-legal-questions)
et [conditions](https://dataforseo.com/terms-of-service).
Le tarif normal retenu reste 0,0006 USD pour dix résultats, récupération gratuite.
Le délai publié est d'environ cinq minutes en moyenne, avec une cible de 45 minutes :
un traitement complet n'est donc pas garanti dans le budget de temps du pilote.
Les résultats indéterminés ou encore en attente restent identifiables.
L'usage reste interne ; aucune redistribution des réponses brutes n'est ajoutée.

Après le pilote historique, le registre atteignait 19 appels sur les 20 autorisés techniquement.
L'appel restant ne suffisait pas à une nouvelle recherche complète sous cette
configuration. **Choix local réversible de la version 0.7 :** les nouvelles campagnes
peuvent demander explicitement la borne technique 100, distincte du plafond financier
global de 0,10 USD. Le pilote historique et ses preuves ne sont pas réécrits.

## Attribution et géographie

Une occurrence dans la recherche, un titre « Plombier Lyon » ou un nom de domaine ne
prouvent ni le nom de l'entreprise ni son implantation. Un JSON-LD est une déclaration
du site, conservée comme donnée inerte ; aucun contexte externe n'est chargé.

| Dimension | États utiles |
| --- | --- |
| Identité | Nom propre déclaré avec preuve, candidat ou ambigu. Une marque de site seule reste candidate. |
| Activité | Offre observée, inconnue ou ambiguë ; métier d'un client d'agence, emploi et conseil éditorial exclus. |
| Géographie | Adresse de l'éditeur dans la ville observée, zone desservie seulement, inconnue ou ambiguë. |
| Qualification automatique | Identité observée + activité observée + adresse dans la ville observée. Jamais déduite du CMS. |
| Revue humaine | Retenir, écarter ou laisser ambiguë l'identification, avec motif ; séparée des décisions agence–client. |

Les adresses de clients, fournisseurs et partenaires ne sont pas celles de l'éditeur.
Il en va de même pour les adresses d'hébergeurs et d'agences créatrices. Une déclaration
explicite d'intermédiaire de mise en relation rend l'activité d'exécution ambiguë,
même si la page d'accueil contient un JSON-LD de métier.
Un pays explicitement contradictoire ne permet pas de qualifier Lyon en France ; un
pays absent reste une limite indiquée. Les noms commerciaux et raisons sociales qui
se contredisent restent à examiner. Les pages partielles et bloquées ne fournissent
pas de qualification complète.

## Persistance commune et revue

`business_targets` relie lot, site et organisation candidate. `business_assessments`
conserve les extractions par observation/version, avec sources, dates et localisateurs.
Les résultats fournisseur et arêtes de tâches gardent les provenances exactes.
`organization_roles` permet plusieurs rôles sans remplacer le rôle ou le nom d'une
organisation existante. Le champ historique `tasks.agency_id` référence l'organisation
porteuse de la tâche ; son emploi technique ne crée pas une relation d'agence.

Les identités de sites sont les mêmes que celles des références d'agences. Une seconde
provenance garde listes, notes, observations et décisions antérieures. Les alias ne
sont pas fusionnés automatiquement. Aucune référence de portfolio ni revendication
commerciale d'agence n'est fabriquée pour représenter la découverte directe.

La revue d'identification est stockée séparément dans `business_reviews`. Les choix
sur un même site, une même activité et une même ville restent visibles dans les lots
suivants ; une autre activité ou ville ne les reprend pas implicitement.
Le tableau présente les preuves d'identité, activité, adresse et requête d'origine.
Le CSV ajoute canal, nom observé et états de qualification. Les exports JSON préservent
les évaluations et leurs preuves, sans HTML brut ni secrets.

L'actualisation commune reste disponible pour les sites directement découverts : elle
renouvelle la page technique dans un lot distinct, sans inventer une relation d'agence.
Les preuves d'identification initiales restent datées ; leur collecte complète relève
d'un nouveau lot de découverte. Le tableau ne les présente pas comme revérifiées par
la seule actualisation technique.

## Validation et limites commerciales

Tests synthétiques : filtrage des sources, rôles partagés, rapprochement avec un site
déjà issu d'une agence, provenance, reprise, plafonds financiers et HTTP, erreurs,
adresses trompeuses, pays contradictoires, métier d'un client et conservation des choix humains.
La fiche directe et sa décision ont aussi été vérifiées dans le navigateur sur une
base synthétique isolée ; aucun choix de test n'est écrit dans le corpus principal.

### Résultat réel du lot `6c4ee281aa7d`

| Mesure | Résultat observé |
| --- | --- |
| Recherche | Dix résultats organiques réels ; sélection finale : trois sites candidats, cinq annuaires et deux plateformes écartés. |
| Collecte | Onze pages terminées, 23 tentatives GET, environ 385 secondes actives, attente fournisseur comprise. |
| Correction de sélection | Deux annuaires avaient été visités ; leurs cibles et preuves restent dans `excluded_targets`, distinctes des trois candidats actifs. Aucun enregistrement n'est supprimé. |
| Attribution | Un intermédiaire déclaré, une identité contradictoire avec adresses hors zone et un site présentant identité/activité/adresse lyonnaise déclarées. Un seul répond automatiquement aux trois critères ; aucune identité juridique n'est certifiée. |
| CMS | Un WordPress détecté parmi les trois candidats actifs, sur la fiche dont l'identité et l'implantation restent à examiner ; aucun marqueur pris en charge sur les deux autres. |
| Coût | 0,0006 USD supplémentaire. Global : 0,0032 USD confirmé + 0,004 USD réservé, soit 0,0072 USD décomptés sous le plafond de 0,10 USD. |
| Appels | 19 au total : le nouveau lot a utilisé compte, soumission, quatre contrôles gratuits et récupération gratuite. |
| Reprise réelle | Aucun appel ni aucune page supplémentaire en reprenant le lot terminé. |
| Historique | 11 analyses `business-1`, puis 8 `business-2` et 8 `business-3` conservées. Corrections de sélection et réanalyses effectuées sans réseau. |
| Choix humains | Aucune décision de revue, note ou liste de test ajoutée à la base principale. Les choix précédents restent intacts. |

La sélection `business-selection-2` exclut les annuaires vus sur le terrain.
`business-2` relève l'intermédiation explicite et préserve les adresses hors zone ;
`business-3` écarte aussi l'adresse de l'hébergeur de celles de l'éditeur. Les noms,
URL, extraits et données collectées restent locaux, exclus du dépôt. Les fixtures
versionnées sont synthétiques. Ces résultats montrent le bruit d'une requête locale,
pas trois entreprises de plomberie lyonnaises vérifiées.

La découverte d'un WordPress ne prouve pas un besoin de réparation. La précision terrain,
la couverture géographique et le rendement commercial restent à mesurer. La qualification
d'anomalies publiques et les analyses de sécurité sont des incréments distincts.

## Essai Grenoble — livraison 0.7

Le lot Grenoble utilise l'option explicite `--max-api-calls 100`, dans le même registre
financier. La sélection conserve notamment Bilik et Indeed comme sources écartées,
avec leurs résultats et motifs ; un annuaire ou une offre d'emploi ne devient pas
une entreprise de plomberie. Les corrections de sélection et leurs versions restent
consultables au lieu d'effacer les découvertes initiales.

La note automatique n°2, auteur `codex`, signale le rôle d'opérateur à clarifier pour
« Plombier Grenoble SAM ». Marque/adresse déclarées et siège de l'éditeur sont des
preuves distinctes ; leurs différences ne certifient ni implantation, ni intermédiation.
Aucune décision humaine n'est créée par cette note. Voir [notes et preuves 0.7](BROWSER.md).

Le lot `07f3348dbed2` a terminé avec 20 GET et 260,98 secondes actives, une soumission
Standard nominale à 0,0006 USD. Dix résultats ont été conservés ; la sélection produit
trois candidats actifs, dont deux WordPress détectés, et garde deux cibles historiques
exclues (Bilik annuaire, Indeed emplois). Les autres résultats restent des découvertes
sourcées sans devenir automatiquement des entreprises. Aucune relation d'agence n'est créée.
Les observations partielles et ambiguës ne sont pas promues en établissements certifiés.
Le budget global et le bilan consolidé 0.7 sont suivis dans [le guide de livraison](BROWSER.md).
