---
title: Befehlsreferenz
description: Vollständige Referenz zu den CLI-Unterbefehlen, globalen Optionen und interaktiven TUI-Slash-Befehlen von a13n-harness-ui, etwa /agent, /model, /steer, /goal und /resume.
---

Shell-Befehle starten und verwalten Harness UI. Slash-Befehle steuern ein Gespräch innerhalb der TUI. Beginne mit der gewünschten Aufgabe in der Tabelle und schlage danach die genauen Argumente nach.

| Ziel                                     | Befehl                                            | Anleitung                                             |
| ---------------------------------------- | ------------------------------------------------- | ----------------------------------------------------- |
| Ersten Agent konfigurieren               | `a13n-harness-ui setup`                           | [Ersteinrichtung](setup.md)                           |
| Im Terminal chatten                      | `a13n-harness-ui`                                 | [TUI nutzen](everyday-use.md)                         |
| Im Browser chatten                       | `a13n-harness-ui webui`                           | [WebUI](webui.md)                                     |
| ACP-Editor oder -Client verbinden        | `a13n-harness-ui acp`                             | [Agent Client Protocol](agent-client-protocol.md)     |
| Einen Prompt per Skript ausführen        | `a13n-harness-ui run "PROMPT" --format json`      | [Automatisierung](automation-and-troubleshooting.md)  |
| Konfigurationsdateien finden oder prüfen | `a13n-harness-ui config path` / `config validate` | [Konfiguration](configuration.md)                     |
| Lokale Ausführung prüfen                 | `a13n-harness-ui environment status`              | [Ausführungsumgebungen](environments-and-projects.md) |
| Authentifizierung prüfen                 | `a13n-harness-ui auth status`                     | [Models und Konten](models-and-authentication.md)     |

## Aufruf in der Shell

```console
a13n-harness-ui [GLOBAL OPTIONS] [COMMAND] [COMMAND OPTIONS]
```

Setze globale Optionen vor den Befehl. So prüfst du zum Beispiel eine andere Konfiguration:

```bash
a13n-harness-ui --config ./a13n-harness-ui.yaml config validate
```

Lass `COMMAND` weg, um die TUI zu öffnen. `-h` und `--help` funktionieren auf jeder Ebene, etwa als `a13n-harness-ui run --help`. Hilfe und `--version` beenden den Prozess, bevor App, Datenbank, Model oder Ausführungsumgebung initialisiert werden.

Argumente in Großbuchstaben sind Platzhalter für deine Werte. Eckige Klammern markieren optionale Argumente. Die Tabellen unterscheiden Parser-Standardwerte von den Einstellungen aus der [Konfiguration](configuration.md).

### Globale Optionen

| Option                  | Wert                      | Wirkung                                                                                           |
| ----------------------- | ------------------------- | ------------------------------------------------------------------------------------------------- |
| `--config`              | YAML-Pfad                 | Wählt eine Konfiguration. Hauptdatei ist standardmäßig `~/.a13n-harness-ui/a13n-harness-ui.yaml`. |
| `--data-root`           | Verzeichnispfad           | Überschreibt das lokale Datenverzeichnis.                                                         |
| `--resume`              | Thread-ID                 | Öffnet ein gespeichertes Gespräch.                                                                |
| `--agent`               | Agent-ID                  | Wählt den Agenten für ein neues Gespräch.                                                         |
| `--environment-mode`    | `full-control`, `sandbox` | Wählt einen integrierten Ausführungsmodus für ein neues Gespräch.                                 |
| `--environment-profile` | Profil-ID                 | Wählt ein eigenes Ausführungsprofil für ein neues Gespräch.                                       |
| `--display`             | `concise`, `detailed`     | Überschreibt `display.mode`; die konfigurierte Vorgabe ist `concise`.                             |
| `--no-update-check`     | Schalter                  | Überspringt Update-Prüfungen in Terminal oder WebUI für diesen Aufruf.                            |
| `--version`             | Schalter                  | Gibt die installierte Version aus und beendet den Prozess.                                        |

