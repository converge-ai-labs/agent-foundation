---
title: Configuration et limites des fournisseurs cloud
sidebarTitle: Fournisseurs cloud
description: Configurez les sandboxes cloud E2B, Daytona, Modal, Vercel, Sprites, boxd et kosa8 en mode natif ou Envd, avec des images de bureau personnalisées.
---

Choisissez un backend cloud dans la [vue d’ensemble des environnements](index.md#choose-a-backend), répartissez les paramètres selon la [configuration](configuration.md), puis sauvegardez les cibles renvoyées selon leur [cycle de vie](lifecycle.md).

## Fournisseurs cloud

Daytona et Modal passent par Envd. E2B, Vercel et Sprites prennent en charge les opérations natives de fichiers et de shell ainsi qu’Envd. boxd et kosa8 se limitent aux opérations natives. Stockez les clés API dans votre magasin d’identifiants et gardez les secrets hors des recettes et de l’`EnvironmentState` sauvegardé :

| Fournisseur    | Réglages du backend                                                                | Champs d’authentification  | Réglages courants de la recette                                                                                       |
| -------------- | ---------------------------------------------------------------------------------- | -------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| E2B            | `domain`, `api_url` facultatif                                                     | `api_key`                  | `template`, `execution`, `preparation`, `desktop`, `user`, `root`, `allow_internet_access`, `timeout_seconds`         |
| Daytona        | `organization_id`, `target` (`us` par défaut)                                      | `api_key`                  | `snapshot` (`"auto"` ou nom du snapshot), `desktop`, `desktop_assistance`                                             |
| Modal          | `workspace` facultatif, `app_name` (`a13n-sandboxes`), `environment_name` (`main`) | `token_id`, `token_secret` | `image` (`"auto"` ou identifiant d’image), `desktop`, `desktop_assistance`, `cpu`, `memory` (Mio), `timeout_seconds`  |
| Vercel Sandbox | `team_id`, `project_id`                                                            | `api_key` (jeton d’accès)  | `execution`, `snapshot` (`"auto"` ou identifiant), `desktop`, `runtime`, `vcpus`, `timeout_seconds`                   |
| Fly.io Sprites | `organization`                                                                     | `api_key` (jeton Sprites)  | `region`, `execution`, `desktop`                                                                                      |
| boxd           | `region` (`fra` ou `nyc`), `organization` facultatif                               | `api_key`                  | `size` (`1x4` à `8x32`), `volumes`, `from_snapshot`, `auto_suspend_timeout_seconds`, `auto_hibernate_timeout_seconds` |
| kosa8          | Aucun                                                                              | `api_key`                  | `region` facultatif (`us` ou `us-ash1`), `size` (`2x4` à `16x32`), `image`, `disk_gb`, `docker`, `ttl_seconds`        |

### Reconnexion et cycle de vie

Créez ou démarrez la cible via la couche de gestion, sauvegardez l’`EnvironmentState` renvoyé avant de lancer les agents, puis rattachez chaque exécution à un connecteur à cible fixe. Une fois le travail terminé, arrêtez ou détruisez la cible via la couche de gestion :

| Fournisseur    | Arrêt et reprise                                                              | Mémoire conservée | Expiration et maintien en vie                                                                                    |
| -------------- | ----------------------------------------------------------------------------- | ----------------- | ---------------------------------------------------------------------------------------------------------------- |
| E2B            | Pause et reprise natives, disque conservé                                     | Oui               | Durée de vie renouvelable du sandbox entier (`timeout_seconds`, `3600` par défaut)                               |
| Daytona        | Arrêt et démarrage natifs, y compris pour les sandboxes archivés              | Non garanti       | Désactivez la suppression automatique et vérifiez l’absence de durée de vie stricte imposée par l’organisation   |
| Modal          | Snapshot du système de fichiers à l’arrêt ; `start()` crée un nouveau sandbox | Non               | 24 h d’exécution au maximum ; snapshots sans expiration, nettoyés à la reprise ou à la destruction               |
| Vercel Sandbox | Arrêt et reprise natifs d’une cible nommée, disque conservé                   | Non               | Délai de session renouvelable dans la limite totale ; les snapshots pris à l’arrêt n’expirent pas                |
| Fly.io Sprites | Pas de `stop()` explicite ; mise en veille et réveil automatiques             | Non garanti       | Le disque persistant survit à la mise en veille ; détruisez explicitement la cible après usage                   |
| boxd           | Hibernation et réveil natifs, disque et RAM conservés                         | Oui               | Pas d’expiration stricte ; `auto_hibernate_timeout_seconds` peut arrêter la cible jusqu’à un `start()` explicite |
| kosa8          | Mise en veille et réveil natifs, disque et mémoire conservés                  | Oui               | Mise en veille sur inactivité désactivée ; `ttl_seconds` peut supprimer le sandbox à expiration                  |

### Exécution E2B

Utilisez `template: "base"` pour les opérations natives de fichiers et de shell (`/home/user`, `/usr/bin/python3`) sans build personnalisé, ou lancez `cd examples/environment-provider && uv run python -m a13n_environment_example.e2b` pour suivre un exemple qui nettoie lui-même ses ressources :

```python
import os
from a13n_service.providers.environments.e2b.definition import E2B

recipe = {"template": "base", "timeout_seconds": 300}
async with await E2B.open_provider(
    configuration={"domain": "e2b.dev"}, credential={"api_key": os.environ["E2B_API_KEY"]}
) as provider:
    state = await provider.create(recipe, environment_id="env-example", operation_id="op-create")
    await state_store.publish(environment_key, state)
    connector = E2B.execution.execution_connector(
        E2B.execution_environment(recipe),
        credential={"api_key": os.environ["E2B_API_KEY"]},
        environment_id="env-example",
        state=state,
    )
result = await executable.run("Inspect the sandbox", environment=PreparedSource(connector))
```

E2B natif limite les tampons d’observation indépendamment de la durée de vie du sandbox (`max_active_observations=128`, `max_observation_bytes=1 MiB`, `max_retained_output_bytes=128 MiB`, `request_timeout_seconds=30`). Pour Envd sans interface graphique, utilisez un modèle avec glibc 2.39 ou ultérieur (Debian 13, Ubuntu 24.04 ou ultérieur) et `{"template": "your-base", "execution": "envd_http", "preparation": "headless", "timeout_seconds": 1200}` (`>= 960` s).

### Préparation d’un bureau E2B

Activez **Automatic desktop** dans Service (`{"template": "auto", "execution": "envd_http", "desktop": true, "desktop_assistance": true}`) pour construire et réutiliser automatiquement un modèle de bureau privé. Vous pouvez aussi construire un modèle personnalisé à partir d’un binaire Envd Linux `amd64` :

```bash
cd examples/environment-provider && uv sync --locked
uv run python desktop_template.py my-envd-desktop --binary /absolute/path/to/linux-amd64/a13n-envd
```

Les opérations de fichiers, de shell et de [Computer Use](../a13n-envd/computer-use.md) passent par EIP dans `/workspace`. Le superviseur de bureau gère la consultation et la prise en main humaines, avec des accès révocables.

### Daytona

Définissez la région par défaut de votre organisation dans Daytona et fournissez une clé API avec les permissions Sandbox et Snapshot. Utilisez `snapshot: "auto"` (2 vCPU, 4 Gio de RAM, 10 Gio de disque) pour la préparation automatique d’Envd, avec ou sans bureau. Pour construire à l’avance un snapshot personnalisé dont les clés se limitent aux permissions d’exécution :

```bash
uv run --with daytona==0.225.0 python examples/environment-provider/daytona_desktop_snapshot.py \
  my-envd --region us --binary /absolute/path/to/linux-amd64/a13n-envd
```

L’agent travaille via EIP dans `/workspace` sur le port `8888`. L’assistance humaine au bureau utilise des routes signées de courte durée sur le port `6081`.

### Modal

Fournissez `token_id` et `token_secret` et laissez `image` vide ou à `"auto"`. Utilisez `desktop=false` sans interface graphique et `desktop=true` pour Computer Use et l’assistance humaine à 2 CPU et 4 096 Mio. Les builds automatiques de Modal et Daytona acceptent aussi une `base_image` facultative épinglée par empreinte (glibc ≥ 2.39, UID et GID 1000 libres). Pour construire une image personnalisée préinstallée :

```sh
uv run --locked python examples/environment-provider/modal_desktop_image.py \
  --app a13n-sandbox-dev --binary /path/to/linux-amd64/a13n-envd
```

Référencez l’image obtenue sous `"image": "im-..."` avec `"envd_management": "preinstalled"` et `"startup_command": ["a13n-sandbox-entrypoint", "a13n-sandbox-desktop", "a13n-envd", "supervise"]`. EIP travaille dans `/workspace` (UID/GID 1000) via TLS sur le port `8888`. Le visualiseur utilise un autre port, `6081`.

### Vercel Sandbox

Utilisez `execution: "native"` (`/vercel/sandbox`) pour les opérations natives de fichiers et de shell, ou `{"execution": "envd_http", "snapshot": "auto", "desktop": false, "timeout_seconds": 2700}` pour préparer Envd dans `/workspace` (UID/GID 1001). `desktop: true` active Computer Use et l’accès humain. Vous pouvez aussi construire un snapshot personnalisé avec `uv run --locked python examples/environment-provider/vercel_desktop_snapshot.py --binary /path/to/linux-amd64/a13n-envd`, puis passer `"envd_management": "preinstalled"` et le `startup_command` à exécuter en arrière-plan.

### Fly.io Sprites

Sprites utilise par défaut `/home/sprite` en mode natif, ou installe Envd sans interface graphique pour `execution="envd_http"` (`desktop=false`). Activez Desktop dans Service pour [préparer automatiquement les bureaux Sprites](../a13n-service/computer-use.md#automatic-sprites-desktops). Les Sprites se mettent en veille durant l’inactivité et se réveillent à l’exécution, sans appel à `stop()`.

### boxd

Chaque environnement provisionne une VM [boxd](https://boxd.sh?ref=agent-foundation) isolée dans `/home/boxd` (`pip install a13n-harness[boxd]`, clé API via `boxd auth keys create <name>`). `stop()` met le disque, la mémoire et les processus en hibernation. `start()` réveille la machine.

### kosa8

Créez dans le tableau de bord [kosa8](https://kosa8.com) une clé API pour l’organisation qui hébergera vos sandboxes. Le fournisseur utilise l’API REST kosa8 Cloud sans dépendance supplémentaire. Chaque environnement obtient une microVM dont la racine par défaut est `/workspace`. Réglez `region` sur `us` ou `us-ash1` dans la recette pour placer les nouvelles instances, ou omettez-le pour reprendre la région par défaut de l’organisation.

Choisissez une `size` : `2x4`, `4x8`, `8x16` ou `16x32` (vCPU × Gio). Omettez `image` pour utiliser le modèle Ubuntu `universal-<size>` correspondant, avec `python3` fourni. Pour une image personnalisée, définissez `python` et `shell` sur les exécutables présents dans l’image ; le contrôle de disponibilité vérifie le Python configuré. `disk_gb` et `docker: true` exigent une image explicite. Pour Docker, cette image doit aussi contenir `dockerd`.

`stop()` met le sandbox en veille en préservant la mémoire, le disque et les processus. `start()` le réveille. La mise en veille automatique est désactivée. Une nouvelle connexion d’exécution refuse un sandbox en veille. En revanche, un appel de fichiers ou de shell sur une connexion existante peut réveiller un sandbox mis en veille depuis l’ouverture. Réglez `ttl_seconds` pour que kosa8 supprime la cible après ce nombre de secondes ; Service ne renouvelle pas ce délai.

### Configuration en mode embarqué

Rattachez directement une cible depuis un hôte Python embarqué avec `select_builtin_environment_providers` et un `EnvironmentState` sauvegardé :

```python
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers

(DAYTONA,) = select_builtin_environment_providers(("daytona",))
connector = DAYTONA.execution_connector(
    {"snapshot": "my-envd"},
    configuration={"organization_id": "your-organization"},
    credential={"api_key": api_key},
    environment_id="env-workspace",
    state=saved_state,
)
async with await connector.open() as execution:
    assert execution.operations.files is not None
    listing = await execution.operations.files.list("/", max_results=20)
```

### Validation dans le cloud

Lancez les tests unitaires hors ligne des adaptateurs par défaut. Pour activer les vérifications en conditions réelles, fournissez des identifiants propres au fournisseur : ces vérifications créent puis nettoient des sandboxes facturables.

```sh
A13N_TEST_CLOUD_PROVIDERS=daytona make test \
  PYTHON_TEST_DIRS=packages/a13n-service/tests/environment_providers/test_cloud_live.py
```

Documentation des SDK fournisseurs : [E2B](https://e2b.dev/docs), [Daytona](https://www.daytona.io/docs/en/python-sdk/async/async-sandbox/), [Modal](https://modal.com/docs/guide/sandbox-snapshots), [Vercel Sandbox](https://github.com/vercel/sandbox), [Sprites](https://docs.sprites.dev/api/dev-latest/exec/), [boxd](https://docs.boxd.sh/reference/python-sdk?ref=agent-foundation) et [kosa8](https://docs.kosa8.com/guides/cloud/).
