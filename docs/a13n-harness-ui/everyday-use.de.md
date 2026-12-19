---
title: Die TUI nutzen
description: Navigiere im Terminal durch Codebasen, gib dem Agenten Hinweise, hänge Dateien an, prüfe Tool-Freigaben und setze gespeicherte Arbeit fort.
---

Starte nach der [Einrichtung](setup.md) die Terminaloberfläche (TUI) von Harness UI in einem Repository-Verzeichnis:

```bash
a13n-harness-ui
```

Prüfe mit `/status`, welcher Agent, welches Model und welcher Workspace aktiv sind. Gib dann eine Aufgabe ein. Mit **Ctrl+O** blendest du vollständige Tool-Argumente, Ausgaben und Diffs ein oder aus.

## Eingabefeld, Tastenkürzel und Umschalter

Was **Enter** auslöst, hängt vom aktuellen Zustand des Runs ab:

| Zustand                | Enter                                                              | Kürzel für Eingabe und Ansicht                                                                                                                           |
| :--------------------- | :----------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Bereit**             | Sendet deinen Entwurf als neuen Gesprächsschritt.                  | **Ctrl+J** / **Alt+Enter**: Zeilenumbruch; **Ctrl+G**: Entwurf in `$VISUAL`/`$EDITOR` bearbeiten; **Tab**: Autovervollständigung; `$`: Skill-Auswahl     |
| **Agent arbeitet**     | Gibt dem Agenten per Steering einen Hinweis für den laufenden Run. | **Ctrl+O**: Tool-Details ein-/ausblenden; **F2**: Aufgabenleiste ein-/ausblenden; **Ctrl+C**: Run abbrechen; **Ctrl+End**: zur neuesten Ausgabe springen |
| **Entscheidung offen** | Bestätigt die Auswahl in der aktiven Frage- oder Freigabekarte.    | **Ctrl+T** / `/history`: vollständiger Verlauf; **Alt+E**: eingeklappten eingefügten Text prüfen (`> 1,000` Zeichen); **Ctrl+D** / `/exit`: beenden      |

Wechsle Model und Reasoning-Stufe direkt im Gespräch oder prüfe den aktuellen Laufzeitzustand. Alle Befehle findest du in der [Befehlsreferenz](command-reference.md):

| Aufgabe                       | Befehl                                                                       |
| :---------------------------- | :--------------------------------------------------------------------------- |
| **Agent oder Model wechseln** | `/agent <agent-id>`, `/model <model-id>`, `/model default`                   |
| **Reasoning und Tempo**       | `/thinking`, `/pro on\|off\|reset`, `/fast on\|off\|reset`                   |
| **Laufzeit prüfen**           | `/status`, `/environment`, `/subagents`, `/ps`, `/notes`, `/usage [details]` |
| **Ansicht und Entwürfe**      | `/theme auto\|dark\|light`, `/mouse on\|off`, `/recover`                     |

## Freigaben und Fragen

In einem gespeicherten Chat übernehmen `/model`, `/thinking`, `/fast` und `/pro` deine Auswahl auch für spätere Runs. Mit `/model default` folgst du wieder dem Model des Agenten. Ein neuer Chat verwendet das zuletzt für das Project gespeicherte Model.

Asynchrone Fragen erscheinen als Hinweis am Eingabefeld, während der Agent weiterarbeitet. Öffne die Karte mit **F3**, **Alt+Q** oder `/questions`. Sind mehrere Anfragen offen, wähle eine aus der Liste.

- Mit **Up/Down** markierst du eine Option, mit **Space** schaltest du sie bei einer Mehrfachauswahl um und mit **Tab** gibst du eine eigene Antwort ein. **Enter** bestätigt die Antwort und führt zur nächsten Frage. Die letzte Bestätigung sendet die Antworten auch während eines Runs.
- In der Auswahl wechselst du mit **Left/Right** zwischen Fragen und mit **Ctrl+P/Ctrl+N** zwischen Anfragen. **Esc** bringt dich aus dem Editor zurück zur Auswahl und klappt danach die Karte ein. Auch **Ctrl+C** klappt sie ein. Dein Chat-Entwurf und noch nicht abgeschlossene Antworten bleiben erhalten.
- Mit **Ctrl+X** verwirfst du die Anfrage, ohne den Agenten zu wecken. Für Skripte zeigt `/questions list` offene Anfragen an. Von dort kannst du den Befehl zum Antworten kopieren.

Tool-Freigaben und Fragen im Modus `sync` halten die Ausführung an und öffnen eine Entscheidungskarte:

- **Tool-Freigaben:** Prüfe den Tool-Namen, die Argumente und die Risikobeschreibung. Wähle dann **Approve once**, **Deny** oder **Deny with reason**. Beim Ablehnen mit Begründung kannst du dem Model Hinweise geben, damit es seinen Plan anpasst.
- **Strukturierte Fragen:** Markiere die Auswahl mit **Up/Down**, schalte Optionen bei Mehrfachauswahl mit **Space** um und bestätige mit **Enter**. Mit **Tab** kannst du eine eigene Antwort eingeben.

Passe die mitgelieferten Interaktionseinstellungen in der Haupt-YAML oder der YAML des Projects an und prüfe sie mit `a13n-harness-ui config validate`:

```yaml
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  interaction_timeout_seconds: 120
  enable_codeact: true
```

## Anhänge, gespeicherte Threads, Goals und Host-Shell

- **Dateien und Screenshots anhängen:** Verwende `/attach "path/to/file"` oder füge Bilder aus der Zwischenablage mit **Ctrl+V** oder `/paste-image` ein. Arbeitsdateien des Threads liegen unter `attachments/` (bleibt über Gesprächsschritte hinweg erhalten), `tmp/` (steht auch in späteren Schritten zur Verfügung) und `tmp/tool-results/` (wird nach Abschluss des Runs bereinigt).
- **Frühere Gespräche fortsetzen:** Mit `/resume` durchsuchst du Threads (**Up/Down**, **PageUp/PageDown**, **Ctrl+A** für alle Projects, **F2** zum Umbenennen, **Enter** zum Laden).
- **Autonome Goals über mehrere Gesprächsschritte:** Stelle einem länger laufenden Ziel `/goal` voran. Der Agent arbeitet dann über mehrere Schritte daran und überprüft die Erfüllungskriterien:
  ```text
  /goal Refactor the database connection pool, run the test suite, and resolve any regressions.
  ```
- **Direkte Befehle in der Host-Shell:** Stelle dem Befehl `!` voran (etwa `!git status` oder `!pytest -q`). Er läuft sofort in deiner lokalen Shell und verbraucht keine Modell-Tokens.
