---
title: Plugins y extensiones
description: Amplía Harness con plugins de middleware de ejecución, proveedores de entornos empaquetados y puntos de extensión de ciclo de vida detectados mediante puntos de entrada Python o directorios de ejecución.
---

Elige el punto de extensión que corresponda a la capa que quieres personalizar:

| Objetivo                                                                               | Punto de extensión              | Cómo incorporarlo                                        |
| -------------------------------------------------------------------------------------- | ------------------------------- | -------------------------------------------------------- |
| Envolver una ejecución completa para auditoría, métricas o control de entrada y salida | Plugin de middleware de Harness | `build(plugins=...)` o una fábrica de plugins habilitada |
| Añadir herramientas, instrucciones o puntos de extensión al bucle del agente           | [Capacidad](capabilities.md)    | `AgentSpec` o `build(capabilities=...)`                  |
| Preparar un destino de entorno la primera vez que se usa                               | `EnvironmentSource`             | `run(environment=...)` o `EnvironmentMount`              |
| Preparar y desmontar recursos de varios montajes                                       | `EnvironmentRunExtension`       | `create_environment_runtime(extensions=...)`             |
| Empaquetar un backend de sandbox propio                                                | Plugin de proveedor             | Punto de entrada de Python y tipo de proveedor           |

## Middleware de Harness

Crea una subclase de `AbstractHarnessPlugin` y sobrescribe `wrap_run()` para observar o transformar una ejecución:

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

### Ciclo de vida de los plugins

Los plugins se construyen con configuración inmutable para que una sola instancia pueda atender ejecuciones concurrentes con seguridad. También pueden aportar capacidades mediante `get_capabilities()`. Harness las compone con las de `AgentSpec` y las del constructor.

## Publicar una fábrica de plugins

Para que los hosts (como Service o Harness UI) detecten un plugin, registra una subclase de `HarnessPluginFactory` sin argumentos en el grupo de puntos de entrada `a13n_harness.plugins` de `pyproject.toml`:

```toml
[project.entry-points."a13n_harness.plugins"]
"acme.audit" = "acme_plugins:AuditPluginFactory"
```

Después de instalar el paquete, selecciona la clave de la fábrica en la configuración del host, por ejemplo en `plugins.keys` de Service o en un [recurso de plugin de Harness UI](../a13n-harness-ui/extensions-and-mcp.md). Si integras Harness directamente, usa un catálogo explícito:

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

Pasa `plugins=(source,)` al construir `AgentDefinition` o al llamar a `HarnessBuilder.build()` con un `AgentSpec`. Cada compilación crea un plugin nuevo a partir del origen. Si migras desde el archivo de plugins del constructor o desde los ajustes de entorno anteriores, lee la configuración en tu aplicación y construye explícitamente los mismos orígenes.

## Plugins de proveedores

Los backends de entorno personalizados implementan el contrato `EnvironmentProvider` y se publican mediante puntos de entrada de Python, de modo que los hosts puedan detectarlos y configurarlos de manera uniforme. Consulta [Catálogo de proveedores y plugins](../environments/provider-plugins.md) para ver el contrato de empaquetado y los ejemplos.
