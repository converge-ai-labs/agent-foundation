---
title: Harness
sidebarTitle: Überblick
description: Harness ist ein einbettbarer Open-Source-Agent-Harness für Python. Führe KI-Agenten typsicher in deiner Anwendung aus und kombiniere Tools, CodeAct, Sub-Agenten und persistenten Zustand.
---

**Harness** (`a13n-harness`) ist das einbettbare Python-SDK für Agenten und das Herzstück von Agent Foundation. Du legst Anweisungen, Modell, typisierte Tools und Capabilities fest. Harness führt die Schleife aus Modellentscheidungen und Tool-Aufrufen in deinem Python-Prozess aus und liefert dir die validierte Ausgabe sowie einen serialisierbaren `HarnessState` für die nächste Gesprächsrunde.

Im [Schnellstart](getting-started.md) führst du einen Agenten offline aus, setzt einen Thread über mehrere Gesprächsrunden fort, empfängst Ereignisse als Stream und bindest einen echten Modellanbieter an.

## Die zentrale Ausführungsschleife

Diese vier Anleitungen führen dich Schritt für Schritt zu deiner ersten Integration für den Produktivbetrieb:

| Schritt                                                    | Was du erstellst                                                                                | Ergebnis                                                                                      |
| ---------------------------------------------------------- | ----------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| 1. [Schnellstart](getting-started.md)                      | Einen `ExecutableAgent` mit einem deterministischen Offline-Modell                              | Du führst zwei Gesprächsrunden im selben Thread aus und empfängst Textereignisse in Echtzeit. |
| 2. [Tools und Abhängigkeiten](tools-and-dependencies.md)   | Eine typisierte Python-Funktion als Tool mit Zugriff auf den `AgentContext` des jeweiligen Runs | Der Agent ruft `double(4)` auf und nutzt injizierte Metadaten der Anfrage.                    |
| 3. [Zustand speichern und fortsetzen](state-and-resume.md) | JSON-Checkpoints, die Prozessneustarts überdauern                                               | Du lädst `HarnessState` vom Datenträger und setzt den Thread unter derselben ID fort.         |
| 4. [Tests](testing.md)                                     | Deterministische Unit-Tests mit `FunctionModel` und `TestModel`                                 | Du prüfst Tool-Aufrufe, strukturierte Ausgaben und Richtlinien ohne Netzwerkzugriff.          |

```mermaid
flowchart TB
    Spec["AgentSpec und Capabilities definieren"] --> Build["Wiederverwendbaren ExecutableAgent erstellen"]
    Build --> Run["run() oder stream() mit RunBindings aufrufen"]
    State["Bisheriger HarnessState"] --> Run
    Run --> Result["Status und typisierte Ausgabe prüfen"]
    Result --> Save["Zurückgegebenen HarnessState speichern"]
    Save --> State

    class Spec,Build,Run a13n
    class State,Save store
    class Result success
```

Erstelle den `ExecutableAgent` einmal mit `HarnessBuilder`. Mit `await executable.run(...)` erhältst du das Endergebnis, mit `async with executable.stream(...)` die Ereignisse in Echtzeit. Übergib `previous_state`, um das Gespräch fortzusetzen. Den gesamten Ablauf beschreibt [Agenten und Runs](agents-and-runs.md).

## Architektur mit drei Lebenszyklen

Harness trennt die Definitionen aus der Erstellungsphase, die für einen Run erteilten Berechtigungen und den portablen Gesprächszustand. So behält deine Anwendung die Kontrolle über Mandantentrennung, Zugangsdaten und Speicherung:

| Lebenszyklus                            | Zentrale Objekte                                 | Was dazugehört                                                                                                                                      |
| --------------------------------------- | ------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Erstellung (wiederverwendbar)**       | `AgentSpec`, `AgentDefinition`, `HarnessBuilder` | Anweisungen, Ausgabetyp oder JSON Schema, Python-Funktionen als Tools, statische Capabilities, Definitionen der Sub-Agenten und Plugins             |
| **Ausführung (pro Gesprächsrunde neu)** | `RunBindings`, Aufrufargumente                   | Identität des aktuellen Aufrufers, aktiver Modell-Resolver, autorisierte `Environment`-Mounts, MCP-Verbindungen und Freigaberichtlinien für Aufrufe |
| **Fortsetzung (portables JSON)**        | `HarnessState`                                   | Stabile `thread_id`, Nachrichtenverlauf, versionierter Zustand der Capabilities und portabler Zustand der Ausführungsumgebung                       |

Deine Anwendung verwaltet Zugangsdaten, Zugriffsrichtlinien und die Speicherung in der Datenbank. Lade für jede Gesprächsrunde den gespeicherten `HarnessState` und kombiniere ihn mit neu autorisierten `RunBindings`.

## Tools, Kontext und Capabilities hinzufügen

Erweitere deinen Agenten Schritt für Schritt:

