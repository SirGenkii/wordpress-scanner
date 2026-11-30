# Déployer WP Public Triage sur un VPS avec Coolify

Le dépôt fournit une image Python et une configuration Coolify. Le choix du VPS,
du domaine et les accès de déploiement restent à renseigner ; ces fichiers ne
signifient pas qu'une instance distante a été publiée.

L'application Web et son worker tournent dans deux processus supervisés du même
conteneur. SQLite, les preuves et la file restent sur `/data`. Un seul exécuteur
obtient le verrou de collecte. Les lectures Web et les exports ne deviennent pas
des autorisations de contact commercial ou de test actif de sécurité.

## Configuration d'exécution

| Variable | Valeur ou rôle |
| --- | --- |
| `WP_DB` | `/data/triage.sqlite3` |
| `WP_HOST` | `0.0.0.0`, à l'intérieur du conteneur |
| `WP_PORT` | `8080`, port interne du service |
| `WP_PUBLIC_ORIGIN` | Origine finale HTTPS, par exemple `https://triage.exemple.fr`, sans chemin |
| `WP_BASIC_AUTH_USERS` | Une ligne `utilisateur:hash-bcrypt` produite par htpasswd ou le script ci-dessous |
| `WP_VAULT_KEY` | Clé maître Fernet persistante de 44 caractères, stockée comme secret d'exécution Coolify |
| `WP_WORKER_ENABLED` | `1` ; `0` permet un démarrage de consultation sans traitement de la file |
| `WP_ADOPT_RESEARCH_KEY` | Pour cette migration seulement : `research:20261126-public-repairs`, si cette clé existe dans la base importée |

Les trois paramètres origine, authentification et clé de coffre sont à fournir
avant l'ouverture distante. Ils appartiennent aux variables **runtime**, jamais
aux arguments de build, au Dockerfile ou au dépôt Git. Le conteneur s'exécute en
UID/GID `10001:10001` ; aucun port hôte `8080` n'est publié par le Compose fourni.

Le coffre chiffré est `/data/private/providers.enc`. La clé maître reste dans
Coolify et dans une sauvegarde opérateur séparée. Elle doit rester identique
entre les redéploiements. Remplacer cette clé sans migrer le coffre rend ses
anciennes valeurs illisibles. Les administrateurs du VPS et de Coolify gardent
les droits d'administration de ces secrets.

## Préparer les identifiants sans les afficher

Les scripts utilisent les dépendances de `requirements-web.txt` dans
l'environnement Python du projet. Créer d'abord un répertoire privé local,
ignoré par Git ; ces fichiers opérateur ne sont pas destinés au volume applicatif :

```bash
install -d -m 700 data/deployment-private
python3 scripts/deployment_secrets.py auth --username operateur --output data/deployment-private/web.htpasswd
python3 scripts/deployment_secrets.py vault --output data/deployment-private/vault.key
```

Le mot de passe Web est demandé deux fois dans le terminal, sans écho ni argument
de commande. Les fichiers sont créés en mode `0600`, sans écrasement ; aucune
valeur n'est imprimée. Renseigner ensuite la ligne htpasswd et la clé dans les
champs secrets de Coolify depuis ces fichiers privés. Pour changer seulement le
mot de passe Web, générer un nouveau fichier htpasswd ; conserver la clé du coffre.

