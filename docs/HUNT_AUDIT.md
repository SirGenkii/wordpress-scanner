# Audit de départ — objectif de cinquante sites WordPress à revoir

Audit du 24 novembre 2026, en lecture seule de `data/triage.sqlite3` et du code.
Aucune requête vers un site cible, aucun changement des données ou décision de revue
n'a été effectué par cette procédure. Les collectes exécutées parallèlement par
l'exécuteur font évoluer les compteurs ; les chiffres ci-dessous sont des points datés,
pas une mesure définitive du Web.

## Le stock initial ne contient pas cinquante pannes dissimulées

Au point de départ de la continuation : 505 identités dans le corpus, 1 430
observations HTML. Les observations `client`, copies de cache comprises, se
répartissaient ainsi : 513 HTTP 200, trois HTTP 404, un HTTP 500, six HTTP 403,
quatre HTTP 301, un HTTP 302, 77 sans statut. Ces nombres ne sont pas des sites
uniques ni des diagnostics de panne.

```sql
SELECT json_extract(o.page_json,'$.status') AS status, count(*) AS observations
FROM observations o JOIN tasks t ON t.id=o.task_id
WHERE t.kind='client'
GROUP BY status;
```

Le seul HTTP 500 client initial est Théâtre de Bulle, observation 681, retrouvé
plus tard comme `site_page` 1372. Les deux références 404 utiles au bilan précédent
sont ACL26 et une ancienne URL de création sur Kiprun ; le domaine entier ne doit
pas devenir « en panne ». Une troisième observation 404 concernait Google Play,
qui ne constitue pas un site client WordPress à qualifier.

Une lecture bornée du texte visible des pages déjà conservées n'a pas révélé un
stock supplémentaire d'erreurs critiques, de maintenance ou de pages suspendues.
Les occurrences de « casino » incluent une vraie activité de casino et des mentions
ordinaires dans d'autres activités ; le terme isolé ne justifie pas une alerte.
De même, « Coming Soon » peut désigner une seule ouverture à venir sur un site actif.
Ce contrôle exploratoire n'est pas une mesure de rappel du détecteur.

## Critères de comptage recommandés

- Une identité WordPress possède sa propre preuve locale/déclarée et datée, ou un
  historique WordPress explicite. Le CMS de l'agence ne suffit jamais.
- `detected`, `probable` et historique restent distingués. Le compteur strict peut
  s'appuyer sur `detected` ; un second compteur indique les signatures probables
  sans gonfler silencieusement le premier.
- Une anomalie porte sur une URL, une observation et une date identifiables. Un
  404 ne compte comme problème actuel de navigation que si un lien client publié
  et daté l'établit ; une ancienne référence d'agence seule reste à part.
- Les refus, robots non interprétables, TLS/DNS et délais dépassés restent
  indéterminés. Les ressources bloquées par notre politique ne prouvent pas une panne.
- Plusieurs URL ou contrôles d'un même site ne multiplient pas les sites. Les
  alias www/HTTP/HTTPS prouvés doivent être rapprochés dans le compteur, sans effacer
  les identités et preuves historiques.
- Les cinquante cas recherchés ne constituent ni cinquante piratages, ni cinquante
  prospects qualifiés : cause, exploitation commerciale et relation restent à revoir.

## Signature WordPress d'une page d'erreur

Le corps reçu HTTP 500 pour Théâtre de Bulle (observation 1372, 2 696 caractères)
conserve simultanément : titre exact `WordPress > Erreur`, `body#error-page`,
`div.wp-die-message`, message d'erreur critique et lien de support WordPress officiel.
L'analyse `technology-1` ne le qualifie pas, car elle s'arrête sur l'état HTTP.

Une évolution séparant état public et empreinte de corps reçu peut conserver une
signature **probable** de modèle d'erreur WordPress. Le titre seul, le statut 500
ou la mention WordPress dans un article ne suffisent pas. Une signature imitable
ne certifie pas une installation active. Cette évolution ne doit pas convertir
un refus, un challenge ou une erreur de transport en preuve CMS.

## Gisements gratuits et biais d'acquisition

Au premier audit, les URL de projets/portfolios pending et jamais observées étaient
réparties notamment entre Héméraphore (30), Marque Digitale (30), Gemeos (30),
Coqpit (25 avant retrait des doublons et sources erronées), Ici-et-Là (8), Debussac (6).
Le stock connu permet donc de poursuivre sans nouvelle dépense moteur.

```sql
SELECT t.agency_id, org.name, count(DISTINCT t.url) AS urls
FROM tasks t JOIN organizations org ON org.id=t.agency_id
WHERE t.kind IN ('project','portfolio') AND t.state='pending'
  AND NOT EXISTS (
    SELECT 1 FROM observations o JOIN tasks old ON old.id=o.task_id
    WHERE old.url=t.url
  )
GROUP BY t.agency_id ORDER BY urls DESC;
```

