---
title: Environnements
description: Montez des espaces de travail isolés pour les exécutions Harness, appliquez des limites d’autorisation aux opérations sur les fichiers et au shell, et gérez les processus d’arrière-plan sur des cibles locales ou cloud.
---

Avec `DynamicEnvironmentCapability`, l’agent accède à des outils de gestion de fichiers, à un shell et, en option, à des outils de contrôle du bureau via un `EnvironmentSource` fourni par l’hôte. Harness ouvre chaque source à la première utilisation, applique les limites d’autorisation du montage et détache les ressources d’exécution à la fin de l’exécution. L’hôte gère la création et la destruction des cibles.

## Fournir une source

Implémentez `EnvironmentSource` de sorte que `async def ensure_ready()` renvoie un `EnvironmentConnector`, puis transmettez la source à `run(environment=...)` :

```python title="environment_demo.py"
import asyncio
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration
from a13n_harness.environment.execution import EnvironmentConnector
from a13n_harness.environment.models import EnvironmentDescriptor, EnvironmentState
from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL
from pydantic_ai.models.test import TestModel


@dataclass(frozen=True)
class PreparedSource:
    connector: EnvironmentConnector

    @property
    def provider_key(self) -> str:
        return self.connector.provider_key

    @property
    def environment_id(self) -> str:
        return self.connector.environment_id

    @property
    def descriptor(self) -> EnvironmentDescriptor:
        return self.connector.descriptor

    @property
    def state(self) -> EnvironmentState | None:
        return self.connector.state

    async def ensure_ready(self) -> EnvironmentConnector:
        return self.connector


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=TestModel(),
        capabilities=(DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),),
    )
    with TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        (root / "message.txt").write_text("Hello from the workspace.\n", encoding="utf-8")
        connector = DIRECT_LOCAL.execution_connector(
            {"root": {"path": str(root)}}, environment_id="env-workspace"
        )
        result = await executable.run("Read message.txt.", environment=PreparedSource(connector))
        print(result.output_or_raise())


asyncio.run(main())
```

## Montages, chemins et limites d’autorisation

Passez `environment=source` pour monter `/workspace`. Pour combiner plusieurs répertoires et restreindre les actions autorisées, passez à `environments=` un dictionnaire avec des `EnvironmentMount` :

```python
from a13n_harness import EnvironmentMount
from a13n_harness.environment import FILE_READ_ACTIONS, EnvironmentPermissionSet

result = await executable.run(
    "Build output from reference data",
    environments={
        "build": build_source,
        "data": EnvironmentMount(
            data_source,
            permission_ceiling=EnvironmentPermissionSet(operations=FILE_READ_ACTIONS),
            working_directory="/reference",
        ),
    },
    default_environment="build",
)
```

- **Chemins de montage :** le montage par défaut correspond à `/workspace`. Les montages nommés correspondent à `/environment/{name}`, sauf si vous définissez un autre chemin avec `mount_path`.
- **Jeux d’autorisations intégrés :** `FILE_READ_ACTIONS` (`view`, `ls`, `glob`, `grep`), `FILE_ACTIONS` (ajoute `write`, `edit`, `multi_edit`, `mkdir`, `move`, `copy`, `delete`), `FILE_EXECUTION_ACTIONS` (par défaut ; ajoute `shell_exec` et les commandes de gestion des processus) et `COMPUTER_ACTIONS` (outils de contrôle du bureau, à activer explicitement).
- **Isolation au niveau du système :** les limites d’autorisation restreignent les opérations que le modèle peut appeler dans l’environnement. Le backend choisi fournit le sandbox au niveau du système d’exploitation ([isolation Envd](../a13n-envd/isolation.md), Docker ou [sandboxes cloud](../environments/index.md)).

## Contrôle des processus shell et gestion de l’état

- **Shell au premier plan et en arrière-plan :** `shell_exec` attend au maximum `ToolExecutionConfig.foreground_wait_seconds` (5 s par défaut), puis renvoie soit la sortie d’une commande terminée, soit une référence vers le processus encore actif (`exec-*` avec un `ToolExecutionRuntime` de l’hôte, ou `process-*` limité à l’exécution). L’agent suit le processus via `shell_info`, `shell_wait` (avec un `next_offset` explicite), `shell_input` et `shell_signal`.
- **Cycle de vie de l’état côté hôte :** enregistrez l’`EnvironmentState` de référence dans le stockage de votre application hôte avant de renvoyer un connecteur (voir [Cycle de vie et état](../environments/lifecycle.md)). La cible sous-jacente (conteneur ou répertoire) subsiste à la fin de l’exécution.
