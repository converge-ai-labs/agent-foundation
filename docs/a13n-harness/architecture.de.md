---
title: 'Unter der Haube: Ausführungslogik, Zustand und Wiederherstellung'
sidebarTitle: Architektur im Detail
description: So bereitet Harness Streams bei Bedarf vor, steuert ModelAttempt-Schleifen und sofortige Eingriffe, erhält Präfixe im Prompt-Cache und serialisiert HarnessState.
---

Hier erfährst du, was in `a13n-harness` passiert, wenn du einen `ExecutableAgent` erstellst und `run()`, `stream()`, `live()` oder `compact()` aufrufst. Für den Einstieg in die API eignen sich [Agenten und Runs](agents-and-runs.md) und [Zustand speichern und fortsetzen](state-and-resume.md).

## Einmalige Kompilierung und Vorbereitung jedes Runs in neun Schritten

`HarnessBuilder.build()` kompiliert einmalig eine unveränderliche `AgentDefinition`. Dazu löst der Builder die aktivierten Plugin-Factories auf, validiert eigene deklarative `Capability`-Typen und legt einen `PricingCatalog` fest, sofern ihn keine explizit definierte Kosten-Capability überschreibt. Er ruft einmal `Agent.from_spec()` von Pydantic AI auf. So können parallele Runs dieselben statischen Schemas nutzen, ohne sie neu zu erstellen.

Beim Einstieg in `executable.stream(...)` oder `run(...)` durchläuft Harness neun deterministische Schritte, **bevor** Modelle oder Tools über das Netzwerk kommunizieren:

1. **Eingaben für Ausführungsumgebungen validieren:** Harness normalisiert `environment`, `environments` und `default_environment` (oder `RunBindings.environment`), ohne Verbindungen zu öffnen.
2. **IDs vergeben:** Harness erzeugt eine öffentliche `run_id` und übernimmt `previous_state.thread_id` oder vergibt eine neue ID im Format `thread-...`.
3. **Inaktive Mounts registrieren:** Harness weist den `EnvironmentSource`-Objekten opake Mount-IDs zu und hält die Zuordnung zu Run und Thread in den Metadaten fest.
4. **Ersten Mount-Snapshot veröffentlichen:** Harness stellt alle Mount-Routen atomar bereit. Die zugehörigen Sandboxes öffnet es erst, wenn ein Tool oder `input_factory` darauf zugreift (**Aktivierung bei Bedarf**).
5. **`input_factory` ausführen:** Falls angegeben, führt Harness `RunInputFactory(RunPreparationContext)` höchstens einmal aus.
6. **Semantische Eingabe normalisieren:** Harness lädt Text- und Medieninhalte in der vorgegebenen Reihenfolge und wendet ausstehende Werte für `compaction_result` oder `DeferredToolResume` an.
7. **`AgentContext` erstellen:** Harness fixiert `thread_id`, `AgentContextState`, die gebundene `Environment`-Fassade, `RunConfiguration`, `RequestContext` und die erstellte `SubagentCollection`.
8. **Plugins für den Run binden:** Harness fixiert `BoundPluginContext` und ermittelt einmal pro logischem Run die Ersatzinstanzen für `ContextualMCP`. Interne Wiederholungsversuche verwenden dieselben MCP-Instanzen.
9. **Middleware-Kette zusammenstellen:** Harness bereitet die äußeren Hooks für `AbstractHarnessPlugin.wrap_run()` vor. Die eigentliche Ausführung beginnt erst, wenn der Aufrufer zum ersten Mal über den Stream iteriert.

## Logischer Run und interne `ModelAttempt`-Schleife

Jeder logische Harness-Run hat genau eine öffentliche `run_id`, einen `AgentContext`, einen Gültigkeitsbereich für Ausführungsumgebungen, einen Plugin-Aufruf und eine Verbrauchsbilanz in `RunUsage`. Intern kann Harness **mehrere `ModelAttempt`-Durchläufe nacheinander** ausführen, etwa bei vorübergehenden Stream-Abbrüchen, zur Komprimierung bei einem Kontextüberlauf oder um sofort auf neue Anweisungen zu reagieren:

