---
title: Die Harness-UI-App einbetten
sidebarTitle: Python-App einbetten
description: Steuere die Harness-UI-App aus Python, um eigene Oberflächen oder Automatisierung mit gemeinsamer Konfiguration und SQLite-Threads zu bauen.
---

Verwende `HarnessUiApp`, wenn deine Python-Anwendung die YAML-Konfiguration, SQLite-Threads, bereitgestellte Anhänge und Run-Steuerung von Harness UI braucht. Wenn deine Anwendung Konfiguration und Speicher selbst verwaltet, nutze [Harness direkt](../a13n-harness/hosting.md). Für verwaltete Ausführung, die andere Worker wieder aufnehmen können, nutze [Service](../a13n-service/index.md).

Mit [ACP](agent-client-protocol.md) kannst du Harness UI als Unterprozess aus einem Editor oder aus einer Anwendung in einer anderen Sprache starten.

## Öffnen, Eingabe senden und warten

Installiere `a13n-harness-ui` in der Python-Umgebung deiner Anwendung, schließe die [Einrichtung](setup.md) ab, ermittle mit `a13n-harness-ui config path` den Pfad der Hauptdatei `a13n-harness-ui.yaml` und speichere `embedded_chat.py`:

```python title="embedded_chat.py"
import argparse
import asyncio
from pathlib import Path

from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.settings_loader import load_harness_ui_settings


async def run_once(configuration_file: Path, prompt: str, thread_id: str | None):
    source = await load_harness_ui_settings(configuration_file)
    if source.candidate_error is not None:
        raise source.candidate_error

    async with open_harness_ui_app(
        source.settings,
        configuration_path=source.path,
    ) as app:
        if thread_id is None:
            thread = await app.create_thread(title="Embedded conversation")
            thread_id = thread.thread_id
        else:
            await app.get_thread(thread_id)

        print(f"Thread: {thread_id}")
        receipt = await app.submit_thread(thread_id=thread_id, prompt=prompt)
        operation = await app.wait_root_operation(receipt.receipt_id)
        print(operation.model_dump_json(indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--thread")
    parser.add_argument("prompt")
    args = parser.parse_args()
    asyncio.run(run_once(args.config, args.prompt, args.thread))
```

Führe einen ersten Gesprächsschritt aus und setze ihn im selben Thread fort:

```bash
python embedded_chat.py --config /path/to/a13n-harness-ui.yaml "Reply with one short sentence."
python embedded_chat.py --config /path/to/a13n-harness-ui.yaml --thread THREAD_ID "Explain your previous answer."
```

Übergib `data_root=Path(...)` an `load_harness_ui_settings(...)`, um den Speicher zu isolieren. Übergib `host_mode="webui"` an `open_harness_ui_app(...)`, wenn du die Zusammenarbeit im Browsermodus ohne eigenen [HTTP-Listener](http-api.md) aktivieren willst.

## Receipts, Steering und weiterlaufende Tools verfolgen

`submit_thread()` gibt ein prozesslokales `RootRunReceipt(receipt_id, thread_id, submitted_at)` zurück. Prüfe die drei Teile des Operationsergebnisses (`execution`, `continuation` und `environment`) getrennt:

| Aufgabe                                                       | Methode von `HarnessUiApp`                                                                                            |
| ------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Run prüfen, darauf warten, per Steering lenken oder abbrechen | `get_root_operation`, `wait_root_operation`, `active_root_operation`, `steer_root_operation`, `cancel_root_operation` |
| Weiterlaufende Tools prüfen oder abbrechen                    | `tool_executions(thread_id, offset=0, limit=20)`, `cancel_tool_execution(thread_id, execution_id)`                    |
| Threads anlegen, auflisten oder lesen                         | `create_thread` (`NewThreadDefaults`), `get_thread`, `list_threads`, `get_thread_transcript`                          |
| Thread-Metadaten oder Auswahl bearbeiten                      | `update_thread_metadata`, `update_thread_configuration`, `patch_thread_configuration`                                 |
| Delegierte Sub-Agents steuern                                 | `query_child_executions`, `wait_child_executions`, `steer_child_execution`, `cancel_child_execution`                  |

Vertrauenswürdige Host-Anwendungen können zudem fachliche Metadaten und Anfrage-Header pro Thread über Neustarts hinweg speichern, getrennt vom Gesprächsverlauf:

```python
from a13n_harness_ui.external_context import ExternalContext

await app.set_thread_external_context(
    thread_id=thread_id,
    context=ExternalContext(metadata={"tenant": "acme"}, headers={"x-trace-id": "trace-123"}),
)
```

## Alle offenen Entscheidungen zusammen beantworten

Wenn ein Vorgang pausiert (`status == "suspended"`), beantworte alle offenen Fragen, Freigaben und externen Tool-Aufrufe gemeinsam:

1. Rufe `await app.thread_decisions(thread_id=...)` auf und lies `expected_continuation_id`.
2. Erstelle ein `DecisionResponseBatch` (`a13n_harness_ui.surfaces`) mit `QuestionResponse`, `ApprovalDecision` oder `ExternalToolResult` für jeden offenen Eintrag. Ausgelassene Freigaben werden verweigert, ausgelassene externe Aufrufe schlagen fehl.
3. Sende die Antworten per `await app.respond_decisions(thread_id=..., response=...)` oder direkter per `respond_thread()` und warte anhand des zurückgegebenen Receipts auf das Ergebnis.

