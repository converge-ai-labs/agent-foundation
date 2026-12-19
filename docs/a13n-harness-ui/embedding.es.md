---
title: Integrar la aplicación de Harness UI
sidebarTitle: Integrar la aplicación Python
description: Importa y controla la aplicación Python de Harness UI para crear interfaces a medida y scripts de automatización con configuraciones compartidas e Hilos en SQLite.
---

Usa `HarnessUiApp` si tu aplicación Python necesita la configuración YAML de Harness UI, Hilos en SQLite, preparación de adjuntos y controles de Ejecución. Usa [Harness directamente](../a13n-harness/hosting.md) si tu aplicación gestiona su propia configuración y almacenamiento, o [Service](../a13n-service/index.md) si necesitas ejecución gestionada con recuperación por otros workers.

Usa [ACP](agent-client-protocol.md) para iniciar Harness UI como subproceso desde un editor o una aplicación escrita en otro lenguaje.

## Abrir, enviar y esperar

Instala `a13n-harness-ui` en el entorno Python de tu aplicación, completa la [configuración](setup.md), ejecuta `a13n-harness-ui config path` para localizar el archivo raíz `a13n-harness-ui.yaml` y guarda `embedded_chat.py`:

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

Ejecuta un primer turno y continúa en el mismo Hilo:

```bash
python embedded_chat.py --config /path/to/a13n-harness-ui.yaml "Reply with one short sentence."
python embedded_chat.py --config /path/to/a13n-harness-ui.yaml --thread THREAD_ID "Explain your previous answer."
```

Pasa `data_root=Path(...)` a `load_harness_ui_settings(...)` para separar el almacenamiento. Pasa `host_mode="webui"` a `open_harness_ui_app(...)` para habilitar la colaboración en modo navegador sin abrir un [servidor HTTP](http-api.md).

## Consultar acuses, orientar Ejecuciones y gestionar herramientas en curso

`submit_thread()` devuelve un `RootRunReceipt(receipt_id, thread_id, submitted_at)` local al proceso. Inspecciona por separado las tres secciones del resultado: `execution`, `continuation` y `environment`.

| Tarea                                                    | Método de `HarnessUiApp`                                                                                              |
| -------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Inspeccionar, esperar, orientar o cancelar una Ejecución | `get_root_operation`, `wait_root_operation`, `active_root_operation`, `steer_root_operation`, `cancel_root_operation` |
| Inspeccionar o cancelar herramientas que siguen en curso | `tool_executions(thread_id, offset=0, limit=20)`, `cancel_tool_execution(thread_id, execution_id)`                    |
| Crear, enumerar o leer Hilos                             | `create_thread` (`NewThreadDefaults`), `get_thread`, `list_threads`, `get_thread_transcript`                          |
| Editar metadatos o selecciones de un Hilo                | `update_thread_metadata`, `update_thread_configuration`, `patch_thread_configuration`                                 |
| Controlar los subagentes delegados                       | `query_child_executions`, `wait_child_executions`, `steer_child_execution`, `cancel_child_execution`                  |

Las aplicaciones anfitrionas de confianza también pueden guardar metadatos de negocio y encabezados de solicitud por Hilo entre reinicios. Esos datos se guardan por separado del historial:

```python
from a13n_harness_ui.external_context import ExternalContext

await app.set_thread_external_context(
    thread_id=thread_id,
    context=ExternalContext(metadata={"tenant": "acme"}, headers={"x-trace-id": "trace-123"}),
)
```

## Resolver todas las decisiones pendientes

Cuando una operación se suspende (`status == "suspended"`), responde en bloque a todas las preguntas, aprobaciones y llamadas a herramientas externas pendientes:

1. Llama a `await app.thread_decisions(thread_id=...)` y lee `expected_continuation_id`.
2. Crea un `DecisionResponseBatch` (`a13n_harness_ui.surfaces`) con una respuesta `QuestionResponse`, `ApprovalDecision` o `ExternalToolResult` por cada elemento pendiente. Las aprobaciones omitidas se deniegan y las llamadas externas omitidas fallan.
3. Envía `await app.respond_decisions(thread_id=..., response=...)` (o usa `respond_thread()` como alternativa de nivel más bajo) y espera el resultado mediante el acuse devuelto.

Para mostrar formularios MCP y confirmaciones de URL durante una Ejecución, abre la aplicación con `mcp_input_enabled=True`, consulta `mcp_input_requests(thread_id)` periódicamente (o suscríbete a `ThreadWatch.snapshot.mcp_inputs`) y pasa la respuesta `McpInputResponse` (`accept`, `decline` o `cancel`) a `respond_mcp_input(thread_id, request_id, response)`. Gestiona las sesiones MCP que permanecen abiertas con `mcp_status(thread_id)` y `close_mcp_integration(thread_id, server_id)` (consulta [MCP](mcp.md#connection-lifetime-and-protocol)).

## Preparar adjuntos, seguir eventos en vivo y registrar integraciones

Prepara los archivos en un Hilo (hasta 8 archivos de 10 MiB cada uno y 20 MiB en total) e indica sus IDs en el envío:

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

Para actualizar una interfaz en vivo sin perder eventos por una condición de carrera, abre `async with app.watch_thread(root_thread_id=...) as watch:`. La suscripción comienza antes de capturar `watch.snapshot`, de modo que puedes consumir `watch.events` sin saltos. `live_events` y `summary_events` permiten reconectar con un cursor.

Pasa `HarnessUiIntegrations` a `open_harness_ui_app(..., integrations=...)` para registrar [Conectores](connectors.md#develop-a-trusted-connector) de confianza, capacidades del anfitrión, proveedores de Entornos y [plugins](extensions-and-mcp.md). Consulta [Trazas](observation.md) para integrar OpenTelemetry. Para pruebas aisladas, usa un `data_root` temporal, desactiva `pricing_auto_update` y define `A13N_OFFICIAL_MODELS_AUTO_UPDATE=0`.

## Desarrollar un proveedor de modelos con OAuth

Guarda `AcmeProvider` en `acme_provider.py`. Este ejemplo ejecutable del SDK usa una concesión de prueba y un modelo determinista. Puedes probar la configuración y la selección de modelos de Harness UI sin un servicio externo. Reemplaza los métodos de autorización del dispositivo y renovación por tus solicitudes OAuth mediante `ctx.http_client`. Devuelve el modelo nativo de Pydantic AI desde `build_model`. Usa `ctx.bearer_auth()` con el cliente suministrado para la autenticación Bearer.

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

Elige una vía de registro. Para distribuir el plugin, agrega esta entrada al `pyproject.toml` del paquete, instálalo junto a Harness UI y reinicia las aplicaciones abiertas:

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

En aplicaciones que integran Harness UI, registra la misma clase directamente:

```python
from a13n_harness_ui.app import HarnessUiIntegrations, open_harness_ui_app
from a13n_harness_ui.settings import HarnessUiSettings
from acme_provider import AcmeProvider

app_context = open_harness_ui_app(
    HarnessUiSettings(),
    integrations=HarnessUiIntegrations(model_providers=(AcmeProvider(),)),
)
```

Ambas vías muestran Acme Cloud en el asistente de configuración y en **Settings → Models**. El plugin se ejecuta como código Python de confianza en el proceso de Harness UI. Mantén la importación, la construcción y la declaración libres de operaciones de E/S. Usa `configuration_model` para ajustes que no sean secretos. Para usar devoluciones de llamada en el navegador o pegadas a mano, declara `LoopbackCallbackSpec` y construye la URL de autorización con la redirección, el PKCE y el estado proporcionados.
