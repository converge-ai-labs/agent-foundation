---
title: Protokollierung
description: Konfiguriere beim Anwendungsstart einmalig strukturierte JSON-Logs oder Konsolen-Logs und verknüpfe Logeinträge mit a13n-logging über Korrelationsfelder im Kontext.
---

Mit `a13n-logging` schreibst du Python-Logs ins Terminal, an einen JSON-Collector oder in eine rotierende JSON-Datei. Konfiguriere die Ausgabe am Einstiegspunkt des Programms und verwende in der gesamten Anwendung Logger mit Namensräumen.

## Beispiel lokal ausführen

1. Installiere das Paket in einer Anwendung mit Python 3.13 oder neuer: `uv add a13n-logging`.
2. Speichere den folgenden Code als `logging_example.py`.
3. Führe `uv run python logging_example.py` aus.

```python
from a13n_logging import LogFormat, configure_logging, get_logger, log_context

configure_logging(log_format=LogFormat.json, logger_names=("my_application",))
logger = get_logger("my_application.jobs")

with log_context(job_id="job-example"):
    logger.info("job_started", extra={"attempt": 1})
```

Auf der Standardausgabe erscheint ein JSON-Eintrag mit `message` = `job_started`, `job_id` = `job-example` und `attempt` = `1`. Der Eintrag enthält außerdem einen UTC-Zeitstempel (`timestamp`) sowie `level` und `logger`. Wechsle zu `LogFormat.pretty`, wenn du eine gut lesbare Terminalausgabe mit Rich möchtest.

## Logging am Programmeinstieg konfigurieren

Rufe `configure_logging()` einmal am Programmeinstieg auf. Gib die Namensräume der Python-Logger an, die du konfigurieren möchtest, etwa `my_application` oder `a13n_harness`. Bibliotheksmodule verwenden `get_logger(__name__)`; die Handler werden am Programmeinstieg eingerichtet.

| Schlüsselwortargument         | Standard           | Verwendung                                                                                                                        |
| ----------------------------- | ------------------ | --------------------------------------------------------------------------------------------------------------------------------- |
| `level: str`                  | `"INFO"`           | Wähle ein Standard-Loglevel. Groß- und Kleinschreibung spielen keine Rolle. Ungültige Level führen zu einem Konfigurationsfehler. |
| `log_format: LogFormat`       | `LogFormat.pretty` | Wähle den Enum-Wert `pretty` oder `json` für die Standardausgabe.                                                                 |
| `logger_names: Sequence[str]` | `()`               | Wähle die Namensräume aus. Mit der leeren Vorgabe wird kein Namensraum konfiguriert.                                              |
| `stdout: bool`                | `True`             | Schreibe Logeinträge auf die Standardausgabe.                                                                                     |
| `file: LogFile \| None`       | `None`             | Füge eine rotierende JSON-Datei hinzu. Das Format der Standardausgabe ist davon unabhängig.                                       |

Die Konfiguration wird über `logging.config.dictConfig()` sofort wirksam. Die ausgewählten Namensräume erhalten Handler und `propagate=False`. Andere Logger bleiben aktiv.

Schreibe Logs ausschließlich in eine Datei, wenn du die Standardausgabe für ein Protokoll wie MCP über stdio brauchst. Lege das übergeordnete Verzeichnis der Datei an, bevor du das Logging konfigurierst:

Mit `LogFile` legst du den Pfad der rotierenden Datei, die Größenobergrenze in Bytes und die Anzahl der Sicherungsdateien fest. Logeinträge in der Datei haben immer das JSON-Format. Das Format der Standardausgabe legst du unabhängig davon mit `LogFormat` fest.

```python
from pathlib import Path
from a13n_logging import LogFile, LogFormat, configure_logging

Path("logs").mkdir(exist_ok=True)
configure_logging(
    stdout=False,
    logger_names=("my_application",),
    file=LogFile(path=Path("logs/app.jsonl"), max_bytes=10_000_000, backups=5),
)
```

