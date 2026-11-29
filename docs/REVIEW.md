# Revue locale et actualisation — 22 novembre 2026

**Demande utilisateur confirmée :** poursuivre avec un tableau local, des listes et
notes de revue, puis une actualisation explicite des sites sélectionnés.
**Choix locaux réversibles :** interface HTML/CSS/JavaScript servie par Python sur
`127.0.0.1`, base SQLite commune, aucune dépendance supplémentaire, aucun hébergement.
Le skill Sites a été lu et appliqué dans son mode local au checkout existant.

## Utilisation

Depuis la racine :

```bash
python3 -m wp_public_triage serve
```

Ouvrir `http://127.0.0.1:8765`. `--port 8766` change le port ; l'option globale
`--db PATH` précède la commande pour travailler sur une autre base. Le registre
financier reste celui de cette base, sans réinitialisation d'autorisation.
Le serveur écoute uniquement l'interface locale ; `Ctrl+C` l'arrête. Une collecte en
cours peut demander jusqu'à la fin de sa tâche bornée avant de laisser un lot reprenable.

Le tableau permet de choisir un lot, filtrer par site/source/CMS/revue/liste, ouvrir
une fiche, lire les preuves et leurs dates, ajouter des notes et gérer plusieurs listes.
Les décisions `retenue`, `écartée` ou `ambiguë` portent sur chaque relation agence–site,
avec un motif obligatoire et un historique. Une appartenance à une liste ou un CMS
détecté ne crée jamais cette décision. Aucune liste métier n'est remplie automatiquement.

Une liste référence l'identité existante du site ; le retrait d'une liste ne supprime
ni fiche, ni preuve, ni note. Les notes sont ajoutées et datées ; elles ne remplacent
pas les observations automatiques. Les données sont partagées entre les lots de la base.

## Actualiser une sélection

Cocher de un à dix sites puis cliquer **Actualiser N sites**. Seul ce clic déclenche
la collecte. Les lectures, filtres, exports et ouvertures de fiches restent locaux.

Le parcours existe aussi en CLI :

```bash
python3 -m wp_public_triage refresh IDENTIFIANT_LOT_PARENT --sites ID_SITE_1 ID_SITE_2
python3 -m wp_public_triage resume IDENTIFIANT_LOT_ACTUALISATION
```

Chaque actualisation crée un lot `refresh` avec une URL cliente déjà observée par site,
une arête vers sa tâche d'origine et les identifiants des revendications sources.
Elle ne trouve pas de nouvelles agences et ne crée pas de relation commerciale.
Les sites dépourvus d'URL cliente déjà observée restent à résoudre séparément.

| Borne | Politique implémentée |
| --- | --- |
| Sélection | 1 à 10 identités déjà présentes dans le corpus du parent. Aucune URL arbitraire reçue du navigateur. |
| Réseau | 60 tentatives GET, robots/redirections compris ; 180 secondes cumulées par lot, 30 secondes maximum par tâche. |
| Accès refusé | Refus/challenge/robots non interprétables de moins de 48 heures réutilisés avec leur date d'origine ; une erreur de transport plus récente n'annule pas ce refus. |
| Reprise | Tâches terminées conservées, compteurs persistants. Une limite atteinte n'est pas relevée par `resume`. |
| Transport | Collecteur commun avec protections IP/DNS/TLS, redirections, taille et robots. Aucune API de découverte ni aucun identifiant fournisseur. |
| Qualification | Recalcul passif sur les nouvelles observations ; anciennes analyses et décisions conservées. |

Le tableau superpose les actualisations explicites au lot de découverte, en gardant
chaque date, identifiant et état. Le bilan historique du lot de découverte n'est pas
réécrit. Le CSV téléchargé depuis le tableau représente cette vue de revue et contient
lot de référence, lot d'observation, identifiant d'observation, URL, date et sources.
Les exports CLI historiques restent datés du lot sélectionné. Leur JSON conserve aussi
les listes et notes, et le graphe garde les nouvelles observations et arêtes.

## Garde-fous de l'interface

Les pages collectées ne sont jamais affichées comme HTML actif. Preuves, noms et notes
sont rendus comme texte ; aucun script tiers, image distante ou police distante ne se
charge au simple affichage. Les liens vers les sources s'ouvrent à la demande, avec un
protocole HTTP(S) valide. L'interface locale vérifie hôte, origine et jeton de session
pour les écritures ; les corps et textes sont bornés. Les requêtes HTTP ne donnent pas
accès aux fichiers du dépôt ou à `.env.local`.

Les tâches d'actualisation sont séparées des requêtes de revue. Un seul worker de
collecte est actif dans le tableau ; le verrou du registre empêche une collecte CLI
concurrente. Les décisions et notes restent dans des transactions SQLite indépendantes.

## Validation de livraison

- Tests synthétiques : plusieurs listes pour une identité, idempotence, notes et revues
  conservées, refus récents, interruption/reprise, budgets persistants, provenance,
  séparation de la vue actualisée et du bilan historique, API locale et protection des écritures.
  **226 tests passent** dans les deux chemins définis par `AGENTS.md`.
- Vérification navigateur sur une copie isolée du corpus : recherche, fiche et sources,
  création de liste, appartenance, note contenant du HTML inerte, revue et actualisation
  d'un refus récent. Aucune de ces décisions de test ne touche la base principale.
  Rendu vérifié sur ordinateur et mobile 390 px ; le tableau défile dans son propre
  conteneur, sans débordement global. Aucune erreur de console après correction de la favicon.
- Vérification réelle bornée : lot `5c1abdf63df2`, deux sites sélectionnés. Une page
  accessible recollectée en HTTP 200, un refus récent réutilisé, deux analyses ajoutées,
  **2 tentatives GET** et **aucun nouvel appel API**. Les revendications et décisions
  initiales subsistent ; le budget API reste 0,0026 USD confirmé + 0,004 USD réservé.
  La reprise de ce lot terminé n'a ajouté ni requête ni analyse.

La validation humaine des relations reste ouverte. Le tableau facilite cette revue ;
les essais de développement ne valent pas une acceptation commerciale. Les autres
canaux de découverte, le rendu JavaScript des sites cibles, la fusion manuelle d'alias
et les analyses de sécurité restent des incréments distincts.
