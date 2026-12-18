---
title: Plugins e extensões
description: Estenda o Harness com plugins de middleware, fábricas descobertas por pontos de entrada, extensões de ambiente e provedores de sandbox personalizados.
---

Escolha o ponto de extensão de acordo com a camada que você quer personalizar:

| Objetivo                                                                      | Ponto de extensão               | Como conectar                                            |
| ----------------------------------------------------------------------------- | ------------------------------- | -------------------------------------------------------- |
| Envolver toda a execução para auditoria, métricas ou hooks de entrada e saída | Plugin de middleware do Harness | `build(plugins=...)` ou uma fábrica de plugin habilitada |
| Adicionar ferramentas, instruções ou hooks no loop do agente                  | [Capacidade](capabilities.md)   | `AgentSpec` ou `build(capabilities=...)`                 |
| Preparar um ambiente no primeiro uso                                          | `EnvironmentSource`             | `run(environment=...)` ou `EnvironmentMount`             |
| Configurar e liberar recursos entre montagens                                 | `EnvironmentRunExtension`       | `create_environment_runtime(extensions=...)`             |
| Empacotar um backend de sandbox personalizado                                 | Plugin de provedor              | Ponto de entrada Python e tipo de provedor               |

## Middleware do Harness

Crie uma subclasse de `AbstractHarnessPlugin` e sobrescreva `wrap_run()` para observar ou transformar a execução:

```python title="plugin_demo.py"
import asyncio
from typing import Any

from pydantic_ai.models.function import FunctionModel

from a13n_harness import AbstractHarnessPlugin, AgentSpec, HarnessBuilder, HarnessRunResult
from a13n_harness.events import HarnessExtensionEvent
from a13n_harness.plugins import PluginRunExchange, PluginRunNext


class AuditPlugin(AbstractHarnessPlugin):
    def __init__(self, plugin_id: str) -> None:
        self._plugin_id = plugin_id

    @property
    def plugin_id(self) -> str:
        return self._plugin_id

    async def wrap_run(
        self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]
    ) -> HarnessRunResult[Any]:
        await exchange.context.events.emit(
            HarnessExtensionEvent(kind="diagnostic", payload={"phase": "before"})
        )
        result = await call_next(exchange)
        await exchange.context.events.emit(
            HarnessExtensionEvent(kind="diagnostic", payload={"phase": "after"})
        )
        return result


async def respond(messages, info):
    del messages, info
    yield "Plugin example completed."


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
        plugins=(AuditPlugin("audit-primary"),),
    )
    result = await executable.run("Run the example.")
    print(result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

### Ciclo de vida dos plugins

Plugins são construídos com configuração imutável para que a mesma instância atenda a execuções concorrentes com segurança. Um plugin também pode fornecer capacidades com `get_capabilities()`. O Harness as combina com as capacidades de `AgentSpec` e do construtor.

## Publique uma fábrica de plugins

Para que Hosts como o Service e o Harness UI descubram um plugin, registre uma subclasse de `HarnessPluginFactory`, sem argumentos, no grupo de pontos de entrada `a13n_harness.plugins` em `pyproject.toml`:

```toml
[project.entry-points."a13n_harness.plugins"]
"acme.audit" = "acme_plugins:AuditPluginFactory"
```

Após instalar o pacote, selecione a chave da fábrica na configuração do Host, por exemplo em `plugins.keys` no Service ou em um [recurso de plugin do Harness UI](../a13n-harness-ui/extensions-and-mcp.md). Se integrar o Harness diretamente, use um catálogo explícito:

```python
from a13n_harness.plugin_factories import (
    HarnessPluginFactoryContext,
    build_harness_plugin_factory_catalog,
)

key = "acme.audit"
catalog = build_harness_plugin_factory_catalog(plugin_keys=(key,))
accepted = catalog.validate_configuration(key, {"mode": "metadata"})
source = catalog.plugin_source(
    HarnessPluginFactoryContext(
        plugin_key=key, plugin_id="audit-primary", configuration=accepted, extensions={}
    )
)
```

Passe `plugins=(source,)` ao construir `AgentDefinition` ou ao chamar `HarnessBuilder.build()` com um `AgentSpec`. Cada construção cria um novo plugin a partir da fonte. Ao migrar do antigo arquivo de plugins do construtor ou das configurações de ambiente, leia as configurações na aplicação e construa explicitamente as mesmas fontes.

## Plugins de provedor

Backends personalizados de ambiente implementam o contrato de `EnvironmentProvider` e usam pontos de entrada Python para serem descobertos e configurados da mesma forma pelos Hosts. Veja [Catálogo e plugins de provedores](../environments/provider-plugins.md) para o contrato de empacotamento e exemplos.