```mermaid
sequenceDiagram
    participant Caller as Aufrufer
    participant Harness as Harness-Koordinator
    participant Plugins as Plugin-Middleware
    participant PAI as Pydantic-AI-Versuch
    participant Model as LLM-Anbieter

    Caller->>Harness: async with executable.stream(...)
    Harness->>Harness: Vorbereitung in 9 Schritten (noch kein Modellzugriff)
    Caller->>Harness: __anext__()
    Harness->>Plugins: wrap_run(exchange, call_next)
    loop Solange das Budget für weitere ModelAttempt-Durchläufe reicht
        Harness->>PAI: run_stream_events(attempt_id, conversation_id=thread_id)
        PAI->>Model: Streaming-Anfrage und Tool-Schleife
        alt Validierte Ausgabe oder nativ aufgeschobener Aufrufblock
            PAI-->>Harness: Vorläufiger Endzustand
        else Vorübergehender Stream-Abbruch oder sofortiger Eingriff
            PAI-->>Harness: Teilnachrichten und Ergebnisse abgeschlossener Tool-Aufrufe
            Harness->>Harness: Verlauf abgleichen, bei Fehlern warten, AgentContext und MCP beibehalten
        end
    end
    Harness->>Plugins: Vorläufigen Endzustand durch die Middleware zurückgeben
    Harness->>Harness: Finalen HarnessState exportieren und offene Mounts der Ausführungsumgebungen schließen
    Harness-->>Caller: HarnessRunResultEvent (erst nach Abschluss der Aufräumarbeiten)
```

Jeder `ModelAttempt` übergibt Pydantic AI eine eindeutige Versuchs-ID. `conversation_id=thread_id` bleibt konstant, damit sich Telemetriedaten zuordnen lassen und das Gateway Anfragen an denselben Prompt-Cache leiten kann. Hosts wie Service ordnen einen logischen Harness-Run **genau einem** persistent erfassten Ausführungsversuch eines Workers zu. Interne `ModelAttempt`-Wiederholungen bleiben innerhalb dieses Versuchs und verwenden die Ergebnisse bereits abgeschlossener Tool-Aufrufe weiter.

## Sofortige Eingriffe und vom Host verwaltete Tool-Ausführungen

`steer(..., immediate=False)` merkt Hinweise des Nutzers für den nächsten Modellschritt vor. Ein strikt sofortiger Eingriff (`immediate=True`) setzt `RunBindings.tool_execution` (`ToolExecutionRuntime`) voraus. Innerhalb eines Bereitschaftsfensters von fünf Sekunden entscheidet Harness atomar anhand der aktuellen Ausführungsphase, wie es die Anweisung übergibt:

| Aktive Phase bei `steer(immediate=True)`             | Interne Übergabe                                                                                                                                                                                                                                                                                    |
| ---------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Das primäre Modell generiert eine Antwort**        | Harness bricht den laufenden `ModelAttempt` ab, liest die restlichen Ereignisse aus, übernimmt verwertbare Teile der Antwort in den Verlauf und startet den nächsten `ModelAttempt` mit der neuen Anweisung.                                                                                        |
| **Prüfung, Validierung oder Ausführung eines Tools** | Der native Versuch läuft weiter. Bei unterstützten Aufrufen (Shell mit `exec-*` und CodeAct auf oberster Ebene) beendet Harness das Warten im Vordergrund und speichert Belege für die weiterlaufenden Ausführungen. Das Modell erhält die Anweisung sofort, die Hintergrundprozesse laufen weiter. |

Sofortige Eingriffe belasten das Fehlerbudget der `ModelRecoveryPolicy` nicht. `export_state()` sichert noch nicht berücksichtigte Anweisungen im Capability-Namensraum `steering`. So bleiben sie bei einem kontrollierten Neustart erhalten.

## Stabile Präfixe im Prompt-Cache und Kontextprojektion

Moderne LLM-Anbieter speichern die Key-Value-Präfixe eines Gesprächs über mehrere Runden hinweg im Cache. Änderungen an früheren Nachrichten oder wechselnde Zeitstempel am Anfang des System-Prompts lassen die Trefferquote einbrechen. Harness hält die Präfixe mit drei Mechanismen stabil:

