---
title: Fichiers, commandes et limites des opérations
sidebarTitle: Fichiers, chemins et limites
description: Utilisez le routage uniforme des chemins, les transferts de texte et de fichiers binaires par flux, les recherches glob et grep et les limites de sortie avec chaque fournisseur d’environnements.
---

Depuis Python, utilisez les opérations d’environnement pour lire et modifier des fichiers, lancer des commandes et observer les processus. Commencez par l’exemple complet de [prise en main](getting-started.md), puis utilisez cette page pour choisir les méthodes et interpréter leurs résultats.

## Familles d’opérations

Ouvrez un connecteur et sélectionnez dans `execution.operations` l’interface adaptée. Chaque interface est facultative. Le descripteur d’exécution énumère les familles prises en charge et les actions précises.

| Famille   | Utilité                                                                   | Points à vérifier avant d’exploiter le résultat                                          |
| --------- | ------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| Fichiers  | Lire, écrire, énumérer, rechercher et déplacer des fichiers               | Règles de chemins et limites d’accès du fournisseur                                      |
| Shell     | Lancer une commande de premier plan à sortie bornée                       | Exécutables autorisés, syntaxe shell et limites prises en charge                         |
| Processus | Démarrer une commande, puis l’observer ou la piloter sur plusieurs appels | Prise en charge de chaque action, dont la découverte et les signaux                      |
| Sorties   | Lire stdout et stderr conservés à partir d’une position                   | Intervalles disponibles et exhaustivité de l’observation                                 |
| Ports     | Observer si une cible prise en charge est à l’écoute                      | Liste d’autorisation des adresses et ports configurée                                    |
| Bureau    | Observer et piloter un bureau activé                                      | Permissions explicites et [prérequis Envd de Computer Use](../a13n-envd/computer-use.md) |

`open()` sur le connecteur renvoie une exécution dont les familles d’opérations annoncées sont prêtes. Appelez `check_ready()` pour effectuer ultérieurement un contrôle en lecture seule. Une panne peut toucher une famille sans rendre les autres indisponibles. Les contrôles de disponibilité ne réparent pas la cible.

