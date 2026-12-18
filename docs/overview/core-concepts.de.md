---
title: Agenten und Gespräche
description: So greifen Agenten, Threads, Runs, menschliche Freigaben und persistenter Zustand in Service, Harness und Harness UI ineinander.
---

In Service, Harness UI und Anwendungen mit eingebettetem Harness laufen Agenten nach demselben Grundprinzip. Wenn du den Ablauf eines Gesprächs in einem Produkt kennst, findest du dich auch in den anderen zurecht.

| Begriff         | Rolle im Ablauf                                                                                                                                                       |
| --------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Agent**       | Kombiniert ein Modell, Anweisungen, Tools und Fähigkeiten. Diese Kombination bestimmt, wie der Agent arbeitet.                                                        |
| **Thread**      | Enthält den geordneten Nachrichtenverlauf und den portablen Funktionszustand eines Gesprächs.                                                                         |
| **Run**         | Verarbeitet als einzelner Ausführungsschritt eine neue Eingabe oder setzt die Arbeit nach einer menschlichen Entscheidung fort. So entwickelt sich der Thread weiter. |
| **Environment** | Stellt das Dateisystem, die Shell, die Prozessumgebung oder den Desktop bereit, auf die Tools zugreifen.                                                              |
| **Memory**      | Hält gemeinsames Wissen, Präferenzen und Notizen über Threads und Sitzungen hinweg verfügbar.                                                                         |

## Einen Agenten auswählen

Am Anfang jedes Gesprächs wählst oder erstellst du eine Agentendefinition:

- **Service:** Wähle in der Console einen Workspace-Agenten aus oder übergib seine `agent_id` an die API. Jede Konfigurationsänderung speichert eine unveränderliche Revision. So bleiben aktive Runs reproduzierbar. Siehe [So funktionieren Gespräche in Service](../a13n-service/core-concepts.md#choose-an-agent).
- **Harness UI:** Wähle einen Agenten aus deiner [Instanzkonfiguration](../a13n-harness-ui/configuration.md): mit `/agent` im Terminal oder über die Agentenauswahl in der WebUI.
- **Harness (Python-SDK):** Erstelle in deinem Python-Prozess einen `AgentSpec` (oder eine `AgentDefinition`) und baue mit `HarnessBuilder` einen wiederverwendbaren `ExecutableAgent`. Siehe [Agenten und Runs](../a13n-harness/agents-and-runs.md).

## Ein Gespräch beginnen

Wenn du eine Nachricht sendest, startet der Host einen Run in einem neuen oder vorhandenen Thread:

- **Service:** Sende die Eingabe über die [Console](../a13n-service/core-concepts.md#start-a-conversation) oder über [Service-SDK und HTTP-API](../a13n-service/connect-application.md). Du kannst Ereignisse live streamen oder den Status des Runs abfragen.
- **Harness UI:** Arbeite in der [TUI](../a13n-harness-ui/everyday-use.md) oder in der [WebUI](../a13n-harness-ui/webui.md). Beide Oberflächen greifen auf denselben lokalen Gesprächsspeicher zu. Du kannst also im Terminal beginnen und später Dateien oder Diffs im Browser prüfen.
- **Harness (Python-SDK):** Rufe `await executable.run(...)` für ein Endergebnis auf. Mit `async with executable.stream(...)` empfängst du Ereignisse live, während das Modell Text erzeugt und Tools aufruft.

## Eine Frage beantworten oder einen Tool-Aufruf freigeben

Ein Agent kann die Ausführung anhalten, um eine Rückfrage zu stellen, die Freigabe für ein sensibles Tool einzuholen oder auf das Ergebnis eines externen Client-Tools zu warten:

- **Service:** Die Console zeigt [offene Fragen und Freigaben](../a13n-service/core-concepts.md#answer-a-question-or-approve-a-tool-call) als interaktive Karten an. API-Clients lesen `pending`-Anfragen am Run aus und senden alle Antworten gesammelt an `/resume`.
- **Harness UI:** Entscheidungskarten erscheinen direkt im Eingabefeld der TUI oder im WebUI-Thread. Du kannst einen Aufruf einmalig freigeben, ihn mit einem Hinweis ablehnen oder seine Argumente vor dem Fortsetzen ändern.
- **Harness (Python-SDK):** Konfiguriere den [Interaktionshandler](../a13n-harness/human-in-the-loop.md) und die [Freigaberegeln für verwaltete Tools](../a13n-harness/managed-tools.md). Alternativ speichere den angehaltenen `HarnessState` und setze den Run später mit `DeferredToolResume` fort.

## Später weiterarbeiten

Der Gesprächszustand ist von den laufenden Rechenressourcen getrennt. Deshalb kannst du Threads auch nach einem Neustart fortsetzen:

- **Service:** Speichert den [Thread-Verlauf](../a13n-service/core-concepts.md#continue-later) in PostgreSQL und Run-Checkpoints im Objektspeicher. Threads lassen sich mit gemeinsamen [Memory Spaces](../a13n-service/memory.md) verbinden.
- **Harness UI:** Speichert Gespräche und Checkpoints automatisch in der lokalen SQLite-Datenbank. Nutze `/resume` in der TUI oder wähle einen gespeicherten Thread in der WebUI.
- **Harness (Python-SDK):** Jeder Run gibt einen serialisierbaren `HarnessState` zurück. Übergib ihn beim nächsten Run als `previous_state` im Arbeitsspeicher oder speichere ihn als JSON in deiner Datenbank, um [nach einem Prozessneustart fortzufahren](../a13n-harness/state-and-resume.md).

## Die Ausführung nachvollziehen

So untersuchst du Tool-Aufrufe, prüfst den Token-Verbrauch oder verfolgst die Wiederherstellung nach einem Fehler:

- **Service:** Fasst zusammengehörige Threads einschließlich delegierter Sub-Agentenarbeit in einer **Session** zusammen und protokolliert jeden **Run** sowie jeden Ausführungsversuch (**Attempt**) eines Workers. Öffne die Debug-Ansicht der Console oder lies [So funktionieren Gespräche in Service](../a13n-service/core-concepts.md#understand-execution-when-you-need-it).
- **Harness UI:** Blende in der TUI mit `Ctrl+O` vollständige Tool-Argumente und Diffs ein. Nutze `/usage` und `/subagents`, um Kosten und delegierte Arbeit zu prüfen, oder sieh dir strukturierte Traces an.
- **Harness (Python-SDK):** Binde [OpenTelemetry und Beobachtungs-Hooks](../a13n-harness/observation.md) ein oder übersetze Streams mit [Stream Protocol](../a13n-stream-protocol/index.md) in AG-UI-Ereignisse für dein Frontend.

Mehr über interne Zustandsautomaten, Speicherstrukturen, die Absicherung durch Leases und die mehrstufige Wiederherstellung nach Abstürzen erfährst du im [Detailüberblick zur Plattformarchitektur](architecture.md).