Für Inline-MCP-Formulare und URL-Bestätigungen während eines aktiven Runs öffnest du die App mit `mcp_input_enabled=True`. Frage `mcp_input_requests(thread_id)` wiederholt ab oder beobachte `ThreadWatch.snapshot.mcp_inputs`. Übergib `McpInputResponse` (`accept`, `decline` oder `cancel`) an `respond_mcp_input(thread_id, request_id, response)`. Weitergeführte MCP-Sitzungen verwaltest du mit `mcp_status(thread_id)` und `close_mcp_integration(thread_id, server_id)` (siehe [MCP](mcp.md#connection-lifetime-and-protocol)).

## Anhänge bereitstellen, Live-Streams verfolgen und Integrationen registrieren

Stelle Uploads für einen Thread bereit (bis zu acht Dateien, je 10 MiB, insgesamt 20 MiB) und verweise beim Senden auf ihre IDs:

```python
from a13n_harness_ui.thread_files import AttachmentUpload

attachment = await app.stage_thread_attachment(
    thread_id=thread_id,
    upload=AttachmentUpload(
        name="notes.txt",
        data=b"The release needs a setup guide and a smoke test.",
        media_type="text/plain",
    ),
)
receipt = await app.submit_thread(
    thread_id=thread_id,
    prompt="Summarize the attached notes.",
    attachment_ids=(attachment.attachment_id,),
)
```

Für Live-Updates ohne Race Condition nutze `async with app.watch_thread(root_thread_id=...) as watch:`. Der Aufruf abonniert Ereignisse, bevor er `watch.snapshot` erfasst. So kannst du `watch.events` lesen, ohne Übergänge zu verpassen. `live_events` und `summary_events` unterstützen das Fortsetzen per Cursor nach einer erneuten Verbindung.

Übergib `HarnessUiIntegrations` an `open_harness_ui_app(..., integrations=...)`, um vertrauenswürdige [Connectors](connectors.md#develop-a-trusted-connector), Host-Capabilities, Anbieter für Ausführungsumgebungen und [Plugins](extensions-and-mcp.md) zu registrieren. Für die OpenTelemetry-Integration siehe [Tracing](observation.md). Für isolierte Tests nutze ein temporäres `data_root`, deaktiviere `pricing_auto_update` und setze `A13N_OFFICIAL_MODELS_AUTO_UPDATE=0`.

## Einen OAuth-Modellanbieter entwickeln

Lege `AcmeProvider` in `acme_provider.py` ab. Das ausführbare SDK-Beispiel nutzt einen simulierten Grant und ein deterministisches Model. Es prüft die Einrichtung und Model-Auswahl von Harness UI ohne einen vorgelagerten Dienst. Ersetze die Methoden für Geräteanmeldung und Aktualisierung durch deine OAuth-Anfragen über `ctx.http_client` und gib aus `build_model` dein natives Pydantic-AI-Model zurück. Nutze `ctx.bearer_auth()` zusammen mit dem bereitgestellten Client für Bearer-Authentifizierung.

```python
from a13n_harness_ui.model_providers import (
    AuthorizedAccount, BuildModelContext, DeviceChallenge,
    ModelProviderDeclaration, ModelProviderPlugin, OAuthContext, PluginModelSuggestion,
)
from pydantic_ai.models.test import TestModel


class AcmeProvider(ModelProviderPlugin):
    def declaration(self) -> ModelProviderDeclaration:
        return ModelProviderDeclaration(
            provider_key="acme-cloud",
            display_name="Acme Cloud",
            login_methods=("device",),
            allowed_origins=("https://models.acme.example",),
            models=(PluginModelSuggestion(model_id="demo", label="Acme Demo"),),
            default_model="demo",
        )

    async def start_device_login(self, ctx: OAuthContext) -> DeviceChallenge:
        return DeviceChallenge(
            verification_url="https://models.acme.example/activate",
            user_code="DEMO-1234", expires_in=60, poll_interval=2, state={},
        )

    async def poll_device_login(
        self, ctx: OAuthContext, challenge: DeviceChallenge
    ) -> AuthorizedAccount | None:
        return AuthorizedAccount(
            upstream_account_id="demo-user", credentials={"access_token": "demo-token"}
        )

    async def refresh_credentials(
        self, ctx: OAuthContext, current: AuthorizedAccount
    ) -> AuthorizedAccount:
        return current

    def build_model(self, ctx: BuildModelContext) -> TestModel:
        return TestModel(custom_output_text="Hello from Acme")
```

Wähle einen Registrierungsweg. Um das Plugin zu verteilen, füge diesen Eintrag zur `pyproject.toml` des Plugin-Pakets hinzu, installiere es neben Harness UI und starte offene Apps neu:

```toml
[project.entry-points."a13n_harness_ui.model_providers"]
acme-cloud = "acme_provider:AcmeProvider"
```

```bash
uv tool install a13n-harness-ui --with acme-provider
a13n-harness-ui extensions
a13n-harness-ui login acme-cloud
a13n-harness-ui auth status acme-cloud
```

Bei eingebetteten Apps registrierst du dieselbe Klasse direkt:

```python
from a13n_harness_ui.app import HarnessUiIntegrations, open_harness_ui_app
from a13n_harness_ui.settings import HarnessUiSettings
from acme_provider import AcmeProvider

app_context = open_harness_ui_app(
    HarnessUiSettings(),
    integrations=HarnessUiIntegrations(model_providers=(AcmeProvider(),)),
)
```

Bei beiden Wegen erscheint Acme Cloud im Setup und unter **Settings → Models**. Das Plugin läuft als vertrauenswürdiger Python-Code im Harness-UI-Prozess. Halte Import, Konstruktion und Deklaration frei von I/O. Verwende `configuration_model` für nicht geheime Einstellungen. Für Browser-Callbacks oder eingefügte Callback-URLs deklariere `LoopbackCallbackSpec` und baue die Autorisierungs-URL mit dem bereitgestellten Redirect, PKCE und State.