Les opérations natives de fichiers et de shell couvrent les fichiers, les commandes, les processus et les sorties. Envd apporte des fonctionnalités supplémentaires, par exemple l’observation de ports. Direct Local propose aussi l’observation de ports sur la boucle locale via `allowed_ports` si vous l’activez. Consultez [Ports et cycle de vie](commands.md#ports-and-lifecycle).

## Adapter les chemins au périmètre appelé

Choisissez le format de chemin correspondant à l’API appelée :

| Fournisseur        | Exemple de chemin                                              | Signification                                  |
| ------------------ | -------------------------------------------------------------- | ---------------------------------------------- |
| Local natif ou E2B | `/hello.txt`                                                   | Chemin sous la racine configurée               |
| Docker natif       | `/workspace/hello.txt`                                         | Chemin dans le conteneur                       |
| Envd               | `/home/user/hello.txt`                                         | Chemin POSIX absolu sur l’appareil             |
| Envd sous Windows  | `/C:/Users/example/hello.txt` ou `/UNC/server/share/hello.txt` | Chemin absolu de lecteur ou UNC sur l’appareil |

Harness ajoute la sélection des montages et la résolution des chemins relatifs par-dessus les API des fournisseurs. Passez des chemins propres au fournisseur à un opérateur de fichiers bas niveau. Un chemin dans la vue agrégée de Harness n’y est utilisable que s’il respecte aussi les règles de ce fournisseur.

Monter une racine détermine les chemins de fichiers sans isoler les commandes autorisées au niveau du système d’exploitation. De même, le répertoire de travail fixe d’Envd laisse les accès régis par le sandbox de lancement de l’appareil et son mode réseau, dans les limites des droits accordés par l’hôte externe.

## Opérations d’environnement et outils

Utilisez les interfaces typées du fournisseur si l’application effectue elle-même les opérations. Pour les confier à un agent, configurez les entrées de l’exécution Harness et `DynamicEnvironmentCapability` comme dans [Utiliser les environnements depuis Harness](../a13n-harness/environments.md).

Harness fournit les noms de montages, le routage, les plafonds d’accès, les délais d’opération et l’agrégation de l’état. Pour exposer les outils de fichiers et de shell au modèle, associez l’environnement monté à `DynamicEnvironmentCapability`. Le fournisseur reste responsable de l’application des opérations qu’il annonce.

## Référence des opérations de fichiers

Après l’ouverture d’une exécution, récupérez `execution.operations.files` et vérifiez sa disponibilité. Choisissez une méthode adaptée à l’opération :

| Méthode                                                                | Entrées et résultat                                                                                    |
| ---------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| `read_text(path, line_offset=0, line_limit=200, max_line_length=2000)` | Texte, `lines_read`, `has_more` et signalement des lignes tronquées                                    |
| `read_bytes(path, offset=0, length=None)`                              | Octets dans la limite de taille d’une valeur du fournisseur                                            |
| `read_bytes_stream(path, chunk_size=65536)`                            | Itérateur asynchrone de transfert binaire ; parcourez-le sans attendre l’itérateur lui-même avec await |
| `write_bytes_stream(path, stream, mode=...)`                           | Itérable asynchrone d’octets, mode d’écriture explicite et `FileWriteResult`                           |
| `write_text(path, text, mode=...)`                                     | Mode d’écriture explicite, nombre d’octets écrits et accusé de modification                            |
| `write_archive(path, FileArchive(...))`                                | Extrait une archive selon son manifeste ZIP dans un répertoire inexistant                              |
| `batch(operations)`                                                    | Opérations de fichiers ordonnées, résultats dans le même ordre                                         |
| `patch_text(path, patch)`                                              | Correctif de texte et accusé des blocs appliqués                                                       |
| `stat(path)`                                                           | Type, taille éventuelle et droit d’écriture                                                            |
| `list(path, max_results=..., offset=0, include_hidden=False)`          | Entrées du niveau courant et `has_more`                                                                |
| `query(FileQueryRequest(...))`                                         | Métadonnées sélectionnées par motif                                                                    |
| `search_text(FileTextSearchRequest(...))`                              | Correspondances de texte avec positions de ligne et de contexte à partir de 1                          |
| `mkdir(path, parents=False, exist_ok=False)`                           | Comportement explicite pour les parents et le répertoire existant                                      |
| `move(source, destination, replace=False)`                             | Déplacement dans le même environnement                                                                 |
| `copy(source, destination, replace=False)`                             | Copie dans le même environnement avec nombre d’octets copiés                                           |
| `remove(path, recursive=False)`                                        | Règle explicite de suppression récursive                                                               |

Choisissez un mode d’écriture : `create` pour un fichier nouveau, `replace` pour un fichier existant, `upsert` pour les deux cas ou `append`. Le mode est obligatoire. `copy` et `move` opèrent dans un même environnement. Les copies entre montages relèvent de l’hôte ou de la couche d’agrégation.

Pour une petite série de changements, passez `FileStatOperation`, `FileMkdirOperation`, `FileWriteTextOperation` ou `FileRemoveOperation` à `batch`. Un lot accepte jusqu’à 128 opérations et 64 Kio de JSON dans un même périmètre de fichiers. Les écritures par lot prennent en charge `create`, `replace` et `upsert`. Pour ajouter du contenu à la fin d’un fichier, utilisez un appel individuel. La consultation de statut et la suppression acceptent `missing_ok=True`. Le lot s’arrête à la première erreur et conserve les opérations déjà terminées. Inspectez leurs effets avant de poursuivre : un échec ou une annulation ne déclenche ni retour arrière ni relecture.

Pour un répertoire de fichiers, construisez `FileArchive(content=zip_bytes, entries=(("SKILL.md", size),), root="")` avec des chemins relatifs et les tailles décompressées. Le champ facultatif `root` sélectionne un préfixe dans le ZIP. Extrayez dans un nouveau répertoire de préparation avec `write_archive`, puis publiez ce répertoire complet avec un `move` distinct. L’extraction écrit uniquement le contenu des fichiers ordinaires : elle omet les liens et permissions de l’archive. Les implémentations personnalisées de `FileOperator` doivent fournir à la fois `batch` et `write_archive`.

Pour des lectures et recherches bornées :

1. Définissez la limite de résultats obligatoire : `max_results` pour `FileQueryRequest`, ou `max_matches` pour `FileTextSearchRequest`. Les deux requêtes exigent aussi `root` et `pattern`.
2. Choisissez les filtres de découverte. Les requêtes de fichiers sont récursives par défaut. Les deux types de requêtes excluent les entrées cachées et utilisent `ignore_mode="none"` ; sélectionnez `"git"` pour appliquer les exclusions du dépôt. La recherche textuelle utilise `include="**/*"` par défaut.
3. Consultez `has_more`. Avancez la position de requête du nombre d’entrées ou de résultats renvoyés, ou de `lines_read` pour le texte. Gardez des filtres et un système de fichiers stables entre les pages.
4. Consultez les indices de troncature avant de considérer le texte comme complet. La recherche textuelle limite par défaut les fichiers à 64 Mio et les lignes à 2 000 caractères. Le contexte peut comprendre jusqu’à 20 lignes. Les champs facultatifs `max_matches_per_file` et `max_files` doivent être positifs.

Pour les commandes, consultez [Exécuter des commandes et observer les processus](commands.md).

## Motifs de recherche de fichiers

Utilisez la même syntaxe de chemins pour les requêtes de fichiers et pour les filtres `include` de la recherche textuelle sous Local natif, Docker, E2B et Envd :

| Motif                      | Sélection                                                        |
| -------------------------- | ---------------------------------------------------------------- |
| `*.py`                     | Noms de fichiers Python à toutes les profondeurs parcourues      |
| `/*.py`                    | Noms des fichiers Python directement sous la racine sélectionnée |
| `src/*.py`                 | Noms des fichiers Python directement dans `src`                  |
| `{src,tests}/**/*.{py,rs}` | Fichiers Python ou Rust sous l’un ou l’autre répertoire          |

Utilisez un segment de chemin entier `**` pour la récursion. Les groupes entre accolades acceptent au moins deux alternatives non vides, sans imbrication, et se développent en 256 motifs au maximum. Un motif peut faire jusqu’à 16 Kio. Les échappements par barre oblique inverse et les plages numériques ne sont pas développés comme par un shell.

La recherche textuelle de l’API Environment utilise par défaut une correspondance littérale sensible à la casse. L’outil `grep` de Harness exposé au modèle utilise par défaut `regex=true`. Choisissez `regex=false` pour des extraits littéraux et, au besoin, `case_sensitive=false`. Les expressions régulières portables utilisent des littéraux, des classes, des groupes, des alternatives, des ancres et des quantificateurs. Local natif, Docker et E2B utilisent `re` de Python. Envd utilise `regex` de Rust, qui refuse les assertions avant ou arrière et les références arrière. Les extensions propres au moteur et certains cas limites Unicode peuvent différer.

Un résultat vide est valide. Un motif invalide renvoie `environment_request_invalid` avec un champ, un motif d’erreur et une indication pour le corriger. Réduisez la racine et le filtre d’inclusion avant de relever les limites. Le plafond par fichier limite ses correspondances. Dépasser le plafond de fichiers admissibles à parcourir déclenche une erreur explicite au lieu de tronquer silencieusement la recherche.

## Délais d’attente et limites des commandes

Choisissez un délai d’attente pour borner la durée d’attente d’une observation côté application. Sélectionnez une limite de commande prise en charge pour arrêter l’exécution à échéance. E2B impose par exemple une durée de vie au sandbox et des délais aux requêtes SDK, mais refuse `limits.wall_time_seconds` pour chaque commande avant le lancement.

Poursuivez la lecture aux positions renvoyées et vérifiez les intervalles disponibles ainsi que les indices d’exhaustivité. Des attentes répétées conservent le budget d’observation en cours. Écrivez dans un journal applicatif avec une rétention explicite si vous avez besoin de la sortie complète au-delà de ce budget.

## Reprise et portabilité

Conservez les références de processus avec l’exécution qui les possède. Rouvrir la même cible crée un périmètre d’observation différent ; les anciennes références restent invalides. Un nouvel adaptateur peut uniquement découvrir ce que le fournisseur a conservé et permet de retrouver. Vérifiez l’issue d’une commande interrompue avant de décider de la relancer.

Consultez [Limites propres aux fournisseurs](cloud-providers.md#cloud-providers) pour comparer les backends et [Outils d’environnement Harness](../a13n-harness/environments.md) pour les signatures et règles exposées au modèle.
