---
title: Plugins und Erweiterungen
description: Erweitere Harness mit Run-Middleware-Plugins, paketierten Environment Providern und Lebenszyklus-Hooks über Python-Entry-Points oder Laufzeitverzeichnisse.
---

Wähle den Erweiterungspunkt für die Ebene, die du anpassen willst:

| Ziel                                                               | Erweiterungspunkt             | Anbindung                                           |
| ------------------------------------------------------------------ | ----------------------------- | --------------------------------------------------- |
| Einen ganzen Run umschließen (Audit, Metriken, Ein-/Ausgabe-Hooks) | Harness-Middleware-Plugin     | `build(plugins=...)` oder aktivierte Plugin-Factory |
| Tools, Anweisungen oder Hooks im Agent-Ablauf hinzufügen           | [Capability](capabilities.md) | `AgentSpec` oder `build(capabilities=...)`          |
| Ziel einer Ausführungsumgebung bei der ersten Nutzung vorbereiten  | `EnvironmentSource`           | `run(environment=...)` or `EnvironmentMount`        |
| Ressourcen über mehrere Mounts auf- und abbauen                    | `EnvironmentRunExtension`     | `create_environment_runtime(extensions=...)`        |
| Eigenes Sandbox-Backend paketieren                                 | Provider-Plugin               | Python-Entry-Point und Provider-Typ                 |

## Harness-Middleware

Leite deine Klasse von `AbstractHarnessPlugin` ab und überschreibe `wrap_run()`, um die Ausführung eines Runs zu beobachten oder zu verändern:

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

### Plugin-Lebenszyklus

Plugins werden mit unveränderlicher Konfiguration erstellt, damit dieselbe Instanz parallele Runs sicher bedienen kann. Plugins können über `get_capabilities()` eigene Capabilities beisteuern. Harness kombiniert sie mit den Capabilities aus `AgentSpec` und aus dem Builder.

## Plugin-Factory veröffentlichen

Damit Hosts wie Service oder Harness UI ein Plugin entdecken, registriere in `pyproject.toml` eine `HarnessPluginFactory`-Unterklasse ohne Konstruktorargumente in der Entry-Point-Gruppe `a13n_harness.plugins`:

```toml
[project.entry-points."a13n_harness.plugins"]
"acme.audit" = "acme_plugins:AuditPluginFactory"
```

Wähle nach Installation des Pakets den Factory-Schlüssel in deiner Host-Konfiguration, zum Beispiel `plugins.keys` in Service oder eine [Harness-UI-Plugin-Ressource](../a13n-harness-ui/extensions-and-mcp.md). Nutze einen expliziten Katalog, wenn du Harness direkt einbettest:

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

Übergib `plugins=(source,)`, wenn du `AgentDefinition` erstellst oder `HarnessBuilder.build()` mit einem `AgentSpec` aufrufst. Jeder Build erstellt aus dieser Quelle ein neues Plugin. Wenn du von der früheren Plugin-Datei oder den Umgebungsvariablen auf Builder-Ebene migrierst, lies die Einstellungen in deiner Anwendung und erstelle dieselben Quellen ausdrücklich.

## Provider-Plugins

Eigene Backends für Ausführungsumgebungen implementieren den `EnvironmentProvider`-Vertrag und werden über Python-Entry-Points veröffentlicht. Hosts können sie so einheitlich entdecken und konfigurieren. Unter [Provider-Katalog und Plugins](../environments/provider-plugins.md) findest du den Paketierungsvertrag und Beispiele.