Diese Optionen sind standardmäßig nicht gesetzt; Schalter sind aus. `--environment-mode` und `--environment-profile` schließen sich gegenseitig aus. `--resume` lässt sich nicht mit Agent-, Umgebungs- oder Titelvorgaben für ein neues Gespräch kombinieren. Setze zuerst das Gespräch fort und ändere dann die Auswahl in der TUI.

## Unterbefehle

Jede folgende Überschrift nennt einen Unterbefehl nach `a13n-harness-ui`. Wo `--format text|json` aufgeführt ist, gilt `text` als Standard. Authentifizierungs- und Plugin-Befehle können lokale Speicher ändern; auch `config`-Abfragen öffnen den Anwendungszustand.

### `webui`

Startet den Browser-Server im Vordergrund. Schließe die [Einrichtung des WebUI-Zugriffs](webui.md) ab, bevor du ihn für andere Rechner öffnest.

| Option                                                            | Standard      | Zweck                                                                                          |
| ----------------------------------------------------------------- | ------------- | ---------------------------------------------------------------------------------------------- |
| `--host ADDRESS`                                                  | `127.0.0.1`   | IPv4- oder IPv6-Adresse des Listeners.                                                         |
| `--port PORT`                                                     | `8765`        | TCP-Port von 1 bis 65535.                                                                      |
| `--apikey KEY`, `--api-key KEY`                                   | Nicht gesetzt | Überschreibt `A13N_HARNESS_UI_API_KEY`; der Wert ist in Shell-Argumenten sichtbar.             |
| `--dangerous-skip-permissions`, `--dangerously-bypass-permission` | Aus           | Deaktiviert die Web-Authentifizierung. Agent-Berechtigungen bleiben unverändert.               |
| `--share-computer` / `--no-share-computer`                        | Ein           | Gibt Host-Dateien, Git-Änderungen und Terminal unter dem Betriebssystemkonto des Servers frei. |
| `--browser-no-sandbox` / `--browser-sandbox`                      | Sandbox aktiv | Überschreibt `A13N_HARNESS_UI_BROWSER_NO_SANDBOX`.                                             |

`--no-share-computer` deaktiviert auch die Host-Browser-Seitenleiste, die Browser-Erkennung und Automatisierung. Die Host-Freigabe ist von den Agent-Berechtigungen unabhängig.

