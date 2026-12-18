---
title: Ausführungsumgebungen
description: Binde isolierte Workspaces in Harness-Runs ein, begrenze Datei- und Shell-Berechtigungen und verwalte Hintergrundprozesse auf lokalen Zielen und in der Cloud.
---

Mit `DynamicEnvironmentCapability` erhält ein Agent Tools für Dateien und die Shell sowie optional für den Desktop. Der Host stellt dafür eine `EnvironmentSource` bereit. Harness öffnet jede Quelle erst bei der ersten Nutzung, setzt die Berechtigungsgrenzen des Mounts durch und löst beim Schließen des Runs die zugehörigen Ausführungsressourcen. Der Host ist dafür zuständig, das Ziel anzulegen und wieder zu entfernen.

## Eine Quelle bereitstellen

Implementiere `EnvironmentSource` so, dass `async def ensure_ready()` einen `EnvironmentConnector` zurückgibt, und übergib die Quelle an `run(environment=...)`:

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

## Mounts, Pfade und Berechtigungsgrenzen

Mit `environment=source` bindest du die Quelle unter `/workspace` ein. Übergib eine Zuordnung mit `EnvironmentMount`-Einträgen an `environments=`, um mehrere Verzeichnisse einzubinden und die zulässigen Aktionen einzuschränken:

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

- **Mount-Pfade:** Der Standard-Mount ist unter `/workspace` erreichbar. Benannte Mounts liegen unter `/environment/{name}`, sofern `mount_path` keinen anderen Pfad vorgibt.
- **Integrierte Berechtigungssätze:** `FILE_READ_ACTIONS` (`view`, `ls`, `glob`, `grep`), `FILE_ACTIONS` (zusätzlich `write`, `edit`, `multi_edit`, `mkdir`, `move`, `copy`, `delete`), `FILE_EXECUTION_ACTIONS` (Standard; zusätzlich `shell_exec` und Prozesssteuerung) und `COMPUTER_ACTIONS` (Desktop-Tools; explizit zu aktivieren).
- **Isolation auf Betriebssystemebene:** Die Berechtigungsgrenzen schränken ein, welche Operationen der Ausführungsumgebung das Modell aufrufen kann. Für die Sandbox auf Betriebssystemebene sorgt das gewählte Backend ([Envd-Isolation](../a13n-envd/isolation.md), Docker oder [Cloud-Sandboxes](../environments/index.md)).

## Shell-Prozesse steuern und Zustand verwalten

- **Shell im Vorder- und Hintergrund:** `shell_exec` wartet bis zu `ToolExecutionConfig.foreground_wait_seconds` (standardmäßig 5 Sekunden) und gibt dann entweder die Ausgabe des abgeschlossenen Prozesses oder ein Handle für den laufenden Prozess zurück (`exec-*` bei einer `ToolExecutionRuntime` des Hosts, sonst `process-*` lokal zum Run). Der Agent verfolgt und steuert den Prozess mit `shell_info`, `shell_wait` (mit explizitem `next_offset`), `shell_input` und `shell_signal`.
- **Zustand im Host:** Speichere den maßgeblichen `EnvironmentState` im Speicher deines Hosts, bevor du einen Connector zurückgibst (siehe [Lebenszyklus und Zustand](../environments/lifecycle.md)). Beim Schließen eines Runs bleiben der zugrunde liegende Container beziehungsweise das Verzeichnis bestehen.
