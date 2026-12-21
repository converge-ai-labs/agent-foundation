---
title: Environnements
description: Provisionnez des sandboxes Docker, Kubernetes, E2B, Daytona, Modal, Vercel et Sprites dans Service. Créez des instances directement ou à partir de modèles, gérez les politiques d’inactivité et montez des espaces de travail persistants sur vos fils.
---

Fournissez un environnement à un agent quand il a besoin de manipuler des fichiers, d’exécuter des commandes shell ou d’utiliser un bureau graphique.

Le workflow repose sur quatre notions :

| Notion         | Ce que vous configurez                                                                                                   | Résultat                                                                  |
| -------------- | ------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------- |
| Fournisseur    | Un moteur Docker, un cluster Kubernetes ou un compte cloud                                                               | Service peut y créer des instances                                        |
| Modèle         | L’image, le CPU et la mémoire, les variables d’environnement et les règles d’arrêt et de suppression en cas d’inactivité | Une recette réutilisable et facultative pour allouer des instances        |
| Instance       | Un sandbox actif, arrêté ou réservé                                                                                      | Contient les fichiers de travail, les processus et la politique effective |
| Montage de fil | Une instance, un nom de montage, un répertoire et des autorisations                                                      | Rend l’instance accessible aux exécutions                                 |

