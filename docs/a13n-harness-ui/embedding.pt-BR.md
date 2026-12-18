---
title: Incorpore o aplicativo Harness UI
sidebarTitle: Aplicativo Python integrado
description: Use o aplicativo Python do Harness UI para criar interfaces personalizadas ou automações com configurações compartilhadas e threads em SQLite.
---

Use `HarnessUiApp` quando sua aplicação Python precisar das configurações YAML do Harness UI, de threads em SQLite, de anexos preparados antes do envio ou de controles de execução. Use o [Harness diretamente](../a13n-harness/hosting.md) se a aplicação gerencia sua própria configuração e persistência. Para execução gerenciada que outro worker pode retomar, use o [Service](../a13n-service/index.md).

Use [ACP](agent-client-protocol.md) para iniciar o Harness UI como subprocesso de um editor ou de uma aplicação escrita em outra linguagem.

## Abra o aplicativo, envie e aguarde

Instale `a13n-harness-ui` no ambiente Python da aplicação, conclua a [configuração](setup.md), execute `a13n-harness-ui config path` para localizar o `a13n-harness-ui.yaml` principal e salve `embedded_chat.py`:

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

Execute o primeiro turno e continue na mesma thread:

```bash
python embedded_chat.py --config /path/to/a13n-harness-ui.yaml "Reply with one short sentence."
python embedded_chat.py --config /path/to/a13n-harness-ui.yaml --thread THREAD_ID "Explain your previous answer."
```

Passe `data_root=Path(...)` a `load_harness_ui_settings(...)` para isolar o armazenamento. Passe `host_mode="webui"` a `open_harness_ui_app(...)` para ativar os recursos colaborativos do modo navegador sem iniciar um [servidor HTTP](http-api.md).

## Acompanhe recibos, orientações e ferramentas em segundo plano

`submit_thread()` retorna `RootRunReceipt(receipt_id, thread_id, submitted_at)`, um recibo local ao processo. Confira separadamente as três seções do resultado da operação: `execution`, `continuation` e `environment`.

| Tarefa                                                 | Método de `HarnessUiApp`                                                                                              |
| ------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------- |
| Consultar, aguardar, orientar ou cancelar uma execução | `get_root_operation`, `wait_root_operation`, `active_root_operation`, `steer_root_operation`, `cancel_root_operation` |
| Consultar ou cancelar execuções de ferramentas retidas | `tool_executions(thread_id, offset=0, limit=20)`, `cancel_tool_execution(thread_id, execution_id)`                    |
| Criar, listar ou ler threads                           | `create_thread` (`NewThreadDefaults`), `get_thread`, `list_threads`, `get_thread_transcript`                          |
| Alterar metadados ou configurações de uma thread       | `update_thread_metadata`, `update_thread_configuration`, `patch_thread_configuration`                                 |
| Controlar subagentes delegados                         | `query_child_executions`, `wait_child_executions`, `steer_child_execution`, `cancel_child_execution`                  |

Hosts confiáveis também podem persistir metadados de negócio e cabeçalhos de requisição por thread entre reinicializações, sem adicioná-los ao histórico da conversa:

```python
from a13n_harness_ui.external_context import ExternalContext

await app.set_thread_external_context(
    thread_id=thread_id,
    context=ExternalContext(metadata={"tenant": "acme"}, headers={"x-trace-id": "trace-123"}),
)
```

## Responda a todas as pendências

Quando uma operação for suspensa (`status == "suspended"`), responda em conjunto a todas as perguntas, aprovações e chamadas de ferramentas externas pendentes:

1. Chame `await app.thread_decisions(thread_id=...)` e leia `expected_continuation_id`.
2. Monte um `DecisionResponseBatch` (`a13n_harness_ui.surfaces`) com `QuestionResponse`, `ApprovalDecision` ou `ExternalToolResult` para cada item pendente. Aprovações omitidas são negadas e chamadas externas omitidas falham.
3. Envie com `await app.respond_decisions(thread_id=..., response=...)` (ou pela interface de nível mais baixo, `respond_thread()`) e aguarde o resultado usando o recibo retornado.

Para formulários MCP embutidos e confirmações de URL durante uma execução ativa, abra o aplicativo com `mcp_input_enabled=True`, consulte `mcp_input_requests(thread_id)` periodicamente (ou acompanhe `ThreadWatch.snapshot.mcp_inputs`) e envie `McpInputResponse` (`accept`, `decline` ou `cancel`) a `respond_mcp_input(thread_id, request_id, response)`. Gerencie sessões MCP retidas com `mcp_status(thread_id)` e `close_mcp_integration(thread_id, server_id)` (consulte [MCP](mcp.md#connection-lifetime-and-protocol)).

## Prepare anexos, acompanhe eventos em tempo real e registre integrações

Prepare os anexos em uma thread (até 8 arquivos, 10 MiB por arquivo e 20 MiB no total) e passe seus IDs no envio:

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

Para atualizar a interface em tempo real sem condições de corrida, use `async with app.watch_thread(root_thread_id=...) as watch:`. O aplicativo começa a acompanhar a thread antes de gerar `watch.snapshot`. Assim, você pode consumir `watch.events` sem perder transições. `live_events` e `summary_events` aceitam reconexão por cursor.

Passe `HarnessUiIntegrations` a `open_harness_ui_app(..., integrations=...)` para registrar [Conectores](connectors.md#develop-a-trusted-connector), capacidades do host, provedores de ambientes e [Plugins](extensions-and-mcp.md) confiáveis. Consulte [Rastreamento](observation.md) para integrar OpenTelemetry. Para testes isolados, use `data_root` temporário, desative `pricing_auto_update` e defina `A13N_OFFICIAL_MODELS_AUTO_UPDATE=0`.

## Desenvolva um provedor de modelos OAuth

Coloque `AcmeProvider` em `acme_provider.py`. Este exemplo executável do SDK usa uma concessão simulada e um modelo determinístico para exercitar a configuração e a escolha de modelo do Harness UI sem um serviço externo. Substitua os métodos de dispositivo e renovação por requisições OAuth via `ctx.http_client`. Retorne seu modelo nativo do Pydantic AI em `build_model`. Para autenticação Bearer, use `ctx.bearer_auth()` com o cliente fornecido.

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

Escolha um método de registro. Para distribuir o plugin, adicione a entrada abaixo ao `pyproject.toml` do pacote, instale-o junto com o Harness UI e reinicie os aplicativos que estiverem abertos:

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

Em aplicativos que incorporam o Harness UI, registre a mesma classe diretamente:

```python
from a13n_harness_ui.app import HarnessUiIntegrations, open_harness_ui_app
from a13n_harness_ui.settings import HarnessUiSettings
from acme_provider import AcmeProvider

app_context = open_harness_ui_app(
    HarnessUiSettings(),
    integrations=HarnessUiIntegrations(model_providers=(AcmeProvider(),)),
)
```

Nos dois casos, o Acme Cloud fica disponível na configuração inicial e em **Configurações → Modelos**. O código Python do plugin roda como código confiável no processo do Harness UI. Mantenha importação, construção e declaração livres de E/S. Use `configuration_model` para opções sem segredos. Para callbacks no navegador ou colados manualmente, declare `LoopbackCallbackSpec` e monte a URL de autorização com o redirecionamento, o PKCE e o estado fornecidos.
