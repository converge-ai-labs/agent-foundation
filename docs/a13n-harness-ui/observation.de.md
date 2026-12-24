---
title: Tracing in Harness UI
sidebarTitle: Tracing
description: Exportiere OpenTelemetry-Traces und Metriken an Logfire, Langfuse oder lokale OTLP-Collector und prüfe Prompts, Tool-Spans und Token-Nutzung.
---

Mit Tracing siehst du, wo ein Run Zeit verbracht hat, welche Models und Tools er verwendet hat und ob seine Fortsetzung gespeichert wurde. Tracing ist standardmäßig aus. Beginne mit einem funktionierenden [ersten Gespräch](setup.md) und einem OTLP/HTTP-Collector oder nutze den unten beschriebenen lokalen Entwicklungsworkflow.

## Automatischen OTLP-Export aktivieren

1. **Export mit `none` prüfen.** Lege in einem Bash-kompatiblen Terminal die URL und die Zugangsdaten des Collectors fest. Für Langfuse oder Logfire verwende den jeweiligen Endpunkt und die Header weiter unten.

   ```bash
   export A13N_HARNESS_TRACE_LEVEL=verbose
   export A13N_HARNESS_TRACE_CONTENT=none
   export A13N_HARNESS_METRICS=off
   export OTEL_SERVICE_NAME=a13n-harness-ui
   export OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local
   export OTEL_TRACES_EXPORTER=otlp
   export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
   export OTEL_EXPORTER_OTLP_ENDPOINT=https://your-collector.example
   export OTEL_EXPORTER_OTLP_HEADERS='Authorization=YOUR_COLLECTOR_CREDENTIAL'
   ```

   Starte `a13n-harness-ui` oder `a13n-harness-ui webui`, sende einen kurzen Test-Prompt und suche im Collector nach `harness_ui.root`, `harness.run` und den Modell-Spans. Mit `none` siehst du Zeiten und IDs, aber keine Prompt- oder Antworttexte.

2. **Inhalte mit `standard` prüfen.** Wenn deine Exportrichtlinie die Übermittlung von Gesprächsverlauf und Tool-Inhalten erlaubt, führe `export A13N_HARNESS_TRACE_CONTENT=standard` aus, starte Harness UI neu und sende einen neuen Prompt. Prüfe die Modellnachrichten und Tool-Ergebnisse im neuen Trace.

Setze die Umgebungsvariablen, **bevor** du CLI, WebUI oder die eingebettete App startest. `OTEL_EXPORTER_OTLP_ENDPOINT` ist eine Basis-URL. Der signalspezifische Endpunkt `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` muss `/v1/traces` enthalten. Entferne beim Backend-Wechsel widersprüchliche `OTEL_EXPORTER_OTLP_TRACES_*`-Überschreibungen.

Besteht kein Host-Provider, erstellt die App einen eigenen OTLP/HTTP-Tracer-Provider. Die automatische Einrichtung unterstützt `OTEL_TRACES_EXPORTER=otlp` oder `none` und `http/protobuf`. Die üblichen OTel-Einstellungen für Ressourcen, Sampling, Batching, TLS und Timeouts gelten weiterhin. `OTEL_SDK_DISABLED=true` verhindert die automatische SDK-Einrichtung. Metriken benötigen einen separat konfigurierten Meter-Provider.

Der automatische Exporter der App verwendet gzip und begrenzt jede Anfrage auf 16 MiB unkomprimiertes Protobuf. Wenn dein Collector oder Proxy eine geringere Größe verlangt, setze `A13N_OTLP_TRACES_MAX_REQUEST_BYTES` auf die passende Bytezahl. Mit `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` oder `OTEL_EXPORTER_OTLP_COMPRESSION` kannst du die Komprimierung ändern.