Créez des instances gérées directement chez un fournisseur ou allouez-les à partir d’un modèle enregistré. Vous pouvez aussi connecter une machine que vous exploitez déjà via une [connexion Envd sortante](#connect-a-client-computer) ou en [HTTP direct](#register-an-external-target).

## Provisionnement de l’espace de travail

Avant toute création manuelle, consultez **Environnements → Modèles**.

- **Démarrage rapide Docker Compose (avec le socket Docker) :** crée automatiquement un fournisseur **Docker** et un modèle **Sandbox Linux** avec Python, Node.js, Git et un répertoire `/workspace` accessible en écriture.
- **Développement depuis les sources (`make dev`) :** crée un fournisseur **Local** et un modèle **Espace de travail local** sous `var/dev/environments`. L’exécution passe directement par le compte système de Service, sans isolation.

Pour personnaliser les valeurs par défaut ou utiliser des images construites localement, consultez la [configuration du provisionnement de l’espace de travail](workspace-provisioning.md#workspace-provisioning).

## Fournisseurs

Ajoutez un fournisseur d’environnement dans **Paramètres de l’espace de travail → Fournisseurs → Environnement**. Vous devez disposer du droit `write` dans l’espace de travail :

1. Choisissez un moteur d’exécution (Docker, E2B, Daytona, Modal, Vercel, Sprites, boxd, kosa8 ou Local) et renseignez ses identifiants d’accès.
2. Enregistrez le fournisseur et laissez-le activé.
3. Pour Docker, cliquez sur **Tester la connexion** pour vérifier l’accès au moteur.

![Catalogue des fournisseurs de sandboxes et d’environnements dans Console](../../.github/assets/console-sandbox-providers.webp)

Pour Cloudflare Containers, sélectionnez **Cloudflare Containers**, saisissez votre identifiant de compte et votre jeton API, puis cliquez sur **Déployer le fournisseur**.

- Consultez le [guide des fournisseurs](../environments/providers.md) pour les réglages propres à chaque fournisseur et la [référence de configuration](../environments/configuration-reference.md) pour les champs de recette.
- Les clients API gèrent les fournisseurs via `/api/v1/environment-providers` et consultent les schémas via `GET /api/v1/provider-types/environment`.
- La [politique de trafic sortant](configuration.md#outbound-requests) du déploiement doit autoriser l’accès aux moteurs Docker distants. Seuls les chemins répertoriés dans `environments.docker_mount_roots` sont autorisés pour les montages de répertoires de l’hôte.

## Modèles

Créez un modèle et rattachez-le à un agent :

1. Ouvrez **Environnements → Modèles → Créer un modèle** et donnez-lui un nom, par exemple **Sandbox Python**.
2. Sélectionnez un fournisseur, définissez les limites de CPU et de mémoire ainsi que les règles d’inactivité, puis enregistrez.
3. Ouvrez votre agent, activez **Fichiers** et **Shell**, sélectionnez le modèle dans **Modèle d’environnement par défaut**, puis enregistrez.
4. Démarrez une conversation et demandez à l’agent d’écrire `hello.txt`, puis de le relire dans un message de suivi pour vérifier la persistance.

Si le fil n’a pas de montage `workspace`, Service réserve une instance à partir du `default_environment_template_id` de l’agent (ou réutilise `default_environment_id`) et la prépare à sa première utilisation.

Créez un modèle via l’API :

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environment-templates" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"Python sandbox","provider_id":"eprov_...",
       "config":{"recipe":{"cpus":2,"memory_gb":4},
                 "stop_after_seconds":1800,"delete_after_seconds":604800}}'
```

Cette configuration arrête les instances après 30 minutes d’inactivité et les supprime après 7 jours. Pour désactiver l’un des délais, définissez-le sur `null`. Une modification de la politique d’inactivité du modèle s’applique aux instances qui en héritent. Celles qui redéfinissent explicitement `idle_policy` conservent leurs propres délais. Seules les nouvelles instances adoptent les modifications de la recette du modèle.

### Variables d’environnement par défaut

Dans les **Variables d’environnement** du modèle (`config.recipe.environment`), ajoutez les valeurs non secrètes que les commandes utiliseront par défaut :

```json
{"environment":{"APP_MODE":"agent","TOOL_ENDPOINT":"https://tools.example.com"}}
```

Les commandes héritent de ces valeurs, que vous pouvez redéfinir pour une exécution via la [politique d’exécution](execution-options.md#execution-policy). Stockez les secrets dans les [identifiants de trafic sortant](#https-credentials-in-commands) ; les variables du modèle contiennent des réglages d’exécution lisibles.

### Versions des images Docker

Si vous omettez `recipe.image`, Service utilise la version validée de son image `ghcr.io/converge-ai-labs/a13n-sandbox` :

| Version de Service                                                    | Tag par défaut |
| --------------------------------------------------------------------- | -------------- |
| Stable ou RC                                                          | `1.0.0`        |
| Depuis les sources (`0.0.0`, y compris avec suffixe local) ou `.devN` | `dev`          |

Pour épingler une autre image, indiquez son tag ou son empreinte. Contrôlez le téléchargement avec `pull_policy` (`if_missing` ou `never`). Les instances existantes conservent l’image résolue jusqu’à leur recréation.

## Instances

Consultez les instances sous **Environnements → Instances** ou via `GET /api/v1/environments`.

| État                   | Signification                                                                                           |
| ---------------------- | ------------------------------------------------------------------------------------------------------- |
| `reserved`             | Allouée à un fil ; démarre à la première utilisation                                                    |
| `creating`, `starting` | En cours de provisionnement ou de reprise                                                               |
| `ready`                | Disponible pour les exécutions                                                                          |
| `stopping`, `stopped`  | Arrêt en cours ou terminé, fichiers conservés ; reprend à la prochaine exécution ou au démarrage manuel |
| `deleting`, `deleted`  | Retirée du service ; sélectionnez une autre instance                                                    |

Si un fournisseur signale `environment_lost` sur un montage `workspace` géré, l’exécution suivante crée automatiquement une instance de remplacement à partir du même modèle ou de la recette validée. Si votre application a besoin du disque d’origine, définissez `"auto_recreate_lost_environment": false` sur la session.

### Réserver un environnement géré

Créez une instance à l’avance pour l’inspecter ou la partager entre plusieurs fils. Vous pouvez partir d’un modèle enregistré ou configurer l’instance directement auprès d’un fournisseur.

#### Créer directement sans modèle

Dans Console, ouvrez **Environnements → Instances → Créer un environnement → Configurer directement**. Choisissez un moteur d’exécution et un compte fournisseur, définissez les ressources et la politique d’inactivité, puis cliquez sur **Créer un environnement**. Activez **Enregistrer comme modèle** pour réutiliser la même configuration.

Via l’API (droit `write` sur le fournisseur requis) :

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"Shared workbench","provider_id":"eprov_...",
       "recipe":{"cpus":2,"memory_gb":4},
       "idle_policy":{"stop_after_seconds":1800,"delete_after_seconds":null}}'
```

Les instances configurées directement ont leur propre politique de cycle de vie. Si vous omettez à la fois `idle_policy` et `reclamation`, les instances Kubernetes adoptent les paramètres `reclamation` par défaut et celles des autres fournisseurs utilisent `{"stop_after_seconds": 1800, "delete_after_seconds": null}`.

#### Créer à partir d’un modèle

Créez une instance à partir d’un modèle enregistré (droit `run` sur le fournisseur requis). Omettez `idle_policy` pour que les délais du modèle s’appliquent et restent synchronisés, ou renseignez `idle_policy` pour définir les délais de cette instance :

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"template_id":"envtpl_...","name":"Shared data",
       "idle_policy":{"stop_after_seconds":3600,"delete_after_seconds":null}}'
```

Pour un modèle E2B, sélectionnez des volumes existants dans **Créer un environnement** ou ajoutez `"recipe_overrides":{"volume_mounts":{"/data":"project-123"}}` à la requête. Chaque clé est un chemin absolu dans le sandbox. Omettez ce réglage pour hériter des montages du modèle, ou transmettez un objet vide pour les retirer. Les instances de remplacement automatiques conservent votre sélection. Pour retrouver les fichiers après la suppression d’une instance, montez le même volume sur une nouvelle instance. L’option Volumes doit être activée sur le compte E2B.

Pour un modèle Daytona, sélectionnez un volume existant dans **Créer un environnement** ou ajoutez le fragment suivant à la requête de création. Indiquez l’identifiant d’un volume Daytona prêt à l’emploi et un chemin absolu dans le sandbox. Le paramètre facultatif `subpath` permet de monter un seul dossier du volume. Omettez `volumes` pour hériter des montages du modèle, ou transmettez `[]` pour les retirer. Les instances de remplacement conservent la sélection de l’instance d’origine. Après la suppression du sandbox, remontez le même volume et le même sous-chemin sur une nouvelle instance pour retrouver les fichiers.

```json
{
  "recipe_overrides": {
    "volumes": [
      {
        "volume_id": "<daytona-volume-id>",
        "mount_path": "/data",
        "subpath": "projects/a"
      }
    ]
  }
}
```

Pour un modèle Modal, sélectionnez par nom les volumes existants dans **Créer un environnement** ou envoyez le fragment de remplacement suivant. Le fournisseur résout les noms dans l’environnement Modal configuré. `mount_path` désigne le répertoire dans le sandbox. Utilisez `sub_path` pour monter un répertoire du volume et `read_only: true` pour un accès en lecture seule. Omettez `volumes` pour hériter des montages du modèle ou transmettez `[]` pour les retirer. La reprise et le remplacement automatique réutilisent la sélection de l’instance. Après suppression, montez à nouveau le même volume et le même sous-répertoire pour lire les fichiers enregistrés.

```json
{
  "recipe_overrides": {
    "volumes": [
      { "volume_name": "project-files", "mount_path": "/data", "sub_path": "/projects/a" }
    ]
  }
}
```

Pour un modèle boxd, sélectionnez un disque existant par son identifiant dans **Créer un environnement** ou transmettez le fragment de remplacement ci-dessous. Utilisez un disque disponible au rattachement dans la région du fournisseur. Chaque disque ne peut être rattaché qu’à une seule machine à la fois et reste rattaché à l’arrêt de la machine. Après suppression, montez le même disque sur une nouvelle instance pour lire ses fichiers. Omettez `volumes` pour hériter des montages du modèle ou transmettez `[]` pour les retirer. Les modèles avec `from_snapshot` ne permettent pas de rattacher des disques à la création.

```json
{
  "recipe_overrides": {
    "volumes": [
      {
        "disk_id": "<boxd-disk-id>",
        "mount_path": "/home/boxd/data",
        "read_only": false
      }
    ]
  }
}
```

### Démarrer, arrêter, mettre à jour et supprimer une instance

<span id="stop-rename-and-delete"></span>

Envoyez l’ETag actuel de l’environnement dans `If-Match` (droit `write` requis) :

| Opération                                                                                                        | Effet                                                                                                                 |
| ---------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `PATCH /api/v1/environments/{id}` avec `{"name":"New name"}`                                                     | Renommer l’instance                                                                                                   |
| `PATCH /api/v1/environments/{id}` avec `{"idle_policy":{"stop_after_seconds":3600,"delete_after_seconds":null}}` | Définir des délais d’inactivité propres à l’instance (`null` désactive le délai correspondant)                        |
| `PATCH /api/v1/environments/{id}` avec `{"idle_policy":null}`                                                    | Rétablir l’héritage continu des réglages du modèle sur une instance issue de ce modèle                                |
| `PATCH /api/v1/environments/{id}` avec `{"reclamation":{...}}`                                                   | Mettre à jour les délais de récupération des ressources sur une instance prête ou arrêtée qui utilise cette politique |
| `POST /api/v1/environments/{id}/start`                                                                           | Redémarrer une instance gérée arrêtée sans lancer d’exécution                                                         |
| `POST /api/v1/environments/{id}/stop`                                                                            | Arrêter une instance gérée compatible avec l’arrêt tout en conservant ses fichiers                                    |
| `DELETE /api/v1/environments/{id}`                                                                               | Détruire une instance gérée ou retirer l’enregistrement d’une cible externe                                           |

Terminez les exécutions actives et retirez les montages des fils avant de supprimer une instance. Dans Console, gérez les politiques d’inactivité sous **Environnements → Instances → Détails → Politique de rétention effective**. Les actions **Démarrer**, **Arrêter** et **Supprimer** sont accessibles depuis le menu de la ligne ou du panneau.

## Monter des environnements sur un fil

Rattachez une instance existante à un fil en utilisant l’ETag **du fil** :

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "If-Match: $THREAD_ETAG" \
  -d "{\"name\":\"data\",\"environment_id\":\"$ENVIRONMENT\"}"
```

- Le montage `workspace` utilise `/workspace`. Un montage nommé comme `data` utilise `/mnt/data`.
- Retirez un montage via `DELETE /api/v1/threads/{thread_id}/environments/{name}`.
- Par défaut (`lazy_environment: true`), les montages réservés ou arrêtés sont préparés à la première utilisation. Transmettez `{"options":{"overrides":{"lazy_environment":false}}}` pour préparer tous les montages avant l’exécution.
- Les fils issus d’une bifurcation partagent les montages, sauf si `fresh_environments` est défini. Les [sous-agents asynchrones](agent-configuration.md#subagents) suivent la politique d’environnement de leur lien de délégation.

### Réutiliser une instance avec un répertoire de projet

Dans Console, choisissez **Réutiliser un environnement existant** (nouvelle conversation) ou **Environnements et mémoire → Ajouter un environnement** (conversation existante). Renseignez si besoin le **Répertoire de travail** (`working_directory` dans l’API). Les chemins relatifs sont résolus depuis ce répertoire, et les commandes shell y démarrent. Plusieurs fils peuvent utiliser la même instance avec des répertoires différents. Ils partagent toutefois les mêmes processus système et le même espace de fichiers.

## Sélection d’un environnement pour une seule exécution

Pour remplacer le montage principal `workspace` le temps d’une exécution tout en gardant les montages enregistrés du fil, transmettez `options.environment` :

```json
{"mode":"fresh","template_id":"envtpl_..."}
```

```json
{"mode":"existing","environment_id":"env_..."}
```

Transmettez `{"mode":"none"}` (ou sélectionnez **Aucun environnement principal**) pour ignorer `workspace` le temps de cette exécution tout en conservant les montages nommés.

## Connecter votre propre machine

### Connecter un ordinateur client

Utilisez une connexion Envd sortante lorsque votre ordinateur peut joindre le plan de contrôle via HTTPS/WSS, mais que les workers de Service ne peuvent pas établir de connexion vers lui.

**Depuis Console (recommandé) :** ouvrez **Environnements → Instances → Connecter mon ordinateur**, installez le [lanceur macOS](../a13n-envd/installation.md#connect-this-computer-from-console) (ou exécutez la commande de terminal affichée), puis saisissez le code de vérification et validez.

**Depuis la CLI ou l’API :** exécutez `a13n-envd connect-service` (voir [Se connecter à Service](../a13n-envd/configuration.md#connect-to-service)) ou effectuez un préenregistrement avec `POST /api/v1/client-environments?workspace_id=…` :

```json
{
  "device_id": "dev-example",
  "name": "Laptop",
  "default_working_directory": "/Users/example/project",
  "permission_ceiling": {"operations": ["environment.file.list", "environment.file.read_text"]}
}
```

Enregistrez le `token` reçu dans un fichier privé (`0600`), puis lancez Envd avec `A13N_ENVD_TRANSPORT=reverse_websocket`, `A13N_ENVD_REVERSE_WS_URL` et `A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE`. Les utilisateurs disposant du droit `run` dans l’espace de travail peuvent sélectionner cet ordinateur tant qu’il est connecté. Pour le déconnecter, appuyez sur `Ctrl+C` dans Envd.

### Enregistrer une cible externe

Si les workers de Service peuvent joindre directement votre ordinateur via HTTPS (ou en HTTP sur l’interface de bouclage) :

1. Lancez un [daemon Envd HTTP](../environments/remote-envd.md#connect-to-an-existing-http-daemon) avec un identifiant d’appareil stable et un jeton.
2. Autorisez le point d’accès dans la [politique de trafic sortant](configuration.md#outbound-requests).
3. Enregistrez la cible avec le droit `write` dans l’espace de travail :

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"endpoint":"https://build-box.example.com:8443","token":"YOUR_ENVD_TOKEN","name":"Build box"}'
```

Les cibles HTTP externes sont privées : seule l’identité qui les a enregistrées y a accès. Pour renouveler le jeton ou changer le point d’accès, utilisez `PATCH /api/v1/environments/{id}` avec `If-Match`.

## Options avancées

### Sandboxes Kubernetes

Kubernetes exécute chaque instance dans un Pod, avec Envd dans un conteneur désigné.

1. Demandez à votre opérateur de configurer `environments.kubernetes_clusters` ou utilisez l’option d’activation Helm de la [configuration Kubernetes pour les opérateurs](configuration.md#kubernetes-environments).
2. Créez un fournisseur Kubernetes sous **Paramètres de l’espace de travail → Fournisseurs → Environnement**, choisissez le profil de cluster et l’espace de noms, puis cliquez sur **Vérifier la connexion**.
3. Construisez une image `a13n-sandbox` correspondante et publiez-la dans le registre (ou chargez-la avec `kind load`) :

```sh
make image-sandbox SANDBOX_IMAGE=a13n-sandbox:local
kind load docker-image a13n-sandbox:local --name my-cluster
```

4. Créez un modèle dans Console (ou via le champ API `config`) :

```json
{
  "recipe": {
    "execution_container": "envd",
    "envd_launcher": "non_root",
    "connection": "direct",
    "pod_template": {
      "spec": {
        "restartPolicy": "Never",
        "containers": [{"name": "envd", "image": "a13n-sandbox:local"}]
      }
    }
  },
  "reclamation": {
    "idle_delete_seconds": 1800,
    "preparation_seconds": 600,
    "failed_retention_seconds": 3600
  }
}
```

- **Mode de démarrage (`envd_launcher`) :** `non_root` (par défaut) respecte le profil Restricted de Pod Security (UID et GID 1000, trafic sortant en mode `inherit`, sans bureau graphique ni sudo). `root` exige un espace de noms qui autorise les conteneurs root.
- **Connexion :** `direct` se connecte à l’IP du Pod ; `port_forward` utilise `kubectl` pour le débogage local.
- **Stockage et diagnostic :** ajoutez des volumes persistants avec `recipe.storage`, consultez les événements et les journaux du Pod via `GET /api/v1/environments/{id}/kubernetes/diagnostics` et `/kubernetes/logs`, ou reportez la suppression pour inactivité avec `PUT /api/v1/environments/{id}/debug-hold`.

### WebSocket sortant pour les sandboxes gérés

Dans un modèle Docker, E2B, Daytona, Modal, Sprites ou Vercel, définissez `execution: "envd_ws"` pour qu’Envd ouvre une connexion sortante vers le plan de contrôle sans exposer de port HTTP entrant. Définissez `server.public_url` sur une origine HTTPS accessible depuis le sandbox et activez le transfert WebSocket. L’aperçu du bureau autonome dans Console nécessite `envd_http`.

### Installation et mises à niveau d’Envd

Les recettes gérées acceptent `envd_management` :

| Valeur         | Responsabilité                                                                                                |
| -------------- | ------------------------------------------------------------------------------------------------------------- |
| `managed`      | Service installe la version épinglée d’Envd et le redémarre à la création, à la reprise ou à la mise à niveau |
| `preinstalled` | Vous fournissez Envd et sa commande de démarrage ; Service vérifie uniquement qu’il est prêt                  |

La préparation automatique et les images Docker officielles utilisent `managed` par défaut. Les images, modèles et instantanés personnalisés utilisent `preinstalled` par défaut. La mise à niveau d’une instance gérée met fin aux sessions et processus Envd actifs. En cas d’échec, choisissez **Relancer la préparation** (`POST /api/v1/environments/{id}/retry-creation`).

### Identifiants HTTPS dans les commandes

Pour injecter des secrets dans des requêtes HTTPS sans exposer les jetons réels dans les variables d’environnement, créez des [identifiants de trafic sortant](resources.md#egress-credentials) dans l’espace de travail et référencez-les dans la configuration de session :

```json
{
  "egress_mode": "controlled",
  "egress": {
    "destinations": { "mode": "allowlist", "hosts": ["api.github.com"] },
    "secrets": [
      {
        "env": "GH_TOKEN",
        "credential_id": "ecred_your_credential_id",
        "inject_hosts": ["api.github.com"]
      }
    ]
  }
}
```

Associez cette politique au moyen de `default_session_configuration` sur un agent, d’une liaison de fil (`PUT /api/v1/threads/{thread_id}/session-bindings/{environment_id}/{name}`) ou de `options.environment.session_configuration`. Envd expose une valeur de substitution dans `$GH_TOKEN` et la remplace par le secret réel uniquement dans les en-têtes des requêtes HTTPS envoyées aux hôtes de `inject_hosts`.

### Paramètres d’Envd

Chaque modèle comprend un panneau **Paramètres d’Envd** (`recipe.envd` dans l’API). Vous pouvez y régler les limites de concurrence au niveau de l’appareil et de la session, les tailles de fichiers et de sorties ainsi que les délais d’expiration des sessions :

```json
{
  "envd": {
    "limits": {
      "max_concurrent_file_transfers": 32
    },
    "idle_timeout_ms": 3600000
  }
}
```

Les paramètres sont figés à la création de l’instance. Créez une nouvelle instance pour appliquer les modifications apportées au modèle.

## Computer Use : contrôle de bureau

<span id="create-a-docker-desktop"></span> <span id="automatic-vercel-desktops"></span> <span id="enable-observation-and-interaction"></span> <span id="computer-coordinate-mode"></span> <span id="desktop-access-prerequisites"></span> <span id="get-and-return-desktop-control"></span> <span id="upgrade-desktop-control"></span> <span id="automatic-sprites-desktops"></span>

- [Travailler avec un bureau graphique](computer-use.md)

### Lire et modifier des fichiers sur un montage de fil

Les clients disposant du droit `run` dans l’espace de travail peuvent appeler `POST /api/v1/threads/{thread_id}/environments/{mount_name}/files`. Indiquez la valeur attendue d’`environment_id` à chaque requête. Les chemins sont relatifs au répertoire de travail monté. Envoyez par exemple `{"action":"list","environment_id":"env_example","path":""}` pour parcourir la racine. Chaque page de résultats liste les fichiers ordinaires et les répertoires et renvoie un décalage pour poursuivre le parcours.

Conservez le `binding` renvoyé avec le projet et transmettez-le lors des appels suivants. Utilisez `read` pour obtenir le contenu, un chemin absolu sur l’appareil et un identifiant de révision SHA-256. Utilisez `locate` pour obtenir seulement le chemin. L’action `read` accepte l’encodage UTF-8 ou base64 pour les ressources binaires. Pour remplacer un fichier UTF-8, envoyez `write` avec la liaison, la révision et le nouveau contenu. La taille des fichiers est limitée à 16 Mio.

- **HTTP 409** (`conflict` avec `error.details.reason` égal à `save_in_progress`) signifie qu’un autre enregistrement est en cours dans le même environnement et au même chemin absolu. Service rejette immédiatement la requête sans la mettre en file d’attente. Réessayez une fois l’autre enregistrement terminé.
- **HTTP 412** (`precondition_failed`) signifie que le fichier a changé depuis votre lecture. Lisez sa dernière version, intégrez vos modifications puis renvoyez la nouvelle révision et le contenu mis à jour.

Un outil externe peut encore écrire dans le fichier entre la vérification de la révision et le remplacement atomique effectué par Envd.

Ce point d’accès ouvre une session Envd de courte durée, limitée au répertoire du montage, dans laquelle les commandes sont désactivées. Il exige une cible Envd prête sur HTTP ou WebSocket inverse et les autorisations de fichiers du montage. Il refuse les fournisseurs uniquement natifs et les montages assortis de politiques de session personnalisées, notamment l’isolation par VM. Il ne démarre ni instance ni exécution de modèle.

### Accéder à un appareil associé sans fil de conversation

Le propriétaire de l’enregistrement de l’appareil peut appeler `POST /api/v1/environments/{environment_id}/files` avec le droit `run` dans l’espace de travail de cet enregistrement. Les corps de requête et les réponses pour `list`, `locate`, `read` et `write` sont les mêmes que pour les fichiers d’un fil. L’`environment_id` du corps doit correspondre à celui de l’URL. Les chemins sont relatifs au répertoire de travail par défaut enregistré. Pour écrire, utilisez la liaison et la révision renvoyées par ce point d’accès, et non celles d’un montage de fil. Le renouvellement des identifiants invalide la liaison. Parcourez ou relisez les fichiers pour en obtenir une nouvelle.

L’appareil doit être prêt et connecté avec ses identifiants dédiés. Service vérifie chaque opération au regard du plafond d’autorisations enregistré et des capacités déclarées. Chaque requête ouvre une session Envd limitée à ce répertoire, avec les commandes désactivées et un accès en lecture seule sauf pour l’action `write`. Aucun fil, montage ni exécution n’est créé.
