# Audit vérifié du dépôt — 20 novembre 2026

## Périmètre et lectures effectives

**Constat vérifié.** Arbre Git propre au départ ; un script produit de 496 lignes et
un fichier de tests de 189 lignes. Aucun autre code produit, dépendance externe,
connecteur, schéma de base ou skill de dépôt trouvé dans l'arbre inspecté.

Les consignes `AGENTS.md` ont été fournies dans la conversation **et relues sur disque**.
Aucun `AGENTS.md` trouvé dans les répertoires parents inspectés jusqu'à `/`, ni dans
les sous-dossiers du dépôt. Lus intégralement : `PROJECT.md` initial à la racine,
`ROADMAP.md`, `PREMIER_PROMPT.md`, `wp_public_triage/README.md`, sa roadmap,
`wp_triage.py`, `tests/test_triage.py` et les deux exemples d'entrée.
`docs/PROJECT.md` n'existait pas : le cadrage y a été déplacé, avec un renvoi à l'ancien emplacement.
La roadmap v0 est maintenant explicitement historique ; seule la roadmap racine pilote le travail.

Je ne peux pas certifier un chargement automatique invisible par l'intégration ; ces
lectures explicites établissent les instructions effectivement prises en compte.

## Ce qui fonctionne, ce qui manque, ce qu'il faut extraire

| État | Code observé | Portée réelle |
| --- | --- | --- |
| Réutilisable | `normalize_url`, `public_endpoint`, `PinnedHTTP(S)`, `Fetcher` | HTTP(S), ports standards, contrôle des IP DNS et connexion épinglée, SNI/TLS, refus des destinations non publiques, budget de requêtes, taille bornée, redirections externes consignées sans visite. |
| Réutilisable avec réserves | `robots_allowed`, cache en mémoire et délai par hôte | Disallow, indisponibilité, HTML/challenge, compression et troncature sont bloqués. Validation syntaxique insuffisante pour d'autres réponses incompréhensibles ; voir ci-dessous. |
| Réutilisable | `PageParser`, `analyze_page`, `classify`, `scan_site` | Liens HTML, marqueurs WordPress locaux, observations datées, distinction panne/indice/inconclusif ; pas de validation terrain des règles. |
| Réutilisable | `write_scan`, `safe_cell`, CLI | Exports JSON/CSV, neutralisation des formules CSV ; scan écrit après chaque cible, sans journal de reprise. |
| Partiel | `discover` | Liens externes directs d'URL importées, exclusion de certains hôtes sociaux, plusieurs pages sources par clé d'hôte, relation explicitement non vérifiée. |
| Absent | Recherche et extraction métier | Ni requête zone/prestation, ni vérification d'implantation ou d'offre WordPress, ni parcours de fiches, ni contexte de prestation. |
| Absent | Persistance et gestion | Ni SQLite, ni identités/relations/provenances structurées, ni tâches persistantes, reprise, décisions humaines, listes partagées ou historique. |
| À extraire progressivement | Transport, extraction et orchestration mêlés dans un script | Séparer d'abord collecte et stockage nécessaires au premier parcours ; conserver CLI, analyseurs et tests. Éviter une réécriture de tous les détecteurs. |

**Vérification WordPress :** `discover` n'appelle aucun filtre sur les marqueurs WordPress
de l'agence. Il appelle `analyze_page`, qui les expose, puis utilise seulement le parseur et
les conditions de réponse pour extraire. C'est conforme à l'absence de filtre CMS,
mais **aucune qualification de l'offre WordPress n'est encore implémentée**.

## Défauts et risques prioritaires

