---
title: Plugins et extensions
description: Étendez Harness avec des middlewares d’exécution, des fournisseurs d’environnements empaquetés et des hooks de cycle de vie découverts via les points d’entrée Python ou les répertoires d’exécution.
---

Choisissez le point d’extension correspondant à la couche que vous souhaitez personnaliser :

| Objectif                                                                     | Point d’extension             | Comment l’ajouter                                  |
| ---------------------------------------------------------------------------- | ----------------------------- | -------------------------------------------------- |
| Encadrer toute une exécution (audit, métriques, hooks d’entrée et de sortie) | Plugin middleware Harness     | `build(plugins=...)` ou fabrique de plugin activée |
| Ajouter des outils, des consignes ou des hooks à la boucle d’agent           | [Capability](capabilities.md) | `AgentSpec` ou `build(capabilities=...)`           |
| Préparer un environnement lors de sa première utilisation                    | `EnvironmentSource`           | `run(environment=...)` ou `EnvironmentMount`       |
| Initialiser et libérer des ressources communes à plusieurs montages          | `EnvironmentRunExtension`     | `create_environment_runtime(extensions=...)`       |
| Distribuer un backend de sandbox personnalisé                                | Plugin de fournisseur         | Point d’entrée Python et type de fournisseur       |

## Middleware Harness

Dérivez `AbstractHarnessPlugin` et redéfinissez `wrap_run()` pour observer ou transformer le déroulement d’une exécution :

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

### Cycle de vie d’un plugin

La configuration d’un plugin est immuable à la construction. Une même instance peut ainsi servir à plusieurs exécutions concurrentes. Les plugins peuvent aussi apporter des fonctionnalités via `get_capabilities()` ; Harness les assemble avec celles de `AgentSpec` et du constructeur.

## Publier une fabrique de plugin

Pour qu’un hôte comme Service ou Harness UI découvre votre plugin, enregistrez dans `pyproject.toml` une sous-classe de `HarnessPluginFactory` sans argument dans le groupe de points d’entrée `a13n_harness.plugins` :

```toml
[project.entry-points."a13n_harness.plugins"]
"acme.audit" = "acme_plugins:AuditPluginFactory"
```

Une fois le paquet installé, sélectionnez la clé de la fabrique dans la configuration de l’hôte, par exemple `plugins.keys` dans Service ou une [ressource de plugin dans Harness UI](../a13n-harness-ui/extensions-and-mcp.md). Si vous embarquez Harness directement, utilisez un catalogue explicite :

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

Passez `plugins=(source,)` à la construction d’`AgentDefinition` ou à l’appel de `HarnessBuilder.build()` avec un `AgentSpec`. Chaque construction crée une nouvelle instance du plugin à partir de la source. Si vous migrez depuis l’ancien fichier de plugins du constructeur ou les anciens réglages d’environnement, lisez ces réglages dans votre application et construisez explicitement les mêmes sources.

## Plugins de fournisseurs

Les backends d’environnement personnalisés implémentent le contrat `EnvironmentProvider` et se publient via des points d’entrée Python. Les hôtes peuvent ainsi les découvrir et les configurer de manière uniforme. Consultez [Catalogue et plugins de fournisseurs](../environments/provider-plugins.md) pour les règles de distribution et des exemples.
