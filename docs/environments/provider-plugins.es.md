---
title: Ampliar el catálogo de proveedores
sidebarTitle: Plugins de proveedores
description: Empaqueta adaptadores de ejecución y controladores de gestión de entornos personalizados como plugins con puntos de entrada de Python para Harness, Harness UI y Service.
---

Esta guía sirve para construir el catálogo de proveedores de un host o implementar uno propio. Para configurar el entorno de ejecución de los proveedores integrados, consulta [Proveedores y entornos de ejecución](providers.md).

## Catálogo de proveedores y plugins

Usa `ProviderCatalog` para permitir exactamente las definiciones que admite tu host. El mismo catálogo inmutable se utiliza con modelos, web, conectores, memoria y entornos.

Después de instalar un plugin que publique el punto de entrada `acme` y el tipo de entorno `acme_sandbox`, cárgalo junto con los proveedores integrados que hayas seleccionado:

```python
from a13n_harness.providers.catalog import ProviderCatalog
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers
from a13n_harness.providers.plugins import load_provider_plugins

plugins = load_provider_plugins(("acme",))
catalog = ProviderCatalog(
    (
        *select_builtin_environment_providers(("direct_local", "docker")),
        *(item for plugin in plugins for item in plugin.manifest.environment),
    )
)
definition = catalog.require("acme_sandbox")
```

El cargador importa solo los puntos de entrada indicados; si la selección está vacía, no inspecciona los metadatos instalados. Informa de la distribución, la versión y el origen de la importación, y rechaza nombres duplicados, malformados, ausentes o ambiguos. El catálogo también rechaza tipos de proveedor duplicados para impedir que los plugins oculten proveedores integrados. Reinicia el host después de cambiar el código del plugin.

Para publicar tu plugin, añade este punto de entrada al `pyproject.toml` de la distribución:

```toml
[project.entry-points."a13n_harness.providers.plugins"]
acme = "acme_agent_environment:manifest"
```

En `acme_agent_environment`, exporta un manifiesto que incluya el `ACME_SANDBOX` que ya definiste:

```python
from a13n_harness.providers.plugins import ProviderManifest

manifest = ProviderManifest(api_version=1, environment=(ACME_SANDBOX,))
```

Construye la definición de entorno en este orden:

1. Elige un `type` estable, un nombre visible y, si lo necesitas, un enlace HTTPS de configuración.
2. Define modelos separados para la configuración de cuenta, las credenciales y las recetas de destino.
3. Proporciona los metadatos de ejecución. Para la gestión, compón una `EnvironmentManagementDefinition` de Service independiente.
4. Implementa una `connector_factory` pura que devuelva un `EnvironmentConnector` de destino fijo. Acepta el argumento con nombre `session_recovery`, que siempre se proporciona y puede ser `None`. Las implementaciones nativas lo aceptan sin generar referencias de recuperación de sesión.
5. Haz que cada `open()` devuelva un `EnvironmentExecution` nuevo y listo, con su propio `execution_id` y sus operaciones.
6. Valida las referencias de destino sin modificar el estado autoritativo. Deja a la capa de gestión la creación, el inicio, el reemplazo, la renovación y la destrucción, fuera de la apertura, comprobación y cierre de la ejecución.

Sigue el [ejemplo ejecutable de plugin de proveedor](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins) y el [contrato común de plugins](../a13n-harness/plugins.md#provider-plugins). Para ver la gestión completa de los proveedores integrados, el reingreso con estado y la destrucción, consulta [Ejemplos de proveedores](examples.md).