Wenn kein Trace ankommt, prüfe Endpunkt, Zugangsdaten, signalspezifische Überschreibungen, Sampling-Einstellungen und die [lokale Diagnose](automation-and-troubleshooting.md#logs-updates-and-exit). Eine Antwort bestätigt den Modellaufruf, ein sichtbarer Trace den Export. Gespeicherte Gespräche bleiben unabhängig vom Tracing und von der Aufbewahrungsdauer des Backends verfügbar.

## Langfuse

Verwende den Endpunkt deiner Region oder die URL deiner eigenen Instanz. Gib für die Bearer-Authentifizierung dein Langfuse-Token und die Projekt-ID an:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://cloud.langfuse.com/api/public/otel
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=Bearer%20YOUR_TOKEN,langfuse-project-id=YOUR_PROJECT_ID,x-langfuse-ingestion-version=4'
```

Ersetze für die Basic-Authentifizierung die Header durch die folgende Zeile. Kodiere `public-key:secret-key` einzeilig in Base64. Beide Beispiele nutzen die v4-Echtzeiterfassung über OTLP.

```bash
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=Basic%20BASE64_PUBLIC_KEY_COLON_SECRET_KEY,x-langfuse-ingestion-version=4'
```

Suche in Langfuse nach der Thread-ID als `session.id`. Jeder Gesprächsschritt erhält einen eigenen Trace. Inline-Kinder teilen die Sitzung; asynchrone Kinder starten verknüpfte Traces mit ihrer eigenen Thread-ID als `session.id`. Filtere nach `root_thread_id`, um die gesamte Familie zu sehen.

## Logfire

Behalte dieselbe Tracing-Richtlinie bei und ersetze sowohl den Endpunkt als auch die Header:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://logfire-us.pydantic.dev
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=YOUR_LOGFIRE_WRITE_TOKEN'
```

Nutze das Schreib-Token und die Region deines Projects. EU-Projects verwenden `https://logfire-eu.pydantic.dev`. Harness instrumentiert seine Agents bereits. Rufe daher nicht zusätzlich `logfire.instrument_pydantic_ai()` auf.

Hat die einbettende Host-Anwendung bereits einen Logfire- oder OTel-Provider, übergib ihn an die App. Füge im asynchronen Einstiegspunkt aus [Einbettung](embedding.md) nach dem Laden von `settings` und `configuration_path` Folgendes ein:

```python
from a13n_harness import HarnessInstrumentation, HarnessTraceContent
from a13n_harness_ui.app import open_harness_ui_app

instrumentation = HarnessInstrumentation(
    tracer_provider=provider,
    trace_content=HarnessTraceContent.NONE,
)
async with open_harness_ui_app(
    settings,
    configuration_path=configuration_path,
    instrumentation=instrumentation,
) as app:
    thread = await app.create_thread()
    receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Say hello.")
    operation = await app.wait_root_operation(receipt.receipt_id)
    print(operation.status)
```

`provider` ist der bereits konfigurierte Tracer-Provider des Hosts. Explizite Instrumentierung hat Vorrang vor der Auswahl über Umgebungsvariablen; ein explizites `None` deaktiviert das Tracing von UI und Harness. Bei der Standardauswahl kann die `A13N_HARNESS_*`-Richtlinie einen vorhandenen globalen OTel-Provider nutzen. Bei beiden Arten externer Provider verwaltet der Host Export und Beenden. Die App behält den Provider bei und fügt keine Exporter hinzu.

Die Metadatenanreicherung von UI und Harness funktioniert mit beiden Varianten. Eigenständig instrumentierte SDKs bleiben in der Verantwortung der einbettenden Host-Anwendung. Der frühere `HarnessUiSpanProcessor` steht nicht mehr zur Verfügung.

## Entwicklung im Repository

Starte in einem vorbereiteten [Quellcode-Checkout](installation.md#run-from-source) lokales Langfuse und führe den skriptgesteuerten App-Smoke-Test aus:

```bash
make langfuse-up
make harness-ui-smoke
```

Der Smoke-Test nutzt ein lokales skriptgesteuertes Model und gibt Thread- und Run-IDs aus. Suche in Langfuse nach zwei Haupt-Traces und einem verknüpften untergeordneten Trace. Der Test belässt seine temporäre Instanz unter `var/harness-ui-smoke/<id>/` und kommt ohne echte Modellzugangsdaten aus.

Um deine interaktive Arbeit zu verfolgen, führe `make cli` aus. Das Target verwendet die Konfiguration und Daten des Checkouts und lädt ausdrücklich die von Git ignorierte Datei `dev/harness-ui/.env`. Fehlt die private Datei, erstellt der Launcher sie aus der Beispieldatei. Eine vorhandene Datei bleibt unverändert. Prüfe vor echten Gesprächen die Richtlinie zur Inhaltserfassung. `CLI_ARGS` gibt normale CLI-Optionen weiter; `HARNESS_UI_ENV` wählt eine private Umgebungsdatei aus.

Der separate Harness-Entwicklungsworkflow nutzt `dev/harness/.env` und `make harness-dev HARNESS_ARGS=summary`. Dieser Launcher initialisiert seinen Provider mit `opentelemetry-instrument`. Der Launcher von Harness UI verwendet die automatische Einrichtung der App.

## Bereitstellungsumgebung

Setze `OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local`, um neue Beobachtungen mit `local` zu kennzeichnen. Die Entwicklungsvorlage enthält den Wert bereits. Führe ihn in einer vorhandenen privaten Umgebungsdatei mit den übrigen Ressourcenattributen zusammen und starte dann die App neu. Exportierte Shell-Werte haben Vorrang vor der Datei.

Die Kennzeichnung beschreibt die Bereitstellung unabhängig von Profilen für Ausführungsumgebungen und Mount-Namen. Bestehende Traces behalten ihre Kennzeichnung. Bei einem externen Provider setzt dessen Host das Bereitstellungs-Ressourcenattribut auf dem Provider.

## Die Ausführung vom Haupt-Span aus verfolgen

1. Öffne `harness_ui.root` oder für ein untergeordnetes Segment `harness_ui.subagent`. Prüfe den Vorgangsstatus sowie Thread- und Run-IDs. Der App-Span umfasst die Vorbereitung, die Ausführung und das Speichern der Fortsetzung.
2. Klappe `configuration` auf und prüfe den erfassten Agent, das Model, die Capabilities, Integrationen und die Ausführungsumgebung. Die begrenzte Übersicht lässt Prompts, Zugangsdaten, Endpunkte und Dateisystemwurzeln aus.
3. Verfolge `harness.run` und die zugehörigen Modell- und Tool-Spans, um Laufzeiten, Wiederherstellung, Nutzung und Kosten zu prüfen. Modellfelder auf Anfrageebene zeigen Änderungen durch einen Model-Resolver.
4. Filtere bei delegierter Arbeit nach `root_thread_id`. Nutze `parent_thread_id`, `subagent_role`, `execution_id` und `segment_index`, um ein untergeordnetes Segment zu finden. Ein fortgesetzter untergeordneter Run behält Thread- und Sitzungs-ID, ergänzt `resumed_from_execution_id` und beginnt einen weiteren Trace.

Der Dispatch-Link eines untergeordneten Runs verknüpft gültigen Live-Trace-Kontext. Die gespeicherte Ausführungshistorie kann diesen Kontext überdauern. Fehlt der aktive Kontext des Eltern-Runs, beginnt ein fortgesetzter untergeordneter Run deshalb einen neuen Trace. Ein normaler Abbruch wird als solcher protokolliert und markiert den Span nicht als Fehler.

### Host-Phasen und Skill-Nutzung prüfen

| Span oder Feld                                                    | Welche Frage beantwortet es?                                                                  |
| ----------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `harness_ui.prepare`                                              | Waren Konfiguration, Laden des Zustands und Vorbereitung der Ausführungsumgebung erfolgreich? |
| `harness_ui.finalize`                                             | Wurden die Ausführungsumgebung abgeschlossen und die Fortsetzung gespeichert?                 |
| `a13n.phase.step`                                                 | Welcher Schritt der Vorbereitung oder des Abschlusses ist fehlgeschlagen?                     |
| `a13n.ui.continuation.status`                                     | Wurde eine Fortsetzung für den nächsten Run ausgewählt?                                       |
| Skill-Übersichten am Haupt-Span des Vorgangs und an `harness.run` | Welche Skills waren im Thread verfügbar und welche wurden gelesen?                            |

Ist eine Antwort sichtbar, der App-Vorgang aber fehlgeschlagen, prüfe den Abschluss, bevor du die Aufgabe wiederholst. Der Harness-Run kann erfolgreich sein, auch wenn das Speichern fehlschlägt. Der Span erfasst, wann `SKILL.md` gelesen wurde. Prüfe die anschließenden Tool-Aufrufe und Ausgaben, um zu sehen, wie der Agent die Anleitung umgesetzt hat.

## Erfasste Inhalte und Grenzen

Wähle die Richtlinie zur Inhaltserfassung vor dem Export echter Gespräche:

| `A13N_HARNESS_TRACE_CONTENT` | Erfasste Inhalte                                                                             |
| ---------------------------- | -------------------------------------------------------------------------------------------- |
| `none`                       | Strukturdiagnose ohne normale Ausführungsinhalte                                             |
| `standard`                   | Aktuelle Eingabe und endgültige Ausgabe an Haupt-Spans sowie native Modell- und Tool-Inhalte |
| `full`                       | Standardinhalte sowie vorgelagerte Binärdaten und Anfrageparameter                           |

Ein- und Ausgabe der Haupt-Spans sind auf je 8 KiB begrenzt. Prüfe bei fehlenden oder unvollständigen Werten `a13n.input.capture`, `a13n.output.capture` und Kürzungsmarker. Haupt-Spans beschreiben native Medien, ohne Binärdaten, den vollständigen Verlauf, Zugangsdaten, unverarbeitete Ausnahmen oder Checkpoint-Inhalte zu kopieren. Vorgelagerte Modell- und Tool-Spans wenden eigene Erfassungsregeln an. Selbst unter `none` können Ausnahmen, Agent-Beschreibungen, Metadaten und Tool-Schemas erscheinen. Berücksichtige bei der Wahl der Export-Richtlinie das [Tracing in Harness](../a13n-harness/observation.md).

Beim Beenden leert die App ihren eigenen Exporter, nachdem laufende Arbeit und beteiligte Komponenten abgeschlossen sind. Sie tut das außerhalb der Event-Loop und innerhalb ihres Wartebudgets. Der Export erfolgt nach Möglichkeit. Für das Fortsetzen maßgeblich bleibt der lokal gespeicherte Thread-Zustand.