Würde die aktive Datei durch den nächsten Eintrag größer als `max_bytes`, hängt die Rotation die Endung `.1` an ihren Namen und nummeriert ältere Sicherungsdateien entsprechend um. `backups` zählt die aufbewahrten Dateien ohne die aktive Datei. `max_bytes` und `backups` müssen beide positiv sein. Gib jedem Prozess einen eigenen Logpfad. Aktiviere die Standardausgabe, eine Datei oder beides. Für andere Ziele konfigurierst du selbst einen Handler aus der Python-Standardbibliothek.

## Kontextfelder und Ausnahmen

Umschließe einen Job oder eine Anfrage mit `log_context(**fields)`, um die zugehörigen IDs in alle Logeinträge aufzunehmen, die die konfigurierten Handler verarbeiten. Im ersten Beispiel ergänzt der Block `job_id`; der einzelne Logaufruf fügt `attempt` hinzu.

In verschachtelten Kontexten überschreiben innere Felder gleichnamige äußere Felder. Explizit in `extra` gesetzte Felder und Standardattribute des Logeintrags haben Vorrang vor Kontextfeldern. Nebenläufige Tasks haben getrennte Kontexte. Tasks, die innerhalb eines Blocks starten, erben dessen Werte. Füge `a13n_logging.context.ContextFilter` zu einem eigenen Handler hinzu, damit auch dieser die Kontextfelder übernimmt.

`JsonFormatter` schreibt kompaktes JSON mit den oben gezeigten Standardfeldern sowie nicht reservierten Zusatzfeldern. Werte, die sich nicht als JSON kodieren lassen, werden mit `str(value)` umgewandelt. `PrettyFormatter` zeigt mit Rich den Logger, die Nachricht und nach Schlüssel sortierte `key=value`-Felder an.

### Detailgrad für Ausnahmen wählen

Verwende `logger.exception(...)`, wenn du die Fehlermeldung und den Traceback brauchst. Nutze `exception_details(error)`, wenn du einen Fehler anhand seines Typs und der Stellen im Aufrufstapel untersuchen möchtest, ohne Ausführungsdaten zu protokollieren:

```python
from a13n_logging import LogFormat, configure_logging, exception_details, get_logger

configure_logging(log_format=LogFormat.json, logger_names=("my_application",))
logger = get_logger("my_application.jobs")
try:
    raise ValueError("private execution payload")
except ValueError as error:
    logger.warning("job_failed", extra={"exceptions": exception_details(error)})
```

Dieser Logeintrag enthält den Typ `ValueError` und die Stellen im Aufrufstapel. Die Zeichenkette `private execution payload` bleibt ausgespart. Die Hilfsfunktion verfolgt Ursachen, verkettete Ausnahmen im Kontext und Ausnahmegruppen. Sie speichert die Indizes der übergeordneten Ausnahmen sowie verfügbare ganzzahlige Statuscodes oder `errno`-Werte. Die Grenzen liegen bei 32 Ausnahmen und 64 Stackframes pro Ausnahme. Meldungen, lokale Variablen, Quellcodezeilen und Antwortinhalte lässt sie aus. Dateipfade und Funktionsnamen bleiben sichtbar. Wähle weitere Anwendungsfelder selbst aus; die Hilfsfunktion maskiert deren Inhalte nicht.

Für eigene Handler exportiert das Paket `JsonFormatter` und `PrettyFormatter` zusammen mit den oben verwendeten Hilfsfunktionen für Konfiguration und Kontext. Harness-Traces und semantische Ereignisse findest du unter [Beobachtung](../a13n-harness/observation.md).

## Validierung

Wenn du mit einem Checkout des Repositorys arbeitest, führe die Logging-Tests im Stammverzeichnis aus:

```console
uv run --locked pytest packages/a13n-logging/tests
```

Das Logging-Paket erscheint unabhängig von Harness und Service. Weitere Informationen findest du in der [README des Pakets](https://github.com/converge-ai-labs/agent-foundation/blob/main/packages/a13n-logging/README.md) und im [Release-Modell](https://github.com/converge-ai-labs/agent-foundation/blob/main/spec/repository-model.md).