| Priorité | Preuve dans le code / sonde locale | Conséquence et correction recommandée |
| --- | --- | --- |
| Avant collecte réelle | `discover` réduit `link["url"]` à `origin(...) + "/"` ; `host_key` retire `www.`. | Chemin, paramètres, ancre, URL d'alias et contexte perdus. Conserver le href brut, l'URL résolue exacte et une identité distincte ; ne fusionner les alias que sur preuve. |
| Avant collecte réelle | Un lien « Notre hébergeur » produit aussi un candidat. `SOCIAL` exclut tout `wordpress.com`. | Fournisseurs pris pour prospects ; vrais clients hébergés sur une plateforme écartés. Conserver tous les liens utiles avec rôle/ambiguïté, sans relation client automatique ni exclusion globale d'une plateforme. |
| Avant collecte réelle | `candidates.txt` ne contient que des racines ; `scan` n'importe pas `sources.json`. | Rupture de provenance entre découverte et analyse. Les analyses doivent référencer les mêmes identités et preuves persistantes. |
| Avant collecte réelle | `discover` écrit seulement après toute la boucle ; arrêt simulé avant la deuxième source : dossier vide. | Tout le progrès du lot peut être perdu. Transactions après observation et tâches persistantes ; reprise distincte d'une actualisation. |
| Avant collecte réelle | Robots HTTP 200 `text/plain: ACCESS DENIED` ou `application/json: {"error":"blocked"}` : `robots_allowed` renvoie `True`. | La protection annoncée n'est pas complète. Un refus ou une réponse non interprétable doit rester bloqué/inconnu. Le motif renvoyé est même « interdit » avec booléen `True`. |
| Avant collecte réelle | `analyze_page` retourne encore un parseur si `truncated=True` ; `discover` émet un candidat depuis ce fragment. | Les preuves peuvent être partielles. Conserver les fragments avec couverture explicite, sans conclure à un parcours complet. |
| Avant collecte réelle | Timeout socket 10 s, mais `getaddrinfo`, pauses et lecture lente sans échéance globale. | Durée de lot non bornée réellement. Échéance couvrant DNS et lecture ; arrêt avec état reprenable. Compter aussi refus, redirections, robots et retries. |
| Avant collecte réelle | Aucune `.gitignore` racine ; les tests créent des `__pycache__` non suivis. | Prévoir l'exclusion des bases, sorties, caches et secrets au premier incrément. Aucun de ces résultats ne doit être commité par défaut. |
| Couverture à mesurer | Maximum de 500 ancres, pas de contexte de carte, `alt` des logos ni JS ; `scan_site` choisit deux liens génériques. | On ne peut pas réutiliser ce parcours comme explorateur de portfolios. Signaler plafonds, fiche sans lien, JS suspecté ou cause indéterminée ; ne pas inventer un domaine. |
| Historique / qualité | `write_scan` réécrit les rapports en place ; `read_targets` ne déduplique que des lignes identiques. | Export non atomique, alias et reprises non traités. Exports dérivés de la base, remplacement atomique ; pas de fusion par simple domaine enregistré. |

Les clés d'hôte conservent plusieurs pages sources **dans une seule exécution** ; il serait
inexact de dire que toute provenance est déjà perdue. En revanche, plusieurs liens vers
un même hôte depuis une même page ne gardent pas leurs preuves distinctes. La date et
l'empreinte existent au niveau des observations sources, sans ancrage précis sur le lien.

## Vérifications exécutées

Commande depuis `wp_public_triage/` :

```bash
python3 -m unittest discover -s tests -v
```

**24 tests réussis sous Python 3.12.3**, exécutés pendant l'audit, puis commande racine
vérifiée à la livraison. Ils couvrent classification prudente, challenges, marqueurs,
DNS privé/mixte, IP épinglée et SNI, robots, redirections, CSV et découverte simple.

Sondes additionnelles **sans réseau**, via `unittest.mock.patch` et répertoires temporaires :

- Deux pages d'agences pointant `/shop?lang=fr` et `www.../new` : une racine client,
  deux sources conservées, chemins/ancres/alias perdus ; l'hébergeur reste candidat.
- Robots en erreur texte/JSON HTTP 200 : autorisation indue confirmée.
- Page tronquée avec un lien : un candidat émis, observation source marquée tronquée.
- `KeyboardInterrupt` sur la deuxième source : aucune sortie sauvegardée par `discover`.

Ces sondes ne sont pas des nouveaux tests versionnés et ne prétendent pas démontrer
la fréquence des défauts sur le Web. Aucun GET de campagne, scan de site ou test actif
de sécurité n'a été lancé. Seules les documentations publiques nécessaires ont été consultées.

## Skills de projet et limites de vérification

Skill existant lu et utilisé pour ce contrôle :
[`openai-docs`](/home/ju/.codex/skills/.system/openai-docs/SKILL.md).
Le CLI local répond `codex-cli 0.170.0` (distribution utilisée par codex-acp 2.8.0).
L'appel local `app-server` → `initialize` → `skills/list`, avec le CWD du dépôt et
`forceReload: true`, réussit : 13 skills listés, aucun de dépôt, aucune erreur.
Aucun tour de modèle n'a été lancé par cette vérification.

La [documentation officielle des skills](https://learn.chatgpt.com/docs/build-skills)
confirme `.agents/skills/<nom>/SKILL.md` et la recherche jusqu'à la racine Git.
Le répertoire n'existe pas ici. Aucun nouveau skill n'est nécessaire à cet audit ponctuel :
aucun n'a été créé, installé globalement ou annoncé chargé. La découverte d'un **nouveau**
skill propre au dépôt reste à vérifier par son chemin dans `skills/list` lors du premier
besoin récurrent ; un fichier lisible seul ne suffira pas comme preuve de chargement.

Restent non validés : authentification et droits du compte d'un fournisseur, couverture
géographique réelle, rendement des portfolios, attribution terrain, performances de reprise
future, précision des alertes et valeur commerciale. Voir [sources](DISCOVERY_SOURCES.md)
et [critères de recette](../ROADMAP.md).