Betreibe den Browser-Host ohne Root-Rechte und mit aktiver Chromium-Sandbox. Das Abschalten der Sandbox ist eine ausdrückliche Entscheidung für einen anderweitig isolierten Host. Root wird ohne diese Wahl abgewiesen. `--browser-sandbox` stellt den Schutz wieder her, auch wenn die Umgebungsvariable ihn deaktiviert. [Eigene Pfade für Browser-Programme](configuration.md#host-browser) konfigurierst du getrennt.

### `envd update`

Aktualisiert die native Envd-Installation, ohne die App zu öffnen. Stoppe vorher alle Daemons, die die Installation verwenden. Ohne Überschreibung der ausführbaren Datei bereitet der Befehl die verwaltete Version des Python-Clients vor.

| Option              | Standard      | Zweck                                                                                               |
| ------------------- | ------------- | --------------------------------------------------------------------------------------------------- |
| `--executable PATH` | Nicht gesetzt | Aktualisiert die eigenständige ausführbare Datei unter `PATH`.                                      |
| `--version VERSION` | Nicht gesetzt | Wählt eine genaue native Version. Verwaltete Installationen bleiben an die Client-Version gebunden. |
| `--check`           | Aus           | Prüft das Update, ohne es zu installieren.                                                          |
| `--force`           | Aus           | Installiert die gewählte Version neu. Lässt sich nicht mit `--check` kombinieren.                   |

Siehe [Envd-Wartung](automation-and-troubleshooting.md#logs-updates-and-exit) für den Update-Ablauf.

### `update`

Aktualisiert die aktuelle uv-Tool-Installation sofort. Der Befehl nimmt keine weiteren Argumente an und fragt nicht erneut nach. Er startet weder die TUI noch das Setup.

### `setup`

Startet die interaktive Ersteinrichtung für Model, Kontextbudget und Ausführungsberechtigungen. Mit `--advanced` wählst du Kontext, Reasoning, Tool-Prüfung, Sub-Agents und Anweisungen ausdrücklich aus.

### `add agent`

Legt einen weiteren Agenten an und erhält bestehende Agents und Vorgaben. Mit `--advanced` passt du Reasoning, Tool-Prüfung und Anweisungen an.

### `add model`

Legt ein wiederverwendbares Model an, ohne einen Agenten anzulegen oder zu ändern. Mit `--advanced` passt du den Abonnementkontext und die Reasoning-Einstellungen an.

### `run`

Sendet einen einzelnen Prompt und beendet den Prozess nach dem Vorgang. Verwende `--format json`, wenn ein Skript Thread-ID, Status oder ein strukturiertes Ergebnis braucht.

```bash
a13n-harness-ui run "Reply with one short sentence." --format json
```

| Argument oder Option               | Standard      | Zweck                                                        |
| ---------------------------------- | ------------- | ------------------------------------------------------------ |
| `PROMPT`                           | Pflicht       | Prompt-Text; setze ihn bei Leerzeichen in Anführungszeichen. |
| `--resume THREAD_ID`               | Nicht gesetzt | Setzt einen gespeicherten Thread fort.                       |
| `--agent AGENT_ID`                 | Nicht gesetzt | Wählt einen Agenten für einen neuen Thread.                  |
| `--environment-mode MODE`          | Nicht gesetzt | Wählt `full-control` oder `sandbox` für einen neuen Thread.  |
| `--environment-profile PROFILE_ID` | Nicht gesetzt | Wählt ein eigenes Profil für einen neuen Thread.             |
| `--title TITLE`                    | Nicht gesetzt | Benennt einen neuen Thread.                                  |
| `--format text\|json`              | `text`        | Wählt das Ausgabeformat.                                     |

`run` läuft immer unbeaufsichtigt. Nutze für Arbeit mit Freigaben eine interaktive Oberfläche. `run --resume` behält das gespeicherte Project und die Wurzelverzeichnisse des Threads. Wenn eine gespeicherte Entscheidung den Start blockiert, kläre sie vor dem nächsten Versuch interaktiv.

### `acp`

Stellt [Agent Client Protocol v1](agent-client-protocol.md) über `stdin` und `stdout` unter macOS, Linux und Windows bereit. Diagnosen gehen an `stderr`.

| Option         | Standard | Zweck                                                                                                 |
| -------------- | -------- | ----------------------------------------------------------------------------------------------------- |
| `--unattended` | Aus      | Filtert Tools mit menschlicher Eingabe, statt einmalige Freigabeanfragen an den Client weiterzugeben. |
| `--setup`      | Aus      | Öffnet das interaktive `setup`, um ein Model zu verbinden. Nicht mit `--unattended` kombinierbar.     |

Die globalen Optionen `--config`, `--data-root` und `--no-update-check` stehen vor `acp`. `--resume`, `--agent`, `--environment-mode` und `--environment-profile` werden abgewiesen, da ACP die Threads über das Protokoll auswählt und konfigurierte Vorgaben für Agent und Ausführungsumgebung nutzt.

### `storage compact`

Gibt ungenutzten Platz in der lokalen SQLite-Metadatenbank frei. Beende vorher alle Harness-UI-Apps und externen SQLite-Clients, die das gewählte Datenverzeichnis nutzen. Halte freien Speicherplatz in bis zu doppelter Datenbankgröße vor.

| Option                   | Standard    | Zweck                                                                                           |
| ------------------------ | ----------- | ----------------------------------------------------------------------------------------------- |
| `--busy-timeout SECONDS` | 30 Sekunden | Maximale Wartezeit auf eine SQLite-Sperre (0–60 Sekunden). Gilt nur für das Warten auf Sperren. |

### `config path`

Gibt `configuration_path` und `data_root` aus. Der erste Wert zeigt dir die Haupt-YAML und damit den Ort ihrer benachbarten Ressourcenverzeichnisse. Akzeptiert `--format text|json`.

### `config validate`

Prüft den ausgewählten Konfigurationsbaum und meldet lokale YAML- und Schemafehler sowie Capability-Warnungen (`--format text|json`). Prüfe Anbieter- oder MCP-Verbindungen danach mit einem Test-Prompt.

### `config show`

Zeigt die angenommene Konfiguration an. Akzeptiert `--format text|json`. Ist eine Dateiänderung bei der Validierung durchgefallen, kann die aktive Generation von den aktuell gespeicherten Dateien abweichen.

### `config subagents`

Listet die im Paket enthaltenen Sub-Agents auf und zeigt, welche davon eingebunden sind. Akzeptiert `--format text|json`.

### `import subagents`

Zeigt eine Vorschau der Umwandlung externer Sub-Agent-Definitionen. Prüfe die Kandidaten, bevor du den Befehl mit `--apply` wiederholst, um die importierbaren Dateien zu schreiben.

```bash
a13n-harness-ui import subagents --product codex --scope project --project-root .
```

| Option                | Standard              | Zweck                                                     |
| --------------------- | --------------------- | --------------------------------------------------------- |
| `--product PRODUCT`   | Pflicht               | `claude-code`, `cursor` oder `codex`.                     |
| `--scope SCOPE`       | Pflicht               | `user` oder `project`.                                    |
| `--project-root PATH` | Nicht gesetzt         | Quellverzeichnis; erforderlich für den Bereich `project`. |
| `--user-home PATH`    | Dein Home-Verzeichnis | Home-Quellverzeichnis für den Bereich `user`.             |
| `--apply`             | Aus                   | Schreibt alle importierbaren Kandidaten.                  |
| `--format text\|json` | `text`                | Wählt das Ausgabeformat.                                  |

Der Import legt die konvertierten Sub-Agent-Dateien an. Wähle die gewünschten Sub-Agents in der [Agent-Konfiguration](agents-and-subagents.md) aus.

### `plugin install`

Installiert ein Content Plugin aus Git: `plugin install REPOSITORY`. Nutze `--plugin ID`, wenn das Repository mehrere Plugins enthält, und `--ref REF`, um Branch, Tag oder Commit zu wählen. Beide Optionen sind standardmäßig nicht gesetzt. Akzeptiert `--format text|json`.

### `plugin list`

Listet installierte Content Plugins und ihre bearbeitbaren Verzeichnisse auf. Akzeptiert `--format text|json`.

### `plugin uninstall`

Entfernt ein Plugin mit `plugin uninstall PLUGIN_ID`. Der Befehl löscht das Installationsverzeichnis einschließlich lokaler Änderungen ohne weitere Bestätigung dauerhaft. Sichere Änderungen vorher. Akzeptiert `--format text|json`.

### `environment list`

Listet verfügbare Modi und Profile für Ausführungsumgebungen auf. Akzeptiert `--format text|json`.

### `environment status`

Zeigt die lokale Envd-Installation und den Laufzeitzustand an. Der Befehl lädt nichts herunter, startet keinen Daemon und fordert keine Desktop-Berechtigungen an. Akzeptiert `--format text|json`.

### `environment check`

Bereitet ein integriertes Profil vor und prüft seine Einsatzbereitschaft. Der gespeicherte Standard bleibt unverändert. Bei der Vorbereitung kann die passende Envd-Version heruntergeladen werden.

```bash
a13n-harness-ui environment check --profile environment-envd
```

`--profile` akzeptiert `environment-native`, `environment-envd`, `environment-desktop` oder `environment-sandbox`. Der Standard ist `environment-envd`. Akzeptiert außerdem `--format text|json`. Exitcode `0` steht für einsatzbereit; `1` steht für eine fehlgeschlagene Vorbereitung.

Aktiviere für `environment-desktop` zunächst Computer Use in den Laufzeit-Einstellungen und starte Harness UI neu. Die Prüfung kann Betriebssystemberechtigungen auf dem Harness-Host anfordern. Siehe [lokale Envd-Einrichtung](environments-and-projects.md#manage-local-envd).

### `environment configure`

Bereitet ein Profil vor und speichert es als Standard für neue Gespräche. `--profile` ist erforderlich und akzeptiert dieselbe Auswahl wie `environment check`. Akzeptiert außerdem `--format text|json`.

Bei Erfolg gibt der Befehl `0` zurück. Bei fehlgeschlagener Vorbereitung gibt er `1` zurück und behält den bisherigen Standard. Bestehende Threads behalten ihre Auswahl. Für die Desktop-Vorbereitung gelten dieselben Voraussetzungen wie bei `environment check`.

### `doctor`

Zeigt Diagnosen zu App und Erweiterungen an. Akzeptiert `--format text|json`. Wähle anhand des gemeldeten Symptoms den nächsten Schritt in der [Fehlerbehebung](automation-and-troubleshooting.md).

### `extensions`

Listet installierte Erweiterungen und Diagnosen zu OAuth-Modellanbietern auf. Akzeptiert `--format text|json`.

### `app-sdk types`

Exportiert die TypeScript-Deklarationen des installierten App-Plugin-Browser-SDK v1: `app-sdk types DESTINATION`. Verwende `-` als Ziel, um auf die Standardausgabe zu schreiben.

```bash
a13n-harness-ui app-sdk types app-sdk-v1.d.ts
```

### `auth status`

Prüft die Model-Authentifizierung: `auth status [PROVIDER]`. Der optionale Anbieter ist `chatgpt`, `codex`, `grok`, `copilot` oder der Schlüssel eines installierten OAuth-Modellanbieters. Akzeptiert `--format text|json`.

### `auth key list`

Listet gespeicherte API-Schlüsselreferenzen auf und gibt keine geheimen Werte aus. Akzeptiert `--format text|json`.

### `auth key set`

Speichert mit `auth key set REFERENCE` einen Schlüssel, zum Beispiel mit `auth key set key-primary`. Gib den geheimen Wert in die verdeckte Eingabeaufforderung ein. Auf der Befehlszeile steht nur die Referenz.

### `auth key delete`

Löscht einen Schlüssel per `auth key delete REFERENCE`. Der Befehl fragt nach, sofern du `--yes` nicht angibst. Models, die auf den gelöschten Schlüssel verweisen, benötigen zur Authentifizierung einen Ersatz.

### `auth sources`

Listet Kontoquellen mit `auth sources PROVIDER` auf. Der Parser akzeptiert `chatgpt`, `codex`, `grok` und `copilot`. Bei Copilot kannst du Quelle und Konto wählen, bei ChatGPT die native Registrierung. Akzeptiert `--format text|json` und gibt keine Zugangsdaten preis.

### `auth select`

Ersetzt in diesem Datenverzeichnis die Zuordnung von Konto und Quelle. Führe zuerst `auth sources copilot` aus und wähle dann eine aufgeführte Anmeldung:

```bash
a13n-harness-ui auth select copilot --source native --account YOUR_GITHUB_LOGIN
```

`PROVIDER`, `--source` und `--account` sind erforderlich. `--source` akzeptiert `native` oder `copilot_cli_file`; der Host löst den Dateipfad auf. Die Anbietersyntax entspricht `auth sources`. Copilot unterstützt beide Quellen; ChatGPT nutzt `native` mit einem Registrierungsschlüssel aus `auth sources chatgpt`. Akzeptiert `--format text|json`.

### `auth logout`

Entfernt ausgewählte lokale Zugangsdaten mit `auth logout PROVIDER`. Verwende `chatgpt`, `codex`, `grok`, `copilot` oder den Schlüssel eines installierten OAuth-Modellanbieters. Bei einem Plugin wird dessen Standardkonto abgemeldet. Akzeptiert `--format text|json`.

Bei einer gemeinsam genutzten Copilot-CLI-Dateiquelle entfernt die Abmeldung auch die unterstützten Token-Felder des ausgewählten Kontos aus dieser Datei. Das wirkt sich auch auf Copilot CLI aus. Andere Konten bleiben unverändert; der Host wählt keine Ersatzquelle.

### `login`

Authentifiziert über `login PROVIDER` mit `chatgpt`, `codex`, `grok`, `copilot` oder dem Schlüssel eines installierten OAuth-Modellanbieters.

| Option                                      | Standard        | Zweck                                                          |
| ------------------------------------------- | --------------- | -------------------------------------------------------------- |
| `--allow-account-switch`                    | Aus             | Erlaubt, ein anderes gespeichertes Konto zu ersetzen.          |
| `--device-code` / `--browser`               | `--device-code` | Wählt Geräteautorisierung oder einen lokalen Browser-Callback. |
| `--method device\|browser\|manual_callback` | Anbietervorgabe | Wählt eine deklarierte OAuth-Methode.                          |
| `--format text\|json`                       | `text`          | Wählt das Ausgabeformat.                                       |

ChatGPT verwendet standardmäßig einen Ablauf mit eingefügter Callback-URL. Codex und Grok unterstützen lokale Browser-Callbacks. Copilot unterstützt nur Geräteautorisierung und verwendet standardmäßig die öffentliche Identität der Copilot-App. Abonnenten müssen keine OAuth-App registrieren. Siehe [Copilot einrichten](models-and-authentication.md#github-copilot-subscription) für Berechtigungen und Kompatibilität.

## Slash-Befehle

Gib diese Befehle ins TUI-Eingabefeld ein. Tab vervollständigt Argumente. `/help` oder `/?` zeigt die Hilfe und `/help COMMAND` Details zu einem Befehl. Starte Setup und Anmeldung aus der Shell und beantworte offene Fragen oder Freigaben über die interaktiven Auswahldialoge der TUI.

Die Tabellen gruppieren Befehle nach Aufgabe. „Bei laufender Arbeit“ bedeutet, dass der Parser den Befehl während der Ausführung zulässt. Sein Ziel muss trotzdem verfügbar sein. Während laufender Arbeit sendet Enter den Entwurf samt Anhängen als Steering-Eingabe.

### Gespräch und Eingabe

| Befehl                   | Bei laufender Arbeit | Verwendung                                                                 |
| ------------------------ | -------------------- | -------------------------------------------------------------------------- |
| `/new`                   | Nein                 | Startet ein neues Gespräch und erhält den gespeicherten Verlauf.           |
| `/btw [question]`        | Ja                   | Öffnet ein vorübergehendes Nebengespräch.                                  |
| `/resume [thread-id]`    | Nein                 | Sucht, zeigt, benennt oder öffnet ein gespeichertes Gespräch erneut.       |
| `/history`               | Nein                 | Durchsucht aufbewahrte Nachrichten; auch mit Ctrl+T verfügbar.             |
| `/notes`                 | Nein                 | Liest gespeicherte Notizen innerhalb der Anzeigegrenzen.                   |
| `/goal task description` | Nein                 | Startet zielorientierte Arbeit mit Prüfungen und begrenzten Fortsetzungen. |
| `/attach path`           | Ja                   | Fügt eine Datei oder ein Bild zum Entwurf hinzu.                           |
| `/paste-image`           | Ja                   | Liest ein Bild aus der Zwischenablage des TUI-Hosts.                       |
| `/recover`               | Nein                 | Stellt einen ungesendeten Prompt wieder her.                               |
| `/review request-id`     | Nein                 | Prüft eine offene Anfrage anhand der ausgewählten Fortsetzung.             |
| `/steer message`         | Ja                   | Sendet einen Hinweis an einen per Steering erreichbaren Hauptvorgang.      |
| `/cancel`                | Ja                   | Stoppt den aktiven Run.                                                    |
| `/quit`, `/exit`         | Ja                   | Beendet die TUI und erhält den gespeicherten Gesprächszustand.             |

`/steer` erhält die anschließende Nachricht einschließlich Anführungszeichen und Zeilenumbrüchen. Steering folgt der globalen Einstellung `input.steering_mode`: standardmäßig sofortiges Unterbrechen oder kooperative Übergabe, mit `queued` erst am nächsten sicheren Übergang. `/cancel` unterbindet auch die automatische Reaktivierung bei Tool-Abschluss bis zur nächsten Eingabe. Um ein Tool abzubrechen, nutze den separaten Abbruch dafür.

### Model und Ausführungsumgebung wählen

| Befehl                                 | Bei laufender Arbeit | Verwendung                                                                                               |
| -------------------------------------- | -------------------- | -------------------------------------------------------------------------------------------------------- |
| `/agent [agent-id]`                    | Nein                 | Wählt einen Agenten mit Model, Anweisungen und Tools.                                                    |
| `/model [model-id\|default\|defaults]` | Nein                 | Überschreibt das Model, stellt den Standard wieder her oder konfiguriert die globale Medienverarbeitung. |
| `/fast [on\|off\|ultrafast\|reset]`    | Nein                 | Stellt Fast oder Ultrafast für die aktuelle Sitzung ein.                                                 |
| `/pro [on\|off\|reset]`                | Nein                 | Wählt Pro- oder Standard-Reasoning oder übernimmt die Model-Einstellung.                                 |
| `/thinking [level]`                    | Nein                 | Wählt eine vom Model unterstützte Stufe für den Reasoning-Aufwand.                                       |
| `/environment [mode]`                  | Nein                 | Ändert die lokale Ausführung für spätere Gesprächsschritte.                                              |
| `/import`                              | Nein                 | Zeigt externe Sub-Agents vorab an und aktiviert sie bei Bedarf mit Vererbung vom übergeordneten Agent.   |
| `/config`                              | Nein                 | Findet Konfigurationsdateien.                                                                            |

`/model` merkt sich die Überschreibung für das Project. `default` entfernt die Überschreibung der Sitzung und die gemerkte Auswahl. `defaults` öffnet den globalen Editor für Medienverarbeitung mit Speichern und Abbrechen. Fast-Einstellungen gelten nur für die Sitzung.

`/thinking` und seine Autovervollständigung bieten die vom gewählten Model unterstützten Optionen an. `default` übernimmt die konfigurierten Einstellungen. Je nach Adapter stehen explizite Stufen wie `off`, `minimal`, `low`, `medium`, `high`, `xhigh` und `max` zur Wahl. Bei unbekannten Modellen wird nur `default` mit einem Hinweis angeboten. Nicht unterstützte Stufen werden abgewiesen.

`/environment` akzeptiert, soweit unterstützt, `full-control`, `envd`, `desktop` oder `sandbox`. `envd` und `desktop` bereiten erst die Laufzeit vor und ändern dann das Profil für den nächsten Gesprächsschritt im aktuellen Thread. Globale Vorgaben für neue Gespräche bleiben dabei unverändert. Bei einem Fehler bleibt die bisherige Auswahl bestehen.

### Status und Darstellung

| Befehl                                                                      | Bei laufender Arbeit | Verwendung                                                                                                         |
| --------------------------------------------------------------------------- | -------------------- | ------------------------------------------------------------------------------------------------------------------ |
| `/help [command]`, `/?`                                                     | Ja                   | Zeigt Hilfe und Tastenkürzel.                                                                                      |
| `/mode [concise\|detailed]`                                                 | Ja                   | Wechselt die Ausführlichkeit der TUI-Anzeige (`concise` oder `detailed`).                                          |
| `/theme [auto\|dark\|light]`                                                | Ja                   | Ändert das TUI-Farbschema.                                                                                         |
| `/mouse [on\|off]`                                                          | Ja                   | Schaltet das Abfangen des Mausrads um. `off` erlaubt die native Textauswahl und das Kopieren.                      |
| `/status`                                                                   | Ja                   | Zeigt Model, Kontext, Ausführungsumgebung und Abonnementnutzung an.                                                |
| `/ps`                                                                       | Ja                   | Zeigt beobachtete Prozesse und ihren letzten gemeldeten Zustand an.                                                |
| `/executions [offset\|cancel execution-id]`                                 | Ja                   | Blättert durch vorgehaltene Tool-Ausführungen oder fordert deren Abbruch an.                                       |
| `/questions [list\|answer execution-id answers-json\|dismiss execution-id]` | Ja                   | Öffnet die asynchrone Fragekarte oder die Auswahl. Unterbefehle listen Fragen auf, beantworten oder verwerfen sie. |
| `/subagents [execution-id\|next]`                                           | Ja                   | Zeigt untergeordnete Ausführungen und aufbewahrte Ausgaben an.                                                     |
| `/usage [all\|root\|subagents\|details\|subscription\|accounts\|reset]`     | Ja                   | Zeigt Thread-Nutzung, Abonnementlimits, Konten oder bestätigte Codex-Reset-Guthaben an.                            |

**F3** oder **Alt+Q** öffnet dieselbe Frageoberfläche wie `/questions` ohne Argumente, auch während eines Runs. `/questions list` gibt Ausführungs-IDs und kopierbare Antwortbefehle aus. Zum Beispiel beantwortet `/questions answer exec-id ["Option label",["First choice","Second choice"]]` zuerst eine Frage mit einfacher Auswahl und dann eine Frage mit Mehrfachauswahl. `/questions dismiss exec-id` schließt die Anfrage, ohne den Agenten zu wecken.

`/usage details` ergänzt die Zuordnung zum Run. `all`, `root` und `subagents` wählen den Nutzungsbereich. Abonnementlimits sind von Token- und Kostensummen des Threads getrennt. `/executions` liest den prozesslokalen Status, ohne Ergebnisse zu verbrauchen. `cancel execution-id` fordert den Abbruch dieser vorgehaltenen Ausführung an. Siehe [Tool-Ausführungen steuern](webui.md#tool-executions-and-immediate-steering).

## Folgenreiche Aktionen und Grenzen

| Aktion                               | Vor der Verwendung                                                                                                               |
| ------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------- |
| `plugin uninstall`                   | Sichere lokale Plugin-Änderungen. Das Löschen erfolgt sofort.                                                                    |
| `auth key delete --yes`              | Prüfe die Referenz. Die Option überspringt die Rückfrage.                                                                        |
| `update`, `envd update`              | Die Installation läuft ohne weitere Bestätigung. Bei einem Update-Hinweis installiert `a13n-harness-ui update` das neue Release. |
| `import subagents --apply`           | Prüfe zuerst die Vorschau. Der Befehl schreibt die importierten Dateien.                                                         |
| `run`                                | Läuft immer unbeaufsichtigt. Kläre offene Entscheidungen auf einer interaktiven Oberfläche.                                      |
| `webui --dangerous-skip-permissions` | Deaktiviert nur die HTTP-Authentifizierung der WebUI. Berechtigungsprüfungen der Agent-Tools gelten weiter.                      |

## Anleitungen nach Aufgabe

- [Einrichtung](setup.md): Verbinde ein Model und sende einen ersten Prompt.
- [Konfiguration](configuration.md): Finde Dateien, bearbeite Ressourcen und prüfe Änderungen.
- [Models und Authentifizierung](models-and-authentication.md): Wähle Routen und verwalte Zugangsdaten.
- [MCP](mcp.md) und [Skills und Content Plugins](skills-and-content-plugins.md): Füge Integrationen hinzu.
- [TUI nutzen](everyday-use.md): Verfasse Eingaben, prüfe den Verlauf und beantworte Entscheidungen.
- [Agent Client Protocol](agent-client-protocol.md): Verbinde Zed, JetBrains oder ACP-v1-Clients ohne Oberfläche per stdio.
- [Automatisierung und Fehlerbehebung](automation-and-troubleshooting.md): Prüfe Ergebnisse, diagnostiziere Fehler und setze gespeicherte Arbeit fort.
