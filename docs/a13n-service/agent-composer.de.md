---
title: Agent Composer
description: Erstelle, teste und optimiere KI-Agenten im Dialog mit Agent Composer. Hinterlege Zugangsdaten über geschützte Formulare und nutze die MCP-Tools der Plattform.
---

Mit **Agent Composer**, dem in Service integrierten Dialogwerkzeug, erstellst du KI-Agenten in natürlicher Sprache. Beschreibe, welche Aufgaben der Agent übernehmen soll, welche Tools er braucht und an welche Vorgaben er sich halten soll. Composer prüft die verfügbaren Modelle und Tools im Workspace und schlägt eine vollständige Konfiguration vor. Erst nach deiner Freigabe speichert Composer die Änderungen als unveränderliche Revision.

Composer richtet auch Anbieter und Zeitpläne ein, analysiert erfasste Modellnutzung und Kosten, verwaltet Webhooks und Zugangsdaten für ausgehende Verbindungen von Ausführungsumgebungen und untersucht Ausführungen.

## Agent Composer starten

Öffne **Ask Composer** unterhalb der Workspace-Auswahl. Der Chat erscheint neben der aktuellen Seite. Im Eingabefeld siehst du, auf welche Seite oder Ressource sich deine nächste Nachricht bezieht. Zeige mit dem Mauszeiger auf den Verweis oder wähle ihn aus, um zu sehen, welche Felder mitgesendet werden. Entferne den Verweis für eine allgemeine Frage oder wähle nach einem Seitenwechsel **Reference current page**. Unter **Run options** neben der Schaltfläche für Anhänge kannst du das Modell, die Anweisungen oder die Ausführungsumgebung für den nächsten Run ändern. Mit der ersten Nachricht beginnt eine Unterhaltung. Vor jeder weiteren Nachricht kannst du die Optionen neu wählen. Im Chatfenster kannst du Fragen beantworten, Aktionen freigeben oder ablehnen und geschützte Konfigurationsformulare ausfüllen. Sobald du alle offenen Punkte bearbeitet hast, wähle **Submit responses**, um auf derselben Seite weiterzumachen. Wenn du das Chatfenster schließt und wieder öffnest, kehrst du zur selben Unterhaltung zurück.

Füge im Chatfenster oder in einer vollständigen Agentenunterhaltung einen Screenshot in das Nachrichtenfeld ein. Neben dem Dateinamen erscheint ein Vorschaubild. Wähle das Bild oder den Dateinamen aus, um die Vorschau zu vergrößern. Du kannst das Bild allein oder zusammen mit einer Frage senden.

Um Composer zu starten, brauchst du die Berechtigung `write` für den Workspace und mindestens ein konfiguriertes, aktiviertes Modell.

1. Öffne in Console **Agents → Create with AI**.
2. Beschreibe deine Anforderungen, zum Beispiel:
   > *„Erstelle einen Agenten, der Pull Requests auf GitHub auf Sicherheitslücken prüft. Er soll die Manifeste der Abhängigkeiten prüfen, die Eingabevalidierung kontrollieren und auf fehlende Authentifizierungsprüfungen hinweisen. Nutze ein verfügbares schnelles Modell und zeige mir die Anweisungen vor dem Speichern.“*
3. Prüfe die vorgeschlagene Agentenkonfiguration in der interaktiven Karte.
4. Gib den Schreibvorgang frei. Danach speichert Composer die Konfiguration als unveränderliche erste Revision.
5. Wähle **Try agent**, um einen Test-Thread zu öffnen. Sende Beispieleingaben und prüfe, ob sich der Agent wie erwartet verhält.
6. Wenn du später etwas ändern möchtest, öffne den Agenten und wähle **Edit with AI**. Composer lädt die aktive Revision, berücksichtigt die vorhandenen Einstellungen und lässt Felder unverändert, die von der Änderung nicht betroffen sind.

## Einen Anbieter einrichten

