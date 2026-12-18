---
title: Live-Sprachmodus
description: Richte den Sprachchat mit Codex-Abonnement in der WebUI ein, koordiniere Aufgaben über den Live-Thread und höre Ergebnisse, während die Arbeit weiterläuft.
---

Im **Live-Sprachmodus** kannst du per bidirektionalem WebRTC-Audio mit einem Agenten sprechen, während du die WebUI nutzt. Codex Live führt das Gespräch. Ein dauerhaft gespeicherter Live-Thread übernimmt delegierte Aufgaben oder koordiniert die Arbeit in anderen Threads. Wenn du die Sprachverbindung beendest, laufen die Aufgaben weiter. Prüfe die Ergebnisse jeweils in dem Thread, der die Aufgabe bearbeitet hat.

## Live aktivieren

Konfiguriere ein [natives Model mit Codex-Abonnement](models-and-authentication.md#codex-model-example) und melde dich mit einem Konto an, das Zugriff auf Codex Live hat. Öffne die WebUI über HTTPS oder `localhost` in einem Browser mit Mikrofonunterstützung.

1. Öffne **Settings → Chats → Live voice** (`/settings/chats#live`) und aktiviere **Live**.
2. Klappe **Voice settings** auf und wähle ein vorhandenes **Codex model** aus. Live benötigt `authentication.kind: codex_subscription`.
3. Wähle eine unterstützte Stimme wie `cove` oder `juniper`. Lege unter **Workspace files** fest, ob der Live-Ausführer Dateien in seinem eigenen Workspace lesen und bearbeiten darf.
4. Speichere die Einstellungen und klicke auf **Open Live** oder öffne **Live** im Workspace-Menü.
5. Klicke auf **Start voice** und erlaube den Mikrofonzugriff. Warte auf **Connected** und sprich wie gewohnt. Du kannst die gesprochene Antwort unterbrechen.
6. Probiere eine kurze Anfrage, etwa: *„Lege eine Aufgabe an, um die letzten Änderungen in meinem Project zu prüfen.“* Prüfe die Untertitel und höre dir die Antwort an.
7. Klicke in der Workspace-Kopfzeile auf **Stop** oder auf der Live-Seite auf **Stop voice**, um das Gespräch zu beenden.

Du kannst Live auch in der Hauptdatei `a13n-harness-ui.yaml` konfigurieren:

```yaml title="a13n-harness-ui.yaml"
live:
  enabled: true
  model: model-codex
  voice: cove
  files_enabled: true
  instructions: "Keep spoken answers concise and natural."
```

Ersetze `model-codex` durch die ID deines vorhandenen Models mit Codex-Abonnement und führe `a13n-harness-ui config validate` aus. Das gewählte Model treibt den Live-Ausführer an und bestimmt die Abonnement-Kontogruppe für die Sprachverbindung. Die Sprache nutzt das Laufzeitprofil von Codex Live. Das Mikrofon bleibt nach dem Speichern der Einstellungen und Öffnen der Live-Seite aus, bis du auf **Start voice** klickst.

## Sprechen und arbeiten

Anfragen, die Tools, Dateien, Project-Wissen oder Koordination brauchen, gehen an den Live-Thread. Ist er inaktiv, startet er einen Run. Läuft bereits ein kompatibler Run, übergibt er ihm die zusätzlichen Anweisungen.

1. Beschreibe die Aufgabe und nenne das Ziel-Project oder den Ziel-Thread, wenn die Arbeit zu einem bestehenden Project gehört.
2. Der Live-Ausführer nutzt Notizen, Aufgaben, Thread-Zusammenarbeit, optionale Workspace-Dateien und, soweit aktiviert, den globalen dateibasierten Speicher. Sein Workspace ist `<configuration-directory>/live-workspace`. Project, Shell, MCP-Server, Plugins, Skills, CodeAct und die Sub-Agent-Auswahl des Standard-Agent übernimmt er nicht. Für weitergehende Arbeit koordiniert er andere Haupt-Threads oder Koordinatoren mit den nötigen Tools.
3. Klicke auf **Open tasks & decisions**, um den Live-Thread zu öffnen, den Koordinationsfortschritt zu prüfen und offene Entscheidungen zu treffen. Für Details zur Ausführung und zu den Ergebnissen öffnest du den Thread der delegierten Aufgabe.
4. Du kannst beim Sprechen im selben WebUI-Tab weiternavigieren. Die Anzeige **Microphone on** und die Schaltfläche **Stop** bleiben in der Kopfzeile sichtbar.
5. Beende die Sprachverbindung, wann du möchtest. Wenn du auch eine laufende Aufgabe stoppen willst, brich sie separat in ihrem Thread ab.

Pro App-Prozess kann ein Browser die Sprachverbindung halten. Das Gespräch endet, wenn du die Seite neu lädst, die WebUI verlässt oder die Verbindung abbricht. Klicke erneut auf **Start voice**, um dich wieder zu verbinden. Hast du während eines Gesprächs die Live-Einstellungen geändert, starte die Sprachverbindung vor der nächsten Aufgabe neu.

## Ergebnisse und Berichte

Speichert der Live-Ausführer ein erfolgreiches Ergebnis, geht der abschließende Text als Grundlage für eine gesprochene Antwort an Codex Live. Offene Entscheidungen verweisen dich auf den Live-Thread. Teilausgaben, interne Überlegungen und Tool-Aktivitäten werden nicht automatisch vorgelesen.

Andere Haupt-Threads und Koordinatoren können mit dem Thread-Nachrichten-Tool an ein aktives Gespräch berichten:

```python
send_thread_message(
    thread_id="live",
    message="The requested unit tests passed. Review the results in this Thread.",
    kind="report",
)
```

- `kind="report"` sendet Text mit Quellenangabe als Kontext für eine gesprochene Rückmeldung an das Sprachmodell.
- `kind="task"` übergibt Arbeit an den Live-Ausführer, sofern sein aktueller Ausführungszustand und offene Entscheidungen das erlauben.
- Verwaltete Worker und untergeordnete Threads berichten über den Thread oder Koordinator, dem sie zugeordnet sind. Sie können Live nicht direkt adressieren.
- Ist die Sprachverbindung offline, wird die Nachricht mit `live_offline` übersprungen. Eine erneute Verbindung spielt sie nicht nach; die Ergebnisse bleiben im ursprünglichen Thread abrufbar.

Fertige Sprachtranskripte werden getrennt vom Aufgabenverlauf gespeichert. Ein neues Gespräch kann kürzlich gespeicherte Gesprächsbeiträge als Kontext nutzen. Das vollständige Ergebnis einer Aufgabe findest du in ihrem ursprünglichen Thread.

## Datenschutz und Verbindungsfehler

Audio läuft direkt zwischen deinem Browser und OpenAI über verschlüsseltes WebRTC. Harness UI steuert die Verbindung, Untertitel und Aufgabendelegation. Die Zugangsdaten des Abonnements bleiben im Backend. OpenAI verarbeitet Sprache und den bereitgestellten Gesprächskontext. Dateiinhalte, die der Ausführer liest, können in seine Modellanfragen einfließen. Für gesprochene Antworten übermittelte Aufgabenergebnisse fließen in den Sprachkontext ein. Berücksichtige das bei Datei- und Aufgabenberechtigungen.

| Häufiges Problem                                 | Lösung                                                                                                      |
| ------------------------------------------------ | ----------------------------------------------------------------------------------------------------------- |
| **Start voice ist deaktiviert**                  | Aktiviere Live unter **Settings → Chats → Live voice** und wähle ein Model mit Codex-Abonnement.            |
| **Mikrofonzugriff ist blockiert**                | Erlaube den Mikrofonzugriff und verwende HTTPS oder `localhost`.                                            |
| **Ein anderer Browser hält die Live-Verbindung** | Beende die Sprachverbindung im aktiven Tab, bevor du sie in einem anderen Browser oder Tab startest.        |
| **Codex lehnt die Verbindung ab**                | Prüfe das gewählte Abonnementkonto, seinen Zugriff auf Codex Live und die Verbindung zu ChatGPT und OpenAI. |
| **Die Stimme wird nicht unterstützt**            | Wähle eine aktuelle Stimme wie `cove`. Die früheren Werte `marin` und `cedar` können kein Gespräch starten. |
| **Die Verbindung wurde unterbrochen**            | Prüfe die Netzwerkverbindung und starte das Gespräch manuell neu.                                           |
| **Eine Aufgabe erfordert eine Entscheidung**     | Klicke auf **Open tasks & decisions** und triff die offene Entscheidung im Live-Thread.                     |
| **Audio ist während einer Aufgabe abgebrochen**  | Prüfe die Aufgabe in ihrem Thread. Die Ausführung läuft weiter, wenn die Sprachverbindung endet.            |
