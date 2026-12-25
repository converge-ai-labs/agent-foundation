---
title: MCP-Tools
description: Verbinde Harness-Agenten mit Servern für das Model Context Protocol (MCP), nutze vom Host verwaltete FastMCP-Clients mehrfach und füge mit ContextualMCP pro Run Identitäts-Header ein.
---

Über eine MCP-Capability bindest du externe Tools an einen Agenten an:

| Anforderung                                                                   | Capability oder Hilfsmittel                           |
| ----------------------------------------------------------------------------- | ----------------------------------------------------- |
| Feste URL, stdio-Befehl, Server im selben Prozess oder `MCPToolset`           | `pydantic_ai.capabilities.MCP`                        |
| HTTP(S)-Server, der pro Run Header mit Identitäts- oder Metadaten benötigt    | `a13n_harness.mcp.ContextualMCP`                      |
| Begrenzte Anzahl von Startversuchen oder optionale Server (`on_error="skip"`) | `a13n_harness.mcp.MCPServer`                          |
| Fertige YAML-Konfiguration für den Playground                                 | [MCP-Server in Harness UI](../a13n-harness-ui/mcp.md) |

## Vom Host verwalteten FastMCP-Client wiederverwenden

Halte einen `Client` über mehrere Runs hinweg geöffnet. Übergib für jeden Run über `RunBindings` eine neue `MCPToolset`-Projektion:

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

Verwende einen gemeinsamen Client nur für eine einzige Identität und denselben Satz von Headern. Checkpoints speichern nur den Gesprächsverlauf. Stelle deshalb für jeden Run aktive MCP-Verbindungen bereit.

## `MCP` deklarativ konfigurieren und Ausführungsmodus wählen

Definiere einen Server mit fester URL in `AgentSpec` oder übergib `MCP(...)` an `HarnessBuilder().build(..., capabilities=...)`:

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

| Modus            | Einstellungen              | Verhalten                                                                                                 |
| ---------------- | -------------------------- | --------------------------------------------------------------------------------------------------------- |
| Lokal (Standard) | `native=False, local=None` | Harness führt MCP-Aufrufe lokal über HTTP oder stdio aus.                                                 |
| Nur lokal        | `native=False, local=True` | Erzwingt die lokale Ausführung, die für Prüfungen mit `allowed_hosts` erforderlich ist.                   |
| Automatisch      | `native=True, local=None`  | Bevorzugt die native MCP-Unterstützung des Anbieters und weicht bei Bedarf auf die lokale Ausführung aus. |
| Nur nativ        | `native=True, local=False` | Der Modellanbieter muss die Aufrufe des entfernten MCP-Servers ausführen.                                 |

## Mit `ContextualMCP` pro Run Header einfügen

Verwende `ContextualMCP`, wenn ein HTTP(S)-Server Header benötigt, die sich aus `AgentContext` oder `AgentIdentityRef` des aktiven Runs ableiten:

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

Unterstützte deklarative Selektoren: `identity.issuer`, `identity.subject`, `identity.<claim>`, `instance.agent_instance_id`, `instance.parent_agent_instance_id`, `instance.delegation_id`, `instance.actor`, `context.run_id`, `context.thread_id` und `context.metadata.<top-level-key>`. Werte, die keine Strings sind, werden als kompaktes JSON mit sortierten Schlüsseln serialisiert.

Für eigene Logik, etwa die asynchrone Abfrage von Mandantendaten oder kurzlebigen Tokens, übergibst du `headers_factory=` eine synchrone oder asynchrone Funktion mit der Signatur `(context: AgentContext) -> Mapping[str, str]`.

Um dem Server Verzeichnisse des Harness-Prozesses bekannt zu geben, übergibst du `roots=` eine Liste von `file://`-URIs oder einen FastMCP-Roots-Handler. Standardmäßig (`None`) ist Roots deaktiviert. Diese Option gilt für den lokalen MCP-Client. Bei nativer MCP-Ausführung erhält der Anbieter diese Pfade nicht.

## Startfehler isolieren und große Tool-Kataloge verwalten

- **Optionale Server und wiederholte Startversuche:** Kapsle die Initialisierung in `MCPServer(id=..., prepare=..., on_error="skip")` und verwende `InitializationRetryClient`. Bei vorübergehenden Fehlern wiederholt der Client die Initialisierung bis zu dreimal mit Wartezeiten von einer und zwei Sekunden. Mit `skip` entfällt ein ausgefallener Server für diesen Run, die übrigen Tools bleiben verfügbar. Setze bei `MCPServer` die Option `defer_loading=True`, damit das Modell die Tools des Servers bei Bedarf über `load_capability` laden kann.
- **Tool-Suche:** Bei Servern mit vielen Tools übergibst du die lokale `MCP`- oder `ContextualMCP`-Instanz direkt als [Quelle für eine ToolSearchGroup](tool-search.md#group-a-run-bound-mcp-capability) (`native=False, local=True`). So werden die Schemas bei Bedarf geladen und die Header des jeweiligen Runs bleiben erhalten.

## Priorität der Serveranweisungen

Rufe auf einer Capability vom Typ `MCP`, `ContextualMCP` oder `MCPServer` die Methode `.with_authority("operator")`, `.with_authority("user")` oder `.with_authority("none")` auf, bevor du sie dem Agenten hinzufügst. Mit `MCP(...).with_authority("none")` übergibst du beispielsweise den Initialisierungstext eines Servers als Referenzdaten.

| Stufe                 | Wie das Modell die Serveranweisungen erhält                                                                             |
| --------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `operator` (Standard) | Bei direkten Verbindungen als Systemanweisungen, bei verzögert geladenen Tool-Search-Gruppen als Daten im Suchergebnis. |
| `user`                | Als Kontext auf Nutzerebene mit niedrigerer Priorität als Systemanweisungen.                                            |
| `none`                | Als reine Referenzdaten ohne Weisungsbefugnis.                                                                          |

Bei `user` oder `none` liest das Modell den Tool-Katalog als Daten und ruft Tools über ein lokales Definition Gate auf. Identität und Berechtigungen des Ziel-Tools bleiben erhalten. Provider-natives MCP, explizite Proxy-Tool-Search-Gruppen und Live-Sitzungen setzen `operator` voraus. Jeder erfolgreiche Aufruf über das Gate zählt doppelt gegen `tool_calls_limit`. Bei der Freigabe lassen sich die ursprünglichen Argumente nicht ändern.