Wenn ein Agent einen neuen Modellanbieter, eine externe MCP-Verbindung oder eine Cloud-Umgebung braucht, führt Composer dich durch die Einrichtung und hält deine Zugangsdaten aus der Unterhaltung heraus:

1. Bitte Composer, einen Anbieter einzurichten, zum Beispiel: *„Binde ein Anthropic-Konto für Aufgaben ein, die aufwendiges Reasoning brauchen.“*
2. Composer zeigt direkt im Chat eine geschützte Karte für die Anbieterkonfiguration an.
3. Gib deinen vertraulichen API-Schlüssel oder dein geheimes Token in die Karte ein und wähle **Save provider**.
4. Die Karte verschlüsselt die Zugangsdaten und übermittelt sie direkt an den Service-Endpunkt zur Anbieterverwaltung. Die Daten bleiben aus dem Prompt-Kontext des Modells, den Tool-Argumenten und dem Gesprächsverlauf heraus.
5. Sobald die Zugangsdaten gespeichert sind, erhält Composer die ID des neu registrierten Anbieters und schließt die Agentenkonfiguration ab.

## Nutzung und Kosten analysieren

Öffne **Usage**, wähle einen Zeitraum und gegebenenfalls Filter für Mitglieder oder Agenten. Wähle anschließend **Ask Composer**. Composer übernimmt diese Filter und die Zeitzone des Browsers in die neue Unterhaltung. Frage nach Gesamtsummen, Aufschlüsselungen nach Modell oder Agent, teuren Sitzungen, der Kontextnutzung oder der Anfragelatenz. Für Mitgliederstatistiken brauchst du Admin-Rechte im Workspace. Composer nennt die erfassten Modellkosten für Tokens in USD und die Zahl der Anfragen ohne Preisdaten. Anbieterrechnungen und Rechenkosten für Sandboxes rechnen die jeweiligen Anbieter separat ab.

## Webhooks und Zugangsdaten konfigurieren

Wähle **Ask Composer** unter **Settings → Webhooks** oder **Credentials**. Die Schaltfläche steht auch auf den Detailseiten zur Verfügung. Um Webhooks zu lesen oder zu ändern, brauchst du Admin-Rechte im Workspace. Für die Konfiguration von Zugangsdaten ist eine Schreibberechtigung nötig. Für die Unterhaltung brauchst du zusätzlich die Ausführungsberechtigung.

- Webhooks: Prüfe Abonnements und Zustellungen, ändere Ereignisfilter oder Endpunkte, aktiviere, deaktiviere oder lösche Webhooks und versuche endgültig fehlgeschlagene Zustellungen erneut. Die Erstellung und der Austausch des Signaturschlüssels erfolgen in einer geschützten Karte. Speichere beim Erstellen den angezeigten Signaturschlüssel im empfangenden System und wähle dann **I saved the secret**. Prüfe `webhook-signature` und filtere doppelte Zustellungen anhand von `webhook-id` heraus. Zustellungen in der Warteschlange behalten ihren ursprünglichen Endpunkt und Schlüssel.
- Zugangsdaten für Ausführungsumgebungen: Erstelle Zugangsdaten, bearbeite ihre Metadaten, rotiere oder widerrufe sie und fordere die Synchronisierung über eine geschützte Karte an. Die erlaubten Domains lassen sich nach der Erstellung nicht mehr ändern. Zugangsdaten, die eine App verwaltet, änderst du über diese App. Ein Widerruf in Service ist endgültig. Wenn auch das Token widerrufen werden soll, erfolgt dieser Widerruf beim ursprünglichen Anbieter.

Tokens und Signaturschlüssel gehen direkt von der Karte an die bestehenden Service-APIs. Composer erhält nur Status, Ressourcen-IDs und Versionen. Prüfe nach dem Speichern unter **Session application**, wie weit die Änderung übernommen wurde. Aktive Sitzungen werden asynchron aktualisiert, inaktive bei der nächsten Nutzung.