Les portfolios peuvent surreprésenter des sites récents ou entretenus. Pour
augmenter le rendement en anomalies sans abaisser les critères, des recherches
publiques ciblées sur des messages d'erreur exacts constituent un canal complémentaire
possible. Chaque résultat doit ensuite être reçu par le collecteur protégé et
qualifié ; un résultat moteur, forum ou tutoriel n'est pas un cas acquis.

## Deux régressions de collecte corrigées

### Les contrôles clients ne sont pas des sources d'agence

`growth._seed_known_projects` sélectionnait tous les rôles autres que `client`.
L'ajout ultérieur de `site_page` rendait les réalisations internes d'un client
éligibles sous l'agence d'origine. L'audit a trouvé quatre tâches Aumélec ainsi
amorcées sous Coqpit : 2770/2771, lot `7be896db031d`, et 3020/3021, lot `a922068e0aac`.

À la vérification après interruption de ce dernier lot :

- 2770/2771 restaient pending, sans GET, observation, claim ou enfant.
- 3020/3021 avaient été visitées, chacune en HTTP 404 après deux GET (robots et
  page), observations 1461/1462 ; aucune revendication ni tâche descendante n'avait
  été créée.

Le correctif restreint les extractions et rejeux de croissance aux rôles explicites
`agency`, `portfolio`, `project`, `qualification`. La régression synthétique couvre
`client`, `site_page`, `front_asset` et `browser`. L'exécuteur peut écarter les quatre
tâches avec motif explicite tout en gardant les URL, arêtes, GET et observations.

Il existe par ailleurs une vraie piste cliente : l'accueil Aumélec 1338 publie ces
liens de réalisations, mais le premier contrôle de chemins ne les avait pas suivis
après redirection bare→www. Une validation dans le bon parcours `site_page`, avec
l'alias réellement prouvé, est nécessaire avant de présenter ce cas dans le compteur.
L'attribution d'agence erronée ne doit pas être utilisée comme preuve de relation.

### Variantes de suivi déjà couvertes

Dix-huit variantes Coqpit `?gad_campaignid=21173347652` possédaient une URL exacte sans
query déjà reçue HTTP 200. Les pages 21/22 sans query avaient répondu 404 et ne sont
pas présentées comme des sources réutilisables.

Le correctif ajoute une omission **locale à la file de croissance** pour une query
composée exclusivement de paramètres de suivi reconnus, lorsque la même URL exacte
sans query possède une observation directe récente et une extraction réutilisable.
Une tâche `skipped` et une arête conservent URL source, date, empreinte et observation
de couverture. Aucun HTTP 200 n'est inventé pour la variante omise et aucune identité
d'URL n'est normalisée globalement. Les queries fonctionnelles, sources expirées,
échecs et autres hôtes restent distincts.

Les **25 tests de croissance** passent, dont trois nouveaux cas sur l'exclusion des
sources clientes, l'omission de suivi avec preuves et les exclusions de cette règle.

## Diagnostics TLS et échecs robots : ne pas réinterpréter l'historique

La lecture ultérieure des erreurs publiques n'a trouvé aucune erreur TLS spécifique
conservée dans les observations, tâches ou faits navigateur : ni code de vérification,
ni certificat expiré ou nom invalide. Les 67 observations « robots.txt illisible »
comprenaient 65 observations avec tentative GET et deux copies explicites de cache.
Aucune identité cliente de ce groupe ne possédait déjà une preuve WordPress détectée
dans les analyses techniques au moment de la vérification. Ce stock ne fournit donc
aucune anomalie TLS WordPress démontrée.

La cause était une perte d'information : tout échec du GET robots était remplacé
par ce motif générique. Le correctif du collecteur conserve désormais des faits
structurés sur les **nouvelles** exceptions : catégorie réelle, classe d'exception,
URL d'échec et code/message TLS de vérification lorsqu'ils existent réellement.
Le diagnostic robots conserve séparément son URL de politique, l'URL effectivement
en échec après redirection éventuelle, la date du fait et la réutilisation du cache.
Un timeout, un DNS en échec et un refus HTTP ne deviennent pas des erreurs de certificat.

La règle de blocage reste identique : un robots illisible ou refusé ne permet jamais
le GET de la page cliente. La vérification TLS reste activée, aucune relance ou
destination supplémentaire n'est ajoutée, les anciennes observations et le compteur
d'anomalies ne sont pas modifiés. Même un futur échec TLS typé devra être interprété
selon le contexte de vérification du collecteur ; il ne prouve ni une panne serveur
globale ni une compromission.
