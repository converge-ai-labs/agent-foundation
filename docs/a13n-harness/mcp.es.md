---
title: Herramientas MCP
description: Conecta servidores Model Context Protocol (MCP) a agentes de Harness, reutiliza clientes FastMCP del anfitrión e inyecta encabezados de identidad por ejecución con ContextualMCP.
---

Conecta el agente a herramientas externas con una capacidad MCP:

| Si necesitas…                                                                         | Capacidad o función auxiliar                              |
| ------------------------------------------------------------------------------------- | --------------------------------------------------------- |
| Una URL fija, un comando por stdio, un servidor en el mismo proceso o un `MCPToolset` | `pydantic_ai.capabilities.MCP`                            |
| Un servidor HTTP(S) con encabezados de identidad o metadatos por ejecución            | `a13n_harness.mcp.ContextualMCP`                          |
| Reintentos de inicio limitados o servidores opcionales (`on_error="skip"`)            | `a13n_harness.mcp.MCPServer`                              |
| Configuración YAML lista para usar en el espacio de trabajo interactivo               | [Servidores MCP de Harness UI](../a13n-harness-ui/mcp.md) |

## Reutilizar un cliente FastMCP del anfitrión

Mantén un `Client` abierto dentro de su gestor de contexto durante varias ejecuciones. Pasa a cada ejecución una proyección nueva de `MCPToolset` mediante `RunBindings`:

```python title="mcp_demo.py"
import asyncio
from fastmcp import Client, FastMCP
from pydantic_ai.capabilities import MCP
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings

server = FastMCP("calculator")


@server.tool
def add(a: int, b: int) -> int:
    return a + b


async def respond(messages, info: AgentInfo):
    if isinstance(messages[-1], ModelRequest):
        for part in messages[-1].parts:
            if isinstance(part, ToolReturnPart):
                yield f"Result: {part.content}"
                return
    yield {0: DeltaToolCall(name=info.function_tools[0].name, json_args='{"a": 3, "b": 5}')}


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=FunctionModel(stream_function=respond)
    )
    async with Client(server, mode="auto") as client:
        for prompt in ("Add 3 and 5", "Add them again"):
            projection = MCPToolset(client, id="calculator")
            bindings = RunBindings.embedded(capabilities=(MCP(id="calculator", local=projection),))
            result = await executable.run(prompt, bindings=bindings)
            print(result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

Limita cada cliente compartido a una identidad y un conjunto de encabezados. Los puntos de control guardan el historial de la conversación. Proporciona las conexiones MCP activas en cada ejecución.

## Configuración declarativa de `MCP` y modos de ejecución

Declara un servidor con URL fija en `AgentSpec` o pasa `MCP(...)` a `HarnessBuilder().build(..., capabilities=...)`:

```python
from a13n_harness import AgentSpec

agent_spec = AgentSpec.from_dict({
    "capabilities": [{
        "MCP": {
            "url": "https://mcp.example.com/mcp",
            "id": "knowledge",
            "local": True,
            "native": False,
            "allowed_tools": ["search"],
        }
    }]
})
```

| Modo                 | Opciones                   | Comportamiento                                                                             |
| -------------------- | -------------------------- | ------------------------------------------------------------------------------------------ |
| Local predeterminado | `native=False, local=None` | Harness ejecuta las llamadas MCP localmente por HTTP o stdio.                              |
| Solo local           | `native=False, local=True` | Exige la ejecución local, necesaria para aplicar `allowed_hosts`.                          |
| Automático           | `native=True, local=None`  | Prefiere el soporte MCP nativo del proveedor y recurre a la ejecución local si hace falta. |
| Solo nativo          | `native=True, local=False` | Exige que el proveedor del modelo ejecute el servidor MCP remoto.                          |

## Inyectar encabezados por ejecución con `ContextualMCP`

Usa `ContextualMCP` si un servidor HTTP(S) necesita encabezados derivados de `AgentContext` o de `AgentIdentityRef` de la ejecución activa:

```python
from a13n_harness.mcp import (
    ContextualMCP,
    MCPContextHeaderBinding,
    MCPContextHeaders,
    MCPContextHeadersConfig,
)

