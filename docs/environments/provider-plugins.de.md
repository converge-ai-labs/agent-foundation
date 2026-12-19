---
title: Provider-Katalog erweitern
sidebarTitle: Provider-Plugins
description: Paketiere eigene Ausführungsadapter und Verwaltungstreiber für Ausführungsumgebungen als Python-Entry-Point-Plugins für Harness, Harness UI und Service.
---

Nutze diese Anleitung, wenn dein Host einen Provider-Katalog zusammenstellt oder du einen Provider implementierst. Unter [Provider und Laufzeit](providers.md) findest du die Einrichtung der integrierten Laufzeiten.

## Provider-Katalog und Plugins

Verwende `ProviderCatalog`, um genau die Definitionen zuzulassen, die dein Host unterstützt. Derselbe unveränderliche Katalog funktioniert für Model, Web, Connector, Memory und Environment.

Installiere ein Plugin mit dem Entry Point `acme` und dem Environment-Typ `acme_sandbox`. Lade es neben den ausgewählten integrierten Providern:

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

Der Loader importiert nur ausdrücklich benannte Entry Points. Eine leere Auswahl durchsucht keine installierten Metadaten. Der Loader meldet Distribution, Version und Importherkunft und lehnt doppelte, ungültige, fehlende oder mehrdeutige Namen ab. Auch der Katalog lehnt doppelte Provider-Typen ab. Plugins können integrierte Definitionen daher nicht verdrängen. Starte den Host nach Änderungen am Plugin-Code neu.

Um ein eigenes Plugin zu veröffentlichen, ergänze diesen Entry Point in `pyproject.toml` der Distribution:

```toml
[project.entry-points."a13n_harness.providers.plugins"]
acme = "acme_agent_environment:manifest"
```

Exportiere in `acme_agent_environment` ein Manifest mit deinem zuvor definierten `ACME_SANDBOX`:

```python
from a13n_harness.providers.plugins import ProviderManifest

manifest = ProviderManifest(api_version=1, environment=(ACME_SANDBOX,))
```

Erstelle die Environment-Definition in dieser Reihenfolge:

1. Wähle einen stabilen `type`, einen Anzeigenamen und optional einen HTTPS-Einrichtungslink.
2. Definiere getrennte Modelle für Kontokonfiguration, Zugangsdaten und Zielrezepte.
3. Lege die Ausführungsmetadaten fest. Erstelle für die Service-Verwaltung eine separate `EnvironmentManagementDefinition`.
4. Implementiere eine reine `connector_factory`, die einen `EnvironmentConnector` für ein festes Ziel zurückgibt. Akzeptiere das immer übergebene Schlüsselwortargument `session_recovery`, auch wenn es `None` ist. Native Implementierungen akzeptieren es, erzeugen aber keine Session-Hinweise.
5. Gib mit jedem `open()` eine neue einsatzbereite `EnvironmentExecution` mit eigener `execution_id` und eigenen Operationen zurück.
6. Validiere Zielreferenzen, ohne den maßgeblichen Zustand zu verändern. Erstellen, Starten, Ersetzen, Verlängern und Löschen bleiben Verwaltungsschritte außerhalb von Öffnen, Prüfen und Schließen der Ausführung.

Nutze das ausführbare [Provider-Plugin-Beispiel](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins) und den [gemeinsamen Plugin-Vertrag](../a13n-harness/plugins.md#provider-plugins). Die [Provider-Beispiele](examples.md) zeigen den gesamten Ablauf für integrierte Provider: Verwaltung, erneuter Einstieg über gespeicherten Zustand und Löschen.
