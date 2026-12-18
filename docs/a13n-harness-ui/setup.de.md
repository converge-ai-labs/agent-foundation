---
title: Deinen ersten Agenten einrichten
description: Verbinde ein Modell per Abo oder API-Schlüssel, wähle Full Control oder Sandbox und führe deine erste Repository-Aufgabe in Harness UI aus.
---

Nach dieser Anleitung hast du einen Agenten, der auf eine Nachricht antworten kann. Dafür brauchst du eine [installierte Harness UI](installation.md) und entweder ein unterstütztes Modell-Abo oder einen API-Schlüssel eines Anbieters.

Starte Harness UI in dem Verzeichnis, in dem du arbeiten willst:

```console
cd your-repository
a13n-harness-ui
```

Ersetze `your-repository` durch dein Verzeichnis. Der Einrichtungsassistent öffnet sich, wenn der Standard-Agent fehlt oder ihm kein Model zugewiesen ist. Wenn du bereits einen Agenten eingerichtet hast und den Assistenten erneut starten willst, beende die Terminaloberfläche und führe `a13n-harness-ui setup` in deiner Shell aus. Für die Einrichtung in der WebUI öffne den Anmeldelink, den `a13n-harness-ui webui` ausgibt, und folge dem Assistenten dort.

## 1. Ein Model verbinden

Ein **Model** ist eine gespeicherte Verbindung zu einem Modellanbieter. Wähle für die erste Sitzung eine der folgenden Möglichkeiten:

- **Abo:** Wähle ChatGPT, Codex, Grok oder GitHub Copilot. Verwende ein erkanntes Konto oder folge den angezeigten Anmeldeanweisungen. Schließe die Anmeldung ab, wenn du gleich eine Antwort testen willst.
- **API-Schlüssel:** Wähle den Anbieter oder das Protokoll und gib deinen Schlüssel in das verdeckte Eingabefeld des Assistenten ein. Gib bei einem eigenen Endpunkt auch die API-Basis-URL an und wähle das Protokoll, das der Endpunkt unterstützt.

Harness UI speichert einen hier eingegebenen API-Schlüssel getrennt von der YAML-Datei des Models. Wenn du Zugangsdaten bereits verwaltest, gib `env:OPENAI_API_KEY` ein, um eine Umgebungsvariable zu lesen, oder `key:key-primary`, um einen gespeicherten Schlüssel zu verwenden. Die Umgebungsvariable muss für den Prozess verfügbar sein, der Harness UI startet. Gib Schlüssel ausschließlich in das dafür vorgesehene Feld ein, nie in eine Chatnachricht.