Bei einem Konflikt musst du die Ressource erneut abrufen und einen neuen Vorschlag erstellen lassen. Wenn du nicht weißt, ob Service eine Änderung gespeichert hat, prüfe die Ressourcenseite vor einem weiteren Schreibvorgang. Nachdem das Speichern bestätigt wurde, löst das erneute Absenden der Antwort in derselben geöffneten Karte die Aktion nicht erneut aus. Prüfe nach dem Neuladen, ob die Ressource bereits existiert, bevor du sie erneut erstellst.

## Verfügbare Funktionen

Composer verwendet authentifizierte MCP-Tools der Plattform. Deine Berechtigungen im Workspace bestimmen, worauf sie zugreifen können:

| Ressourcenbereich           | Was Composer erledigt                                                                                                         |
| --------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| **Agenten**                 | Agentenrevisionen erstellen, prüfen, umbenennen, mit Labels versehen und veröffentlichen; aktive Standardrevisionen festlegen |
| **Modelle**                 | Vorhandene Modelle finden, neue Modellanbieter registrieren sowie Temperatur und Tokenbudgets einstellen                      |
| **Verbindungen**            | Externe MCP-Server finden und testen, die Tool-Auswahl konfigurieren und den Verbindungszustand prüfen                        |
| **Skills**                  | Öffentliche Skill-Repositorys auf GitHub oder hochgeladene Skill-Pakete importieren und validieren                            |
| **Umgebungsvorlagen**       | Vorlagen für Docker- oder Sandbox-Container zur isolierten Codeausführung erstellen und konfigurieren                         |
| **Zeitpläne**               | Cron-Zeitpläne entwerfen, Zeitzonen einstellen, die nächsten Ausführungszeitpunkte anzeigen und Auslöser testen               |
| **Diagnose und Ausführung** | Sitzungs-Threads abfragen, Rohdaten von Ausführungsversuchen prüfen, Fehler-Stacktraces analysieren und Befunde festhalten    |

Bei jedem Schreibvorgang, etwa beim Erstellen eines Agenten, beim Aktualisieren eines Modells oder beim Speichern eines Zeitplans, muss eine Person die Änderung auf einer Karte ausdrücklich freigeben, bevor Service sie in die Datenbank schreibt.

## Über die API vorbereiten

Mit einem Workspace-API-Schlüssel kannst du Composer über die HTTP-API von Service aufrufen:

```bash
curl --fail-with-body -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/agent-composer" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -o composer.json

jq '{id, source, preset_kind, default_revision_id}' composer.json
```

Die Antwort enthält ein Agentenobjekt mit `preset_kind: "composer"` und einer zugewiesenen `id`. Über die reguläre API unter `/api/v1/sessions` kannst du diesem Agenten anschließend Nachrichten senden und damit Agenten in automatisierten Pipelines erstellen.

## Das Modell für Composer wählen

Wenn du Composer zum ersten Mal initialisierst, wählt Service ein geeignetes Modell aus deinem Workspace aus:

1. Service gleicht die konfigurierten Modelle mit der Prioritätenliste der Instanz ab, etwa mit aktuellen Spitzenmodellen für Reasoning.
2. Gibt es keine Übereinstimmung, wählt Service das erste aktivierte Modell im Workspace.

Wenn der Workspace noch kein konfiguriertes Modell hat, gibt die Initialisierung `409 conflict` zurück. Füge zuerst ein Modell hinzu.

## Regeln für den integrierten Agenten

Composer ist ein integrierter, versionierter Agent. Du kannst seine Einstellungen anpassen:

