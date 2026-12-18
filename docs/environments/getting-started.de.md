---
title: Schnellstart für Ausführungsumgebungen
sidebarTitle: Schnellstart
description: In Python einen Direct-Local-Workspace öffnen, über die einheitliche Schnittstelle EnvironmentExecution Dateien schreiben und lesen und Ressourcen zuverlässig freigeben.
---

Dieses Beispiel nutzt Direct Local für den Zugriff auf ein temporäres Verzeichnis. Du brauchst Python 3.13 und `uv`; ein Modell, ein Daemon, eine Docker-Installation oder ein Cloud-Konto sind nicht erforderlich.

## Aus einem Checkout installieren

Klone das Repository und installiere Harness anhand des Lockfiles. Wenn du bereits einen Checkout hast, führe nur den letzten Befehl in dessen Stammverzeichnis aus:

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
uv sync --locked --package a13n-harness
```

Die Ausführungs-APIs sind Teil von `a13n-harness`. Die optionalen Anbieter-SDKs stecken in den Extras `docker`, `e2b` und `modal`. Das lokale Beispiel benötigt keines davon.

## Vollständiges Dateibeispiel ausführen

1. Speichere das folgende Programm als `environment_example.py` im Stammverzeichnis des Repositorys.
2. Führe `uv run python environment_example.py` aus.
3. Prüfe, ob das Programm `Hello from Environment` ausgibt und sich erfolgreich beendet.

```python
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL


async def main() -> None:
    with TemporaryDirectory(prefix="a13n-workspace-") as temporary:
        workspace = Path(temporary).resolve()
        connector = DIRECT_LOCAL.execution_connector(
            {"root": {"path": str(workspace)}},
            environment_id="env-example",
        )
        async with await connector.open() as execution:
            files = execution.operations.files
            assert files is not None
            await files.write_text("/hello.txt", "Hello from Environment", mode="upsert")
            assert (await files.read_text("/hello.txt")).text == "Hello from Environment"
            print("Hello from Environment")
        assert (workspace / "hello.txt").is_file()
        assert connector.state is None


asyncio.run(main())
```

Das Programm läuft in drei Schritten ab:

1. `TemporaryDirectory` legt das Verzeichnis auf dem Host an. Der Konnektor beschreibt es, ohne I/O auszuführen.
2. `await connector.open()` öffnet eine einsatzbereite Ausführung. Deren Dateischnittstelle bildet den logischen Pfad `/hello.txt` auf `workspace / "hello.txt"` ab.
3. Beim Verlassen des `async with`-Blocks wird die Ausführung geschlossen. Das folgende `assert` prüft, dass die Datei noch vorhanden ist. Danach räumt der äußere `TemporaryDirectory`-Block das Verzeichnis mitsamt der Datei auf.

Direct Local läuft unter dem Betriebssystemkonto des Hosts und bildet logische Pfade auf das Workspace-Verzeichnis ab. Wenn du Isolation auf Betriebssystemebene brauchst, geht es mit der [Backend-Auswahl](index.md#choose-a-backend) weiter.

## Den Konnektor mit Harness nutzen

Im [vollständigen Harness-Beispiel für eine Ausführungsquelle](../a13n-harness/environments.md#supply-a-source) erfährst du, wie du diesen Workspace einem Agenten bereitstellst. Das Beispiel stellt eine vom Host verwaltete `PreparedSource` bereit und aktiviert mit `DynamicEnvironmentCapability` die Datei-Tools.

Wenn deine asynchrone Anwendung diese Objekte bereits definiert, übergib die Quelle beim Start des Runs:

```python
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

Lass das Zielverzeichnis bestehen, bis der Run beendet ist. Im obigen Programm führst du den Agenten dafür innerhalb des `TemporaryDirectory`-Blocks aus. Harness öffnet beim ersten Zugriff eine neue Ausführung und schließt sie am Ende des Runs. Die Capability stellt die Tools bereit, die das Modell aufrufen kann.

Als Nächstes findest du die Datei-APIs unter [Operationen](operations.md), die Wiederverwendung von Zielen unter [Lebenszyklus und Zustand](lifecycle.md) und den vollständigen Agenten-Workflow unter [Harness-Integration](../a13n-harness/environments.md).