Du kannst die Verbindung jetzt konfigurieren und dich später mit `a13n-harness-ui login <provider>` anmelden. Die [Anleitung zur Authentifizierung](models-and-authentication.md#subscription-login-and-api-keys) erklärt für jeden Anbieter, wie du dich anmeldest und wo die Zugangsdaten gespeichert werden.

## 2. Modell und Einstellungen auswählen

Wähle ein vorgeschlagenes Modell aus dem integrierten Katalog oder gib seine API-Modell-ID ein; Groß- und Kleinschreibung zählen. Prüfe nach dem Speichern mit einem Testprompt, ob dein Konto das Modell nutzen darf. Neue OpenAI-API-Models starten sowohl bei Responses als auch bei Chat Completions mit GPT-6.2 Sol. Für OpenAI Responses und Codex steht auch GPT-6.3 Astra zur Auswahl. Bereits gespeicherte Models behalten ihre Einstellungen.

Übernimm für die erste Sitzung die vorgeschlagenen Modelleinstellungen, sofern du keine besonderen Anforderungen hast. Die [Budgets für Reasoning und Kontext](models-and-authentication.md#context-and-modality-policy) kannst du später ändern. Bei einer Codex-Verbindung fordert **Fast** eine Verarbeitung mit höherer Priorität an. Diese hängt von der Kapazität des Anbieters ab und kann zusätzliches Kontingent beanspruchen.

Bei der Einrichtung per API-Schlüssel kannst du optional ein **Shell review model** auswählen, das Shell-Befehle prüft. Überspringe die Auswahl, wenn du keine Prüfung möchtest. Die Auswahl legt ein separates Model an, das denselben Endpunkt und dieselbe Schlüsselreferenz verwendet. Jede Prüfung löst eine zusätzliche Modellanfrage aus. Die Prüfung von Shell-Befehlen und die Isolierung der Ausführung sind getrennte Einstellungen.

## 3. Ausführungsberechtigungen wählen

Die Auswahl bestimmt, welche Berechtigungen Datei- und Befehls-Tools haben:

| Auswahl          | Verwendung und Wirkung                                                                                                                                                            |
| ---------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Full Control** | Tools nutzen die Dateisystem- und Netzwerkberechtigungen deines Host-Kontos. Die direkte Ausführung erfordert keinen Envd-Download.                                               |
| **Sandbox**      | Der Assistent richtet die lokale Isolierung ein und prüft vor dem Speichern die Voraussetzungen. Bei einer fehlgeschlagenen Prüfung wechselt der Assistent nicht zu Full Control. |

Lies die [Plattformanforderungen](environments-and-projects.md#execution-permissions), wenn du Sandbox wählst. Unter Windows kommt die experimentelle native MXC-Isolierung zum Einsatz.

Im Terminal speichert der Assistent die Konfiguration, sobald du alle Optionen gewählt hast. Warte in der WebUI, bis die Prüfungen unter **Workspace** abgeschlossen sind, und wähle **Save and start chatting**. Bei der Vorbereitung der Sandbox kann der Assistent Envd herunterladen und prüfen. Den Fortschritt und eventuelle Fehler siehst du neben der Ausführungsoption und in der Fußzeile. Du kannst die Vorbereitung abbrechen oder eine fehlgeschlagene Prüfung wiederholen.

Eine Project-Datei ist dafür nicht nötig. Das Terminal verwendet sein Startverzeichnis und wählt ein Project mit einem Basisverzeichnis aus oder legt es an, sobald du den ersten Prompt sendest.

## 4. Eine Antwort testen

Nach der Ersteinrichtung im Terminal öffnet sich die Eingabe für einen neuen Chat. Wenn du den Assistenten mit `setup` gestartet hast, kehrst du stattdessen zur Shell zurück. Starte dann `a13n-harness-ui` erneut. In der WebUI öffnet sich nach dem Speichern ein leeres Gespräch. Eine Modellanfrage erfolgt erst mit der ersten Nachricht.

Sende eine Nachricht, für die der Agent keine Datei- oder Shell-Tools braucht:

```text
Reply with one short greeting. Do not use tools.
```

Wenn du eine Antwort erhältst, kann das gewählte Model eine Anfrage verarbeiten. Probiere als Nächstes eine Aufgabe aus, die nur lesend auf dein Repository zugreift:

```text
Read the README and summarize what this project does. Do not modify files.
```

Wenn die Begrüßung ausbleibt, überprüfe zuerst die Modell-ID und die Authentifizierung. Wenn die Begrüßung funktioniert, die Dateiaufgabe aber scheitert, prüfe das Arbeitsverzeichnis und die [Berechtigungen der Ausführungsumgebung](environments-and-projects.md). Die [Anleitung für den Alltag](everyday-use.md) erklärt, wie du nachfasst, laufende Arbeit stoppst und gespeicherte Gespräche öffnest.

## Gespeicherte Konfiguration prüfen

Beende die Terminaloberfläche, bevor du diese Shell-Befehle ausführst:

```console
a13n-harness-ui config path
a13n-harness-ui config show --format json
a13n-harness-ui config validate
```

`config path` zeigt die ausgewählten Konfigurations- und Datenpfade. Die YAML-Hauptdatei enthält die Standardwerte; in den benachbarten Verzeichnissen `models/` und `agents/` liegen die Model- und Agent-Ressourcen. `config validate` prüft die Dateien und Referenzen. Eine Modellanfrage prüfst du separat wie oben beschrieben.

Der Assistent trägt dein gewähltes Chat-Model in `agent_creation.allowed_models` ein. Er setzt kein festes Standardmodell, damit dynamische Sub-Agenten das Model des aktuellen Chats übernehmen. Öffne **Settings → Agents**, um die Regeln über **New chats & workers**, **Subagents** oder **Allowed models** zu ändern.

**Eine bestehende Installation aktualisieren.** Prüfe **Settings → Agents → Allowed models**. Die alten Schlüssel `subagents.dynamic.allowed_models` und `subagents.dynamic.default_model` gehören jetzt unter `agent_creation` auf der obersten Ebene. Beim Laden bestehender YAML-Dateien übernimmt Harness UI die alten Werte automatisch und meldet die veralteten Schlüssel. Widersprechen sich alte und aktuelle Werte, schlägt das Laden fehl. Wenn du in der WebUI die Model-Auswahl für neue Chats, Worker und Sub-Agenten speicherst, migriert die WebUI die Einstellungen automatisch zu `agent_creation`. Ohne `agent_creation.allowed_agents` sind alle konfigurierten nativen und ACP-Agenten zugelassen. Eine explizit leere Liste hindert Agenten daran, Chats und Worker anzulegen. Ist `agent_creation.allowed_models` leer, verwenden neue Chats und Worker das Model ihres konfigurierten Agenten; Sub-Agenten können das Model des aktuellen Gesprächs nutzen. Aktiviere die dynamische Erstellung, um `spawn_subagent` zuzulassen; sein Standard-Model ist optional. Entferne `run_thread` und `steer_thread` aus `tools`, falls eine Agent-Konfiguration sie explizit freigibt. Die veralteten Einträge verhindern das Laden der Konfiguration. Füge `send_thread_message` nur hinzu, wenn du sowohl inaktive Threads starten als auch aktive Threads durch Nachrichten steuern willst. Wenn du ein Model bisher über `webui.sidekick` ausgewählt hast, wähle es hier aus und entferne die alte Einstellung. Der Konfigurationsloader protokolliert den alten Feldnamen, wenn er ihn findet.

## Eine weitere Verbindung oder einen weiteren Agenten hinzufügen

Sobald der erste Agent funktioniert, kannst du in der Shell einen dieser Befehle verwenden:

```console
a13n-harness-ui add model
a13n-harness-ui add agent
```

`add model` legt ein wiederverwendbares Model an und kann anschließend den separaten Assistenten für einen Agenten öffnen. Mit `add agent` kannst du ein vorhandenes Model auswählen oder ein neues anlegen und dann den Agenten benennen. Wenn du ein vorhandenes Model verwendest, speichert der Agent eine Referenz. Das Model selbst wird weder kopiert noch geändert. Bestehende Standardwerte und Gespräche behalten ihre Auswahl.

Im Terminal wechselst du mit `/agent` den gesamten Agenten. Mit `/model` änderst du das Model für das aktuelle Project und behältst die Anweisungen und Tools des Agenten bei. `/model default` setzt diese Auswahl zurück. Für Änderungen direkt in den Dateien siehe die [Konfigurationsbeispiele](configuration-recipes.md).

## Erweiterte Einrichtung

Führe `a13n-harness-ui setup --advanced` aus, wenn du bei der Einrichtung auch Kontext, Reasoning, Shell-Befehlsprüfung, Sub-Agenten und Anweisungen konfigurieren willst. Die Einstellungen kannst du anschließend in YAML bearbeiten.

Die normale Einrichtung umfasst drei integrierte Sub-Agent-Rollen. Sie übernehmen das Model des übergeordneten Agenten. Bei der erweiterten Einrichtung kannst du alle oder keine dieser Rollen aktivieren; später kannst du über `subagents.include` einzelne Rollen auswählen. Für den Import von Codex- oder Claude-Code-Rollen gibt es den separaten Ablauf über `/import`.

Wenn du die Prüfung von Shell-Befehlen auswählst und dafür noch keine Einstellungen vorhanden sind, richtet der Assistent die Prüfung beim Start von Shell-Befehlen ein und verlangt bei der Risikostufe `extra_high` eine Freigabe. Bei der Einrichtung per API-Schlüssel bleibt die Kurzfunktion ohne ausgewähltes Prüfmodell deaktiviert. Die Codex-Einrichtung legt ein separates Prüfmodell an und aktiviert die Verknüpfung mit Guardian-Credits. Bestehende Einstellungen für die Prüfung bleiben unverändert. Wie du das Prüfmodell oder die Regeln änderst, steht unter [Shell-Befehlsprüfung](configuration-recipes.md#configure-shell-review).

Der Assistent speichert die bekannten Medieneingabeformate der gewählten Route. Prüfe bei einem eigenen Endpunkt, welche Bild-, Audio- oder Videoeingaben er tatsächlich unterstützt, bevor du sie aktivierst. Siehe [Eingaberichtlinien für Models](models-and-authentication.md#context-and-modality-policy).

## Einrichtung abbrechen oder wieder aufnehmen

Im Terminalassistenten navigierst du mit den Pfeiltasten nach oben oder unten und bestätigst mit Enter. Du kannst auch die Nummer einer Option eingeben. Mit Esc gehst du zurück, mit Strg+C oder Strg+D brichst du ab. Wenn du die Ersteinrichtung abbrichst, kehrst du zur Shell zurück.

Abgeschlossene Anmeldungen und gespeicherte Schlüssel bleiben nach dem Abbruch verfügbar. Wenn das Speichern mehrerer Dateien fehlschlägt, prüfe vor einem erneuten Versuch die Pfade in der Fehlermeldung. Alte Verzeichnisse nach dem Muster `.a13n-harness-ui-setup-recovery-*` bleiben unverändert.