mcp = ContextualMCP(
    "https://mcp.example.com/mcp",
    id="knowledge",
    native=False,
    local=True,
    headers={"X-Application": "support"},
    headers_factory=MCPContextHeaders(
        MCPContextHeadersConfig(
            headers={
                "X-Run-ID": MCPContextHeaderBinding("context.run_id"),
                "X-Thread-ID": MCPContextHeaderBinding("context.thread_id"),
                "X-User-ID": MCPContextHeaderBinding("identity.user_id"),
                "X-Request-Context": MCPContextHeaderBinding(
                    "context.metadata.request_context", required=False
                ),
            }
        )
    ),
)
```

Se admiten estos selectores declarativos: `identity.issuer`, `identity.subject`, `identity.<claim>`, `instance.agent_instance_id`, `instance.parent_agent_instance_id`, `instance.delegation_id`, `instance.actor`, `context.run_id`, `context.thread_id` y `context.metadata.<top-level-key>`. Los demás tipos de valores se serializan como JSON compacto con claves ordenadas.

Si necesitas lógica propia, como consultar de forma asíncrona el inquilino o un token de corta duración, pasa a `headers_factory=` una función síncrona o asíncrona con firma `(context: AgentContext) -> Mapping[str, str]`.

Para anunciar directorios del proceso de Harness, pasa a `roots=` una lista de URI `file://` o un manejador de Roots de FastMCP. El valor predeterminado `None` deja Roots deshabilitado. Esta opción se aplica al cliente MCP local; los servidores de MCP nativo del proveedor no reciben esas rutas.

## Aislar fallos de arranque y manejar catálogos grandes

- **Servidores opcionales y reintentos de inicio:** encapsula la inicialización con `MCPServer(id=..., prepare=..., on_error="skip")` y `InitializationRetryClient`. Los fallos transitorios de inicio se reintentan hasta tres veces con esperas de 1 y 2 segundos. Con `skip` se omite en esa ejecución el servidor que ha fallado, y las demás herramientas siguen disponibles. Configura `defer_loading=True` en `MCPServer` para que el modelo pueda cargar bajo demanda las herramientas del servidor mediante `load_capability`.
- **Búsqueda de herramientas:** si un servidor tiene muchas herramientas, usa la instancia local de `MCP` o `ContextualMCP` directamente como [origen de ToolSearchGroup](tool-search.md#group-a-run-bound-mcp-capability) (`native=False, local=True`). Así los esquemas se cargan bajo demanda y se conservan los encabezados de cada ejecución.

## Prioridad de las instrucciones del servidor

Llama a `.with_authority("operator")`, `.with_authority("user")` o `.with_authority("none")` en una capacidad `MCP`, `ContextualMCP` o `MCPServer` antes de agregarla al agente. Por ejemplo, usa `MCP(...).with_authority("none")` para pasar el texto de inicialización de un servidor como datos de referencia.

| Nivel de autoridad          | Cómo recibe el modelo las instrucciones del servidor                                                                           |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `operator` (predeterminado) | Instrucciones de sistema para conexiones directas; datos del resultado de descubrimiento para grupos diferidos de Tool Search. |
| `user`                      | Contexto de usuario, de menor prioridad que las instrucciones de sistema.                                                      |
| `none`                      | Datos de referencia sin autoridad para dar instrucciones.                                                                      |

Con `user` o `none`, el modelo lee el catálogo de herramientas como datos y las invoca mediante una pasarela local de definiciones (Definition Gate). La herramienta de destino conserva su identidad y sus permisos. El MCP nativo del proveedor, los grupos explícitos de Proxy Tool Search y las sesiones Live requieren `operator`. Cada llamada exitosa a través de la pasarela consume dos unidades de `tool_calls_limit`. Al aprobarla no se pueden cambiar los argumentos originales.
