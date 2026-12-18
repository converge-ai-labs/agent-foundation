---
title: Cloud-Provider einrichten und Limits verstehen
sidebarTitle: Cloud-Provider
description: Konfiguriere Cloud-Sandboxes mit E2B, Daytona, Modal, Vercel, Sprites, boxd und kosa8 für native oder Envd-Ausführung und eigene Desktop-Images.
---

Wähle ein Cloud-Backend in der [Übersicht der Ausführungsumgebungen](index.md#choose-a-backend), ordne Eingaben wie unter [Konfiguration](configuration.md) zu und speichere zurückgegebene Ziele wie unter [Lebenszyklus](lifecycle.md) beschrieben.

## Cloud-Provider

Daytona und Modal nutzen Envd. E2B, Vercel und Sprites unterstützen native Datei- und Shell-Operationen ebenso wie Envd. boxd und kosa8 bieten ausschließlich native Datei- und Shell-Operationen. Lege API-Schlüssel in deinem Zugangsdaten-Speicher ab und halte Rezepte sowie gespeicherten `EnvironmentState` frei von Geheimnissen:

| Provider       | Backend-Einstellungen                                                            | Zugangsdatenfelder         | Häufige Rezepteinstellungen                                                                                         |
| -------------- | -------------------------------------------------------------------------------- | -------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| E2B            | `domain`, optional `api_url`                                                     | `api_key`                  | `template`, `execution`, `preparation`, `desktop`, `user`, `root`, `allow_internet_access`, `timeout_seconds`       |
| Daytona        | `organization_id`, `target` (Standard `us`)                                      | `api_key`                  | `snapshot` (`"auto"` oder Snapshot-Name), `desktop`, `desktop_assistance`                                           |
| Modal          | optional `workspace`, `app_name` (`a13n-sandboxes`), `environment_name` (`main`) | `token_id`, `token_secret` | `image` (`"auto"` oder Image-ID), `desktop`, `desktop_assistance`, `cpu`, `memory` (MiB), `timeout_seconds`         |
| Vercel Sandbox | `team_id`, `project_id`                                                          | `api_key` (Zugriffstoken)  | `execution`, `snapshot` (`"auto"` oder ID), `desktop`, `runtime`, `vcpus`, `timeout_seconds`                        |
| Fly.io Sprites | `organization`                                                                   | `api_key` (Sprites-Token)  | `region`, `execution`, `desktop`                                                                                    |
| boxd           | `region` (`fra` oder `nyc`), optional `organization`                             | `api_key`                  | `size` (`1x4`–`8x32`), `volumes`, `from_snapshot`, `auto_suspend_timeout_seconds`, `auto_hibernate_timeout_seconds` |
| kosa8          | Keine                                                                            | `api_key`                  | optional `region` (`us` oder `us-ash1`), `size` (`2x4`–`16x32`), `image`, `disk_gb`, `docker`, `ttl_seconds`        |

### Wiederverbindung und Lebenszyklus

Erstelle oder starte ein Ziel über die Verwaltung und speichere den zurückgegebenen `EnvironmentState`, bevor du Agents ausführst. Binde es pro Run über einen Connector mit festem Ziel an. Stoppe oder lösche es anschließend über die Verwaltung:

| Provider       | Stopp und Fortsetzen                                                                                   | RAM bleibt erhalten | Ablauf und Keepalive                                                                                                 |
| -------------- | ------------------------------------------------------------------------------------------------------ | ------------------- | -------------------------------------------------------------------------------------------------------------------- |
| E2B            | Natives Pausieren und Fortsetzen erhält den Datenträger.                                               | Ja                  | Verlängerbare TTL für die gesamte Sandbox (`timeout_seconds`, Standard `3600`)                                       |
| Daytona        | Nativer Stopp und Start, auch für archivierte Sandboxes                                                | Nicht zugesichert   | Erfordert deaktiviertes automatisches Löschen und keine verpflichtende feste Organisations-TTL.                      |
| Modal          | Dateisystem-Snapshot beim Stopp; `start()` erstellt eine neue Sandbox.                                 | Nein                | Höchstens 24 Stunden Laufzeit; Snapshots laufen nicht ab und werden beim Fortsetzen oder Löschen bereinigt.          |
| Vercel Sandbox | Nativer Stopp und Fortsetzen einer benannten Sandbox erhält den Datenträger.                           | Nein                | Session-Timeout bis zu einem Gesamtlimit verlängerbar; beim Stopp erstellte Snapshots laufen nicht ab.               |
| Fly.io Sprites | Kein explizites `stop()`; inaktive Sprites schlafen automatisch ein und wachen bei Nutzung wieder auf. | Nicht zugesichert   | Der persistente Datenträger bleibt im Ruhezustand erhalten. Lösche das Ziel nach Gebrauch ausdrücklich.              |
| boxd           | Nativer Ruhezustand und Aufwecken erhalten Datenträger und RAM.                                        | Ja                  | Keine feste Ablauffrist; optional hält `auto_hibernate_timeout_seconds` die Instanz bis zum expliziten `start()` an. |
| kosa8          | Nativer Ruhezustand und Aufwecken erhalten Datenträger und RAM.                                        | Ja                  | Ruhezustand bei Inaktivität ist aus. Optionale `ttl_seconds` löschen die Sandbox bei Ablauf.                         |

### E2B-Laufzeit

Verwende `template: "base"` für native Datei- und Shell-Operationen (`/home/user`, `/usr/bin/python3`) ohne eigenen Build. Alternativ zeigt `cd examples/environment-provider && uv run python -m a13n_environment_example.e2b` den Ablauf mit automatischer Bereinigung:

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

Native E2B-Ausführung begrenzt Beobachtungspuffer unabhängig von der Sandbox-TTL (`max_active_observations=128`, `max_observation_bytes=1 MiB`, `max_retained_output_bytes=128 MiB`, `request_timeout_seconds=30`). Nutze für Envd ohne Desktop eine Vorlage mit glibc ab 2.39 (Debian 13 oder Ubuntu ab 24.04) und `{"template": "your-base", "execution": "envd_http", "preparation": "headless", "timeout_seconds": 1200}` (Untergrenze `>= 960` Sekunden).

### E2B-Desktop vorbereiten

Aktiviere **Automatic desktop** in Service (`{"template": "auto", "execution": "envd_http", "desktop": true, "desktop_assistance": true}`), um eine private Desktop-Vorlage automatisch zu erstellen und wiederzuverwenden. Für eine eigene Vorlage verwende eine Linux-`amd64`-Binärdatei von Envd:

```bash
cd examples/environment-provider && uv sync --locked
uv run python desktop_template.py my-envd-desktop --binary /absolute/path/to/linux-amd64/a13n-envd
```

Datei-, Shell- und [Computer-Operationen](../a13n-envd/computer-use.md) laufen über EIP in `/workspace`. Der Desktop-Supervisor setzt widerrufbare Rechte zum Anzeigen und Übernehmen durch Menschen durch.

### Daytona

Lege die Standardregion deiner Organisation in Daytona fest und verwende einen API-Schlüssel mit Sandbox- und Snapshot-Berechtigungen. `snapshot: "auto"` bereitet Envd automatisch mit oder ohne Desktop vor (2 vCPUs, 4 GiB RAM, 10 GiB Datenträger). Wenn dein Schlüssel nur Laufzeitrechte hat, erstelle vorher einen eigenen Snapshot:

```bash
uv run --with daytona==0.225.0 python examples/environment-provider/daytona_desktop_snapshot.py \
  my-envd --region us --binary /absolute/path/to/linux-amd64/a13n-envd
```

Agent-Operationen verwenden EIP auf Port `8888` in `/workspace`. Die Desktop-Unterstützung für Menschen nutzt signierte, kurzlebige Routen auf Port `6081`.

### Modal

Übergib `token_id` und `token_secret`. Lass `image` offen oder setze es auf `"auto"` (`desktop=false` für den Betrieb ohne Desktop, `desktop=true` für Computer Use und Unterstützung durch Menschen mit 2 CPUs und 4096 MiB). Automatische Builds von Modal und Daytona akzeptieren optional ein per Digest festgelegtes `base_image` (glibc >= 2.39, freie UID/GID 1000). So baust du ein eigenes vorbereitetes Image:

```sh
uv run --locked python examples/environment-provider/modal_desktop_image.py \
  --app a13n-sandbox-dev --binary /path/to/linux-amd64/a13n-envd
```

Verwende das Ergebnis als `"image": "im-..."` mit `"envd_management": "preinstalled"` und `"startup_command": ["a13n-sandbox-entrypoint", "a13n-sandbox-desktop", "a13n-envd", "supervise"]`. EIP läuft in `/workspace` (UID/GID 1000) über TLS-Port `8888`, getrennt vom Viewer-Port `6081`.

### Vercel Sandbox

Verwende `execution: "native"` (`/vercel/sandbox`) für native Datei- und Shell-Operationen oder `{"execution": "envd_http", "snapshot": "auto", "desktop": false, "timeout_seconds": 2700}`, um Envd in `/workspace` (UID/GID 1001) vorzubereiten (`desktop: true` für Computer Use und menschlichen Zugriff). Du kannst auch mit `uv run --locked python examples/environment-provider/vercel_desktop_snapshot.py --binary /path/to/linux-amd64/a13n-envd` einen eigenen Snapshot vorbereiten und `"envd_management": "preinstalled"` sowie den Hintergrundbefehl `startup_command` übergeben.

### Fly.io Sprites

Sprites startet native Ausführung standardmäßig in `/home/sprite`. Mit `execution="envd_http"` und `desktop=false` installiert der Provider Envd ohne Desktop. Aktiviere Desktop in Service für [automatische Sprites-Desktops](../a13n-service/computer-use.md#automatic-sprites-desktops). Sprites schlafen bei Inaktivität automatisch ein und wachen bei Ausführung auf. Rufe dafür kein `stop()` auf.

### boxd

Jede Ausführungsumgebung stellt eine isolierte [boxd](https://boxd.sh?ref=agent-foundation)-VM unter `/home/boxd` bereit (`pip install a13n-harness[boxd]`, API-Schlüssel mit `boxd auth keys create <name>`). `stop()` versetzt Datenträger, Speicher und Prozesse in den Ruhezustand. `start()` weckt die Maschine auf.

### kosa8

Erstelle im [kosa8](https://kosa8.com)-Dashboard einen API-Schlüssel für die Organisation, die deine Sandboxes betreibt. Der Provider spricht die kosa8-Cloud-REST-API ohne weitere Abhängigkeiten an. Jede Ausführungsumgebung erhält eine microVM mit `/workspace` als Standard-Root. Setze im Rezept `region` auf `us` oder `us-ash1`, um neue Instanzen dort anzulegen. Ohne Angabe gilt der Organisationsstandard.

Wähle für `size` einen der Werte `2x4`, `4x8`, `8x16` oder `16x32` (vCPU × GiB). Ohne `image` wird die passende Ubuntu-Vorlage `universal-<size>` mit `python3` verwendet. Setze bei einem eigenen Image `python` und `shell` auf die ausführbaren Dateien im Image. Die Bereitschaftsprüfung prüft das konfigurierte Python. `disk_gb` und `docker: true` erfordern ein explizites Image, und Docker benötigt darin außerdem `dockerd`.

`stop()` versetzt die Sandbox in den Ruhezustand und erhält RAM, Datenträger und Prozesse. `start()` weckt sie. Automatischer Ruhezustand bei Inaktivität ist deaktiviert. Eine neue Ausführungsverbindung lehnt eine schlafende Sandbox ab. Datei- oder Shell-Aufrufe einer bereits geöffneten Verbindung können sie jedoch wecken, wenn sie erst nach dem Verbindungsaufbau eingeschlafen ist. Setze `ttl_seconds`, um kosa8 die Sandbox nach dieser Zeit löschen zu lassen. Service verlängert diese Frist nicht.

### Konfiguration für eingebettete Anwendungen

Verbinde einen eingebetteten Python-Host direkt über `select_builtin_environment_providers` und einen gespeicherten `EnvironmentState`:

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

### Cloud-Anbindung prüfen

Führe standardmäßig die Offline-Unit-Tests der Adapter aus. Aktiviere Live-Prüfungen mit Provider-spezifischen Zugangsdaten bewusst, denn sie erstellen und bereinigen kostenpflichtige Sandboxes:

```sh
A13N_TEST_CLOUD_PROVIDERS=daytona make test \
  PYTHON_TEST_DIRS=packages/a13n-service/tests/environment_providers/test_cloud_live.py
```

SDK-Dokumentation der Anbieter: [E2B](https://e2b.dev/docs), [Daytona](https://www.daytona.io/docs/en/python-sdk/async/async-sandbox/), [Modal](https://modal.com/docs/guide/sandbox-snapshots), [Vercel Sandbox](https://github.com/vercel/sandbox), [Sprites](https://docs.sprites.dev/api/dev-latest/exec/), [boxd](https://docs.boxd.sh/reference/python-sdk?ref=agent-foundation) und [kosa8](https://docs.kosa8.com/guides/cloud/).