Dans les champs Coolify, garder les `$` du hash bcrypt tels quels. Pour un
fichier `.env` utilisé manuellement avec Compose, une valeur entourée
d'apostrophes reste littérale ; ne pas publier le résultat résolu de `docker
compose config`, qui contient les secrets. [Interpolation Docker](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/).

Les clés DataForSEO se renseignent ensuite dans la rubrique Fournisseurs de
l'application, sous HTTPS et authentification. Elles sont conservées chiffrées
côté serveur et ne sont pas renvoyées par les lectures de configuration.
Les limites applicatives se règlent séparément des limites du compte fournisseur ;
les compteurs, réservations et consommations historiques restent conservés.

## Parcours Coolify conseillé : application Dockerfile

Créer une application depuis le dépôt et choisir le Dockerfile racine. Configurer
le domaine HTTPS, le port interne `8080`, puis un stockage persistant à destination
`/data`. Le stockage doit être accessible en écriture à `10001:10001` ; pour un
volume existant, vérifier son nom et son contenu avant d'en ajuster le propriétaire.
Un volume survit au remplacement du conteneur ; une sauvegarde indépendante reste
nécessaire. [Stockage persistant Coolify](https://coolify.io/docs/core/persistent-storage/storage-mounts/overview).

Dans **General > Security > Authentication**, activer **HTTP Basic Authentication**
avec le même utilisateur et le même mot de passe que l'authentification applicative.
Garder les labels gérés automatiquement par Coolify, puis redéployer. Vérifier dans
une fenêtre privée qu'un accès anonyme est refusé. [Basic Auth Coolify](https://coolify.io/docs/core/networking/proxy/traefik/basic-auth).

L'application vérifie aussi son propre hash bcrypt. Le proxy doit donc transmettre
l'en-tête `Authorization` ; avec Traefik, `removeHeader` reste à `false`.
[Option BasicAuth Traefik](https://doc.traefik.io/traefik/reference/routing-configuration/http/middlewares/basicauth/).

Prévoir un délai d'arrêt de 30 secondes. Le Compose fournit aussi un système de
fichiers racine en lecture seule, un `/tmp` temporaire de 64 Mio, les capacités
Linux supprimées et des journaux tournants. Pour l'application Dockerfile,
reprendre ces options de conteneur dans la configuration avancée lorsque la
version de Coolify utilisée les expose. `/data` doit rester un montage inscriptible.

## Variante : application Docker Compose depuis Git

Utiliser `compose.coolify.yml`, renseigner ses variables requises puis le domaine
du service `wp-triage`, dirigé vers son port interne `8080`. Le fichier ne contient
pas de publication de port hôte. Son volume `wp-triage-data` est la source de
configuration du stockage. [Applications Compose Coolify](https://coolify.io/docs/applications/builds/docker-compose).

L'authentification applicative reste obligatoire. Le Compose ne déclare aucun
middleware Traefik fictif et ne prétend pas activer une protection proxy. Pour
ajouter aussi la Basic Auth au proxy d'une application Compose, suivre la procédure
manuelle Coolify et attacher effectivement le middleware au routeur HTTPS du
service. Conserver ses autres middlewares et transmettre `Authorization`.

## Snapshot SQLite privé et cohérent

Le corpus peut occuper plusieurs gigaoctets. Prévoir la place pour le fichier
actuel, un snapshot complet, les éventuels journaux SQLite et la croissance.
Un simple `cp` d'une base active ou la copie du seul `-wal` ne produit pas la
sauvegarde complète recherchée.

```bash
install -d -m 700 data/migration
python3 scripts/sqlite_snapshot.py --source data/triage.sqlite3 --output data/migration/triage-cutover.sqlite3
```

Le script ouvre la source en lecture seule avec son WAL normal, utilise l'API
SQLite de sauvegarde, vérifie le résultat par `quick_check`, puis produit un
manifeste SHA-256. Le snapshot et son manifeste sont privés (`0600`). Une
destination déjà présente, un lien symbolique, un alias de la source ou un nom
de fichier annexe SQLite est refusé. Attendre la réussite de la commande avant
de transférer le snapshot ; une interruption retire sa destination partielle.
Le script ne charge pas le corpus en mémoire et n'appelle aucun fournisseur.

Cette sauvegarde contient le registre d'exploitation et les corps publics
conservés : elle reste réservée à l'opérateur. Les ZIP destinés aux agents sont
générés séparément depuis l'interface.

## Basculer le corpus existant

1. Préparer l'application et son volume sans lancer la collecte distante.
   `WP_WORKER_ENABLED=0` permet de vérifier l'accès et l'authentification.
2. Arrêter proprement le collecteur local avant le snapshot final. Conserver
   l'état interrompu et les identifiants des enfants, sans réinitialiser les quotas.
3. Créer le snapshot final et vérifier son SHA-256 après transfert. Installer ce
   fichier comme `/data/triage.sqlite3` dans un volume cible vide, application arrêtée.
   Garder les anciennes sauvegardes à l'écart ; ne pas écraser une base active.
4. Transférer aussi `/data/private/providers.enc` si le coffre a déjà été utilisé,
   avec sa clé maître conservée séparément. Sinon, saisir les clés dans la nouvelle
   UI. Aucun fichier `.env` local ou secret opérateur n'est importé dans le volume.
5. Les rapports sauvegardés `exports/repairs/` et `exports/anomalies/` peuvent être
   repris pour la première consultation. Ils gardent leurs dates ; leur absence
   ne signifie pas absence d'incident. Les exports sont régénérables depuis les données.
6. Vérifier le propriétaire `10001:10001`, le fichier de base en `0600` et le
   répertoire du coffre en `0700`. Le volume est inscriptible seulement pour le
   service ; les fichiers privés du déploiement ne sont pas copiés avec les rapports.
7. Activer `WP_WORKER_ENABLED=1` et la clé d'adoption uniquement si elle existe
   dans la base importée. Le worker versionné reprend ce plan ; le script opérationnel
   local ignoré par Git n'est ni copié ni exécuté sur le serveur.
8. Vérifier dans l'interface la progression d'un enfant et la conservation des
   compteurs. Garder le collecteur local arrêté : deux copies du corpus sur deux
   machines ne partagent pas leur verrou et ne doivent pas collecter simultanément.

Pour annuler une bascule après des nouvelles collectes distantes, arrêter le
worker distant et rapatrier un nouveau snapshot de son corpus avant de reprendre
en local. Revenir directement à l'ancien fichier local ferait perdre des constats
et des réservations API qui ont été engagés depuis la copie.

## Sauvegarder et restaurer

Conserver hors du VPS un snapshot SQLite vérifié, le coffre chiffré s'il est utilisé,
les artefacts nécessaires et une sauvegarde séparée de la clé maître. La clé et le
coffre ne doivent pas être mélangés à une archive d'analyse destinée aux agents.

La restauration s'effectue service arrêté, dans un volume vide et avec la même
clé maître. Vérifier le manifeste, remettre les droits du service, puis démarrer
d'abord en consultation. Conserver les états et registres existants avant d'activer
le worker. Un test de restauration doit précéder la suppression de l'ancienne copie.

## Vérifications après déploiement

Les exports structurés conservent les faits de rendu et les empreintes des
captures, sans chemins de la machine. L'option **pages et captures** ajoute les
PNG déjà disponibles, validés par date de conservation, signature, taille et
SHA-256 ; elle ne déclenche aucun rendu ou visite. Les fichiers sont rangés sous
`evidence/browser/` avec leur identifiant d'observation et leur date dans le
manifeste. Une capture absente, expirée, modifiée ou hors du répertoire d'artefacts
est une omission explicite ; le manifeste ne déclare alors pas les preuves
demandées complètes. Les pixels et textes susceptibles de reproduire du source
PHP restent exclus, même avec cette option.

- `/healthz` renvoie uniquement un booléen de santé ; il ne révèle ni base ni secrets.
- Une requête anonyme à `/`, `/api/manage/settings` ou une archive d'export est refusée.
- La connexion authentifiée charge l'UI ; une origine étrangère et un POST sans
  jeton de session restent refusés.
- Un redéploiement conserve les sites, campagnes, observations et compteurs sur `/data`.
- Les exports agents se téléchargent depuis l'UI ; leurs manifestes décrivent la
  portée, les dates et les fichiers, sans coffre, clé maître ou identifiants API.
- Le worker reprend un enfant existant ; les tâches terminées ne sont pas soumises à nouveau.

L'image standard n'installe pas Chromium ni le moteur de rendu optionnel. Les
contrôles HTML, les parcours publics, la collecte et les exports utilisent le socle
Python ; un rendu navigateur indisponible doit rester signalé comme tel.