- Öffne die Agenteneinstellungen von Composer, um den Reasoning-Aufwand, die Temperatur oder die maximale Tokenzahl anzupassen.
- Wenn alle im Workspace standardmäßig dieselbe Umgebung nutzen sollen, hinterlege in den Einstellungen von Composer eine gemeinsam genutzte Instanz oder eine Vorlage. Ein Thread ohne primären Mount verwendet diese Umgebung. Composer kann Projektdateien wie `AGENTS.md` lesen. Wähle in **Run options** die Option **No primary environment**, um die Umgebung für einen einzelnen Run zu überspringen.
- Lege unter **Environment preparation** fest, wann Composer die Umgebung vorbereitet. Klappe **Default Session configuration** aus, um für neue Bindungen der primären Umgebung Optionen wie den ausgehenden Netzwerkzugriff festzulegen. Bestehende Bindungen behalten ihre gespeicherten Einstellungen.
- Ergänze im Konfigurationseditor unter **Supplemental Instructions** die Vorgaben deiner Organisation, zum Beispiel: *„Verwende für Tool-Kennungen immer snake_case.“*
- Bei der Ausführung kombiniert Service die ergänzenden Regeln mit den offiziellen Systemanweisungen.
- Wenn du den Prompt frei bearbeiten und die Änderungen nachvollziehbar halten möchtest, dupliziere Composer als vollständig eigenen Agenten in deinem Workspace.

## Das Toolset in eigenen Agenten nutzen

Die MCP-Tools der Plattform, die Composer nutzt, kannst du auch in deine eigenen Agenten einbinden. So erstellst du spezialisierte interne Meta-Agenten, etwa selbstheilende Monitoring-Bots oder Agenten zur Prüfung von Workspaces:

1. Öffne die Konfiguration deines Agenten und klappe **Advanced / Platform Features** aus.
2. Aktiviere die benötigten Toolsets, zum Beispiel `agents`, `models`, `schedules` oder `execution`.
3. Binde den integrierten Skill `platform-operations` ein, damit der Agent die üblichen Vorgaben für den Plattformbetrieb kennt.
4. Aktiviere die grundlegenden Tools zur Dateiansicht (`view`, `ls`, `glob`), damit der Agent die Schemas für den Betrieb lesen kann:

```json title="agent_config.json"
{
  "toolsets": {
    "agents": {
      "enabled": true,
      "tools": {
        "archive_agent": { "enabled": false }
      }
    },
    "models": { "enabled": true },
    "execution": { "enabled": true }
  },
  "builtin_skills": ["platform-operations"]
}
```

Aufrufe von Plattform-Tools bleiben innerhalb der Sicherheitsgrenzen der aufrufenden Identität. So bleiben die Mandanten strikt voneinander getrennt.

### Koordinatenmodus für Computer Use

Wenn dein Agent neben Plattform-Tools auch Desktop-Aufgaben automatisiert (Computer Use), lege in den Umgebungseinstellungen fest, ob Koordinaten als normierte Prozentwerte oder als absolute Pixelwerte angegeben werden.

## Wie Console den integrierten Agenten vorbereitet

Bevor du die erste Nachricht in einer neuen Unterhaltung mit Composer ohne festgelegte Revision sendest, bereitet Console die integrierte Vorlage vor, sofern du Schreibberechtigung hast. Eine aktualisierte Definition erzeugt eine neue Revision zur Auswahl. Die gewählte Standardrevision, die Modelleinstellungen und die ergänzenden Anweisungen bleiben erhalten. Wähle die neue Revision ausdrücklich aus, um ihre neuen Tools zu nutzen. Bestehende Unterhaltungen und Fortsetzungen nach ausstehenden Aufrufen behalten ihre bereits übernommene Konfiguration.

Stelle Control, Worker und Console gemeinsam bereit, bevor du die neue Definition vorbereitest. In der neuen Revision von Composer sind die Toolsets `usage`, `subscriptions` und `egress_credentials` aktiviert. Für gewöhnliche Agenten sind sie standardmäßig deaktiviert. Eine Datenbankmigration oder nachträgliche Befüllung ist nicht nötig. Ältere Programmversionen erkennen die neuen Toolset-Schlüssel möglicherweise nicht.