1. **`ModelContextBlock`-Projektion durch Anhängen:** Capabilities, die `AbstractModelContextCapability` implementieren, liefern Blöcke mit einem Schlüssel wie `REQUEST_EPILOGUE`. Mit `request.history.matches_latest(block)` lässt sich vermeiden, unveränderte Workspace-Übersichten oder Anleitungen erneut anzuhängen.
2. **Anfragefilter ohne Änderungen am Verlauf:** Der **Kaltstartfilter** kürzt nach längeren Pausen umfangreiche, veraltete Tool-Ausgaben, nimmt dabei aber bereits gelesene `SKILL.md`-Dateien aus. Der **Bildaufbereitungsfilter** setzt die in `image_input` festgelegten Grenzen für Byte- und Bildanzahl durch. Beide ändern nur die ausgehende Anfrage. Der maßgebliche Verlauf in `message_history` bleibt unverändert.
3. **Auslagerung auf Datenträger und Übertragung per Objektreferenz:** `ToolOutputPolicy(overflow="spill")` schreibt zu große Ausgaben auf beschreibbaren Mounts nach `.a13n/tmp/tool-results/` und fügt eine begrenzte Vorschau in den Verlauf ein. Analog dazu hinterlegt `object_ref_tools` kompakte `ObjectStore`-Verweise im Nachrichtenverlauf und auf Freigabekarten. Die Base64-Daten lädt Harness erst bei der Tool-Ausführung nach erfolgreicher Berechtigungsprüfung.

## `HarnessState` ohne erneute Dekodierung und Zustandsabgleich nach einem Absturz

`HarnessState` (`schema_version="1"`) ist ein unveränderlicher Pydantic-Container ohne Zugangsdaten. Er umfasst fünf Felder:

| Feld                  | Inhalt und interne Optimierung                                                                                                                                                                            |
| --------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `thread_id`           | Unveränderliche Gesprächs-ID (`thread-<32-hex>` oder `<prefix>_<id>` vom Host). Nur `state.fork()` vergibt eine neue Thread-ID und leert dabei `environment_states`.                                      |
| `message_history`     | Eigenständiges Tupel aus `ModelMessage`-Objekten. `state.to_json_bytes()` übernimmt die validierten UTF-8-Rohbytes des Verlaufs direkt, ohne sie erneut zu dekodieren oder zu kodieren.                   |
| `agent_context_state` | Versionierte JSON-Map mit `capability_id` als Schlüssel (`a13n.usage`, Arbeitszustand, CodeAct-`store`, eingebettete Sub-Agenten). Unbekannte Plugin-Schlüssel bleiben bei Upgrades unverändert erhalten. |
| `environment_states`  | Zuordnung von Mount-Namen zu `EnvironmentState`-Werten ohne Zugangsdaten. Harness erfasst sie vor dem Abbau der Mounts unter der Sperre für Mount-Operationen.                                            |
| `refs`                | Tupel aus `StoredRef`-Verweisen auf einen optionalen `StateStore` des Hosts. Dort lassen sich große eingebettete Checkpoints von Sub-Agenten oder Binärdaten auslagern.                                   |

Wenn Harness einen Checkpoint aus einer unterbrochenen Serie von Tool-Aufrufen wiederaufnimmt (`tool_recovery="declared"`), prüft es die unbeantworteten `ToolCallPart`-Einträge in `message_history`:

- Mit `recovery_retryable()` ausdrücklich gekennzeichnete Aufrufe wiederholt Harness automatisch. Dabei gelten die **neu erteilten** Berechtigungen und Freigaberegeln aus `RunBindings`. Freigaben für einen einzelnen Run gelten nur für den Run, in dem sie erteilt wurden.
- Für Aufrufe mit Nebenwirkungen und für unbekannte Tools erzeugt Harness `ToolReturnPart`-Einträge mit einem ausdrücklichen Hinweis auf die Unterbrechung. Sie teilen dem Modell mit, dass der vorherige Prozess während des Aufrufs endete und es vor einem erneuten Versuch den externen Zustand prüfen muss.