| Ziel                                                                               | Anleitung                                                                                                  |
| ---------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| OpenAI, Anthropic, Gemini, Bedrock, Vertex oder eigene Gateways anbinden           | [Modelle](models.md) und [Authentifizierung und HTTP-Clients](model-authentication.md)                     |
| Python-Funktionen registrieren und Dienste der Anwendung zur Laufzeit injizieren   | [Tools und Abhängigkeiten](tools-and-dependencies.md)                                                      |
| Für Rückfragen an Menschen oder die Freigabe sensibler Tool-Aufrufe pausieren      | [Human-in-the-Loop](human-in-the-loop.md) und [Verwaltete Tools](managed-tools.md#select-tool-permissions) |
| Tools im Frontend des Aufrufers oder in einem externen Worker ausführen            | [Clientseitige Tools](client-tools.md)                                                                     |
| Pydantic-Ausgaben validieren oder multimodale Eingaben übergeben                   | [Ein- und Ausgaben](inputs-and-outputs.md) und [Multimediainhalte verstehen](multimedia-understanding.md)  |
| Dem Agenten Datei-, Shell- und Desktop-Tools in einer Sandbox bereitstellen        | [Ausführungsumgebungen](environments.md)                                                                   |
| MCP-Server und interaktive MCP Apps anbinden                                       | [MCP](mcp.md)                                                                                              |
| Workflows aus `SKILL.md` bei Bedarf laden                                          | [Skills](skills.md)                                                                                        |
| Hunderte Tools über die native oder gruppierte Suche zugänglich machen             | [ToolSearch](tool-search.md)                                                                               |
| Aufgaben an Sub-Agenten delegieren oder Tools mit Python und CodeAct orchestrieren | [Delegation und CodeAct](delegation-and-codeact.md)                                                        |
| Bidirektionale Sprachsitzungen in Echtzeit führen                                  | [Live](live.md)                                                                                            |
| Integrierte oder eigene Capabilities kombinieren                                   | [Capabilities](capabilities.md)                                                                            |

## Lange Gespräche und Produktivbetrieb verwalten

| Ziel                                                                                               | Anleitung                                                                                 |
| -------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| Zustand speichern, wiederherstellen oder verzweigen und unterbrochene Tool-Aufrufe wiederaufnehmen | [Zustand speichern und fortsetzen](state-and-resume.md)                                   |
| Lange Verläufe komprimieren, Kontext filtern und Arbeitsnotizen und Aufgaben verwalten             | [Kontext](context.md)                                                                     |
| Gespeicherte Informationen in Dateien oder Datensätzen über mehrere Threads hinweg nutzen          | [Agent-Speicher](memory.md)                                                               |
| Einen mandantenfähigen Host auf Basis von Harness entwerfen                                        | [Hosting](hosting.md) und [Plugins](plugins.md)                                           |
| Budgets für Tokens und Anfragen durchsetzen und Kosten berechnen                                   | [Nutzung und Limits](usage-and-limits.md)                                                 |
| OpenTelemetry-Traces exportieren oder AG-UI-Ereignisse an einen Browser streamen                   | [Beobachtbarkeit](observation.md) und [Stream Protocol](../a13n-stream-protocol/index.md) |

[Harness UI](../a13n-harness-ui/index.md) bietet dir eine sofort einsatzbereite interaktive Arbeitsumgebung auf Basis von Harness für Terminal und Browser. [Service](../a13n-service/index.md) ist eine selbst gehostete, mandantenfähige Plattform mit Console, RBAC und Hintergrund-Workern.

## Vollständige, ausführbare Beispielprojekte

Im Verzeichnis [`examples/`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples) des Repositorys findest du vollständige Referenzanwendungen, die jeweils aus mehreren Dateien bestehen:

| Beispiel                                                                                                                           | Was es zeigt                                                                                              |
| ---------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| [Agent-Anwendung](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app)                               | Offline-Gesprächsrunden mit Streaming, gespeicherte Checkpoints und Wiederherstellung nach einem Neustart |
| [Provider für Ausführungsumgebungen](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/environment-provider) | Ablauf der Ausführung mit Direct Local, Local Envd und Docker                                             |
| [Plugins](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins)                                         | Eigene Capabilities, Middleware-Plugins für Harness und Erweiterungen für Ausführungsumgebungen           |
| [Installierter Provider](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/provider-plugin)                  | Einen Provider für Ausführungsumgebungen als Paket bereitstellen und über Python-Entry-Points finden      |
| [MCP App](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/mcp-apps)                                        | Interaktive Tool-Oberfläche im Browser mit einem MCP-Server über stdio                                    |

## Versionierung und Spezifikationen

Diese Anleitungen orientieren sich am Branch `main`. Im Schnellstart installierst du das veröffentlichte Harness-Paket von PyPI. Die ausführbaren Beispiele unter `examples/` verwenden jeweils eine eigene Lockdatei. `a13n-harness` und `a13n-stream-protocol` erscheinen immer gemeinsam mit exakt derselben Versionsnummer. Die detaillierten Architekturvorgaben findest du unter [`spec/a13n-harness/`](https://github.com/converge-ai-labs/agent-foundation/tree/main/spec/a13n-harness).
