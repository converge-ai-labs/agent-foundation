---
title: So betreibst du eine selbst gehostete Plattform für KI-Agenten
description: Starte a13n Service mit Docker Compose, trenne Steuerung und Worker und verfolge, wie ein Run nach einem Worker-Absturz vom Checkpoint fortgesetzt wird.
date: '2026-12-18'
authors: [a13n team]
---

Wenn du eine Plattform für KI-Agenten selbst hostest, verwaltest du die Ausführungsrichtlinien, die Zugangsdaten und den dauerhaft gespeicherten Aufgabenstatus selbst. Wo die Modellinferenz stattfindet und wo die Tools laufen, sind zwei eigene Fragen. Eine Plattform in deinem Cluster kann weiterhin Prompts an ein externes Modell senden und Befehle auf einem entfernten Rechner ausführen. Zeichne diese Datenflüsse auf, bevor du entscheidest, welche Workloads auf die Plattform gehören.

Im Open-Source-Stack von a13n steuert [Harness](/docs/a13n-harness/) in einem Python-Prozess die Schleife aus Modell- und Tool-Aufrufen. [Harness UI](/docs/a13n-harness-ui/) bietet Einzelpersonen oder kleinen Teams, deren Mitglieder einander vertrauen, einen interaktiven Workspace. [Service](/docs/a13n-service/) ergänzt eine gemeinsame API, die Console, Zugriffskontrollen für Workspaces und Worker, die unterbrochene Arbeit übernehmen können. [Den passenden Einstieg finden](/docs/overview/choose-your-path/) stellt die Bereitstellungsvarianten vor.

## Lokal eine Vergleichsbasis schaffen

Starte mit einer Unterhaltung, die nur das Modell nutzt. Damit testest du die Registrierung, das Speichern der Zugangsdaten, die Inferenz und eine Rückfrage auf Basis des gespeicherten Verlaufs, bevor mit der Sandbox weitere Berechtigungen ins Spiel kommen.

Der [Schnellstart für Service](/docs/a13n-service/get-started/) nutzt das veröffentlichte Image auf einem vertrauenswürdigen Entwicklungsrechner mit Docker Compose und `curl`. Prüfe die Compose-Datei vor dem Start: Sie bindet den Docker-Socket des Hosts ein und gibt Service damit die Kontrolle über die Docker Engine auf diesem Host.

```sh
mkdir a13n-service
cd a13n-service
curl -fL https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/deploy/docker/compose/a13n-service.yaml -o a13n-service.yaml
docker compose -f a13n-service.yaml up -d --wait --pull always
curl -fsS http://127.0.0.1:8080/readyz
```

Achte auf `"status":"ready"`. Öffne die Console unter `http://127.0.0.1:8080`. Lass den Stack nur über die Loopback-Adresse erreichbar: Wer sich zuerst registriert, erhält Administratorrechte. Initialisiere eine gemeinsam genutzte Instanz nach der Anleitung für Betreiber, bevor du sie zugänglich machst. Die mitgelieferte Compose-Datei verwendet standardmäßig `latest`. Für reproduzierbare Rollouts solltest du eine feste Version angeben.

Binde unter **Models → Add model** einen Anbieter an. Wähle unter **Agents → Create manually** das Modell aus und gib dem Agenten den Auftrag, aus Projektnotizen zwei konkrete Aufgaben herauszuarbeiten. Schick ihm über **Try agent** ein Beispiel und frag anschließend nach Details zur zweiten Aufgabe. Öffne den Thread erneut in der Console und prüfe, ob beide Dialogschritte vorhanden sind. Modellaufrufe können auf dem verknüpften Konto Kosten verursachen.

## Anfrageverarbeitung und Ausführung trennen

Der Compose-Stack läuft mit der Rolle `all`. Wenn du Service auf mehrere Hosts verteilst, platziere die `control`-Replikate hinter dem Ingress der Anwendung und betreibe die `worker`-Replikate in einem privaten Netzwerk. Beide Rollen brauchen Zugriff auf dieselbe PostgreSQL-Datenbank, dieselbe Redis-Instanz, denselben S3-kompatiblen Objektspeicher und dieselben Verschlüsselungsschlüssel. Führe die folgenden Befehle mit der [gemeinsamen Konfiguration](/docs/a13n-service/configuration/) in getrennten Containern aus:

```sh
a13n-service --config service.toml run --role control
a13n-service --config service.toml run --role worker
```

| Komponente     | Zuständigkeit                                                                                 | Was du prüfen solltest                                                                                                       |
| -------------- | --------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| Control        | API, Console, Server-Sent Events und regelmäßige Prüfungen im Hintergrund                     | Clients erreichen die vorgesehene öffentliche URL und können die Verbindung zu einem Stream wiederherstellen.                |
| Worker         | Ausführungsversuche über Harness mit zeitlich befristeter Berechtigung (Lease)                | Der Worker erreicht das Modell und die gewählte Ausführungsumgebung. Seine Health-Checks sollten nur intern erreichbar sein. |
| PostgreSQL     | Zuordnung der Eingaben, aktiver Versuch, festgeschriebener Checkpoint-Verweis und Endergebnis | Ein Ersatz-Worker sieht denselben festgeschriebenen Zustand.                                                                 |
| Objektspeicher | Daten der Checkpoints, Gesprächsprotokolle, Assets und Skill-Pakete                           | Jedes Replikat kann die in der Datenbank referenzierten Objekte lesen.                                                       |
| Redis          | Aufwecksignale und Fortschritt in Echtzeit                                                    | Überwache eine eingeschränkte Betriebsbereitschaft getrennt von Lesezugriffen auf dauerhaft gespeicherte Daten.              |

Mit mehr Workern kann das System mehr Modellaufrufe und Sandbox-Operationen gleichzeitig bearbeiten. Richte die Größe dieses Pools nach den Kontingenten der Anbieter und der Kapazität der Umgebungen aus. Zusätzliche Control-Replikate erfüllen einen anderen Zweck: Sie bedienen mehr Anfragen und halten mehr Clientverbindungen offen.

## Was bei einem Worker-Absturz mit einem Run passiert

Ein **Run** ist die logische Ausführung. Ein **Attempt** ist das zeitlich befristete Recht eines Workers, den Run voranzutreiben. Für einen gewöhnlichen textbasierten Run unterscheidet das [Ausführungsprotokoll](/docs/a13n-service/architecture/) vier Schritte:

1. **Annehmen.** Sobald der Run starten kann, ordnet Service ihm die Eingabe zu und legt die Agentenversion sowie die Ausführungseinstellungen fest.
2. **Übernehmen.** Ein Worker erhält eine verlängerbare Lease und gibt die Datenbankverbindung wieder frei, bevor er das Modell aufruft.
3. **Ausführen.** Der Worker lädt einen Checkpoint unter einem neuen Objektschlüssel hoch. Eine kurze PostgreSQL-Transaktion prüft den aktiven Attempt und setzt den Verweis auf den neuen Checkpoint.
4. **Abschließen.** Service speichert das Ergebnis, die verarbeitete Eingabe und den bis dahin angefallenen Verbrauch.

Beende in der Staging-Umgebung einen eigens für den Test gestarteten Worker abrupt, nachdem er den Checkpoint hochgeladen hat, aber bevor der Verweis aktualisiert wird. Das neue Objekt existiert bereits, maßgeblich bleibt jedoch der vorherige Checkpoint. Sobald die Lease abgelaufen ist und ein weiterer Versuch für den Run zulässig ist, kann ein Ersatz-Worker die Arbeit unter derselben Run-ID fortsetzen. Ein verspäteter Schreibzugriff aus dem alten Attempt kann den Verweis nicht mehr auf den neuen Checkpoint setzen.

Damit ist der Gesprächsverlauf geschützt. Eine Ticketing-API könnte beim Ausfall des Workers aber bereits eine Anfrage angenommen haben. Vergib für die Ticketerstellung einen eigenen stabilen fachlichen Schlüssel. Ist der Ausgang eines Schreibvorgangs unklar, frag vor einem erneuten Versuch das Ticketsystem ab. Verwende über alle Attempts hinweg denselben Schlüssel.

| Unterbrechung                                                     | Maßgeblicher Datensatz                                         | Wiederherstellung                                                                                                       |
| ----------------------------------------------------------------- | -------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| Checkpoint hochgeladen, Zeigeränderung noch nicht festgeschrieben | In PostgreSQL festgeschriebener Checkpoint-Zeiger              | Nach Ablauf der Lease setzt ein zulässiger neuer Attempt beim festgeschriebenen Checkpoint an.                          |
| Ausgang eines externen Schreibvorgangs unklar                     | Datensatz im externen System zum stabilen fachlichen Schlüssel | Prüfe das Ergebnis vor dem erneuten Versuch und verwende über alle Attempts denselben Schlüssel.                        |
| Client verliert den Fortschrittsstream                            | Neuer Session-Snapshot und gespeicherte Run-Einträge           | Verbinde dich neu, baue die Live-Ansicht neu auf und lies die Einträge der Runs, die während der Unterbrechung endeten. |

## Anmeldung, Anwendungszugriff und Tool-Zugangsdaten trennen

Nutze für Personen [OIDC und rollenbasierte Zugriffskontrolle](/docs/a13n-service/identity/). Registriere die Callback-URL deiner Instanz beim Identitätsanbieter, ordne Claims den Rollen zu und teste den Zugriff mit einem normalen Benutzerkonto. Organisationsweite Berechtigungen gelten für alle Workspaces und ergänzen die dort vergebenen Rechte. Eine enger gefasste Workspace-Rolle kann ein organisationsweites Recht nicht entziehen.

Lege für eine Anwendung, die Aufgaben einreicht, ein Dienstkonto im Workspace mit der Rolle `runner` an und bewahre den API-Schlüssel im Backend auf. Mit `builder` lassen sich Agentendefinitionen und Anbieter ändern, mit `admin` Mitglieder und Schlüssel verwalten. Teste den Anwendungsschlüssel, indem du einen Agenten ausführst und prüfst, ob eine administrative Aktion abgelehnt wird.

Halte drei Arten von Zugangsdaten getrennt: den Schlüssel, mit dem sich die Anwendung bei Service authentifiziert, die Zugangsdaten des Modellanbieters, über die die Inferenz abgerechnet wird, und die Zugangsdaten, die ein Tool für ein angebundenes System benötigt. Ein Wechsel des Anwendungsschlüssels sollte die beiden anderen Integrationen nicht beeinträchtigen.

## Ausgehenden Zugriff und Ausgaben steuern

Service verlangt für Verbindungen zu Anbietern, MCP-Servern und Webhook-Zielen standardmäßig HTTPS. Braucht ein vertrauenswürdiger interner Endpunkt HTTP, gib in den [Einstellungen für ausgehende Anfragen](/docs/a13n-service/configuration/#outbound-requests) genau dessen Origin frei. Eine Shell in einer Sandbox nutzt einen eigenen Netzwerkpfad. Setze die Richtlinie an der Grenze der [Ausführungsumgebung](/docs/environments/) oder des Netzwerks durch und teste sie aus dem Workload heraus. [Envd](/docs/a13n-envd/) unterstützt kontrollierten Egress auf Linux-Systemen, die die Voraussetzungen dafür erfüllen.

Lege unter **Insights → Usage → Budgets** für einen Workspace, einen Agenten oder ein Dienstkonto ein Tages- oder Monatsbudget in US-Dollar oder Tokens fest. Wähle die Zeitzone und die Uhrzeit, zu der der Zähler zurückgesetzt wird. Mit **Notify only** lässt Service weiterhin neue Ausführungen zu. Mit **Block and notify** sperrt Service neue Ausführungen, sobald der erfasste Verbrauch das Limit erreicht.

Der Unterschied ist wichtig, wenn du kurz vor dem Zurücksetzen des Zählers einen ganzen Stapel Aufgaben einreichst. Gleichzeitig zugelassene Aufgaben können den Verbrauch über das Limit treiben. Ein Budget in US-Dollar berücksichtigt zudem nur bekannte Preise. Prüfe den Verbrauch ohne Preisangabe separat. Der [Leitfaden zu Budgets und Monitoring](/docs/a13n-service/monitoring/) zeigt, wie du Warnungen an das Team weiterleitest, das darauf reagieren kann.

## Was die nächste Sitzung wissen soll

Ein Checkpoint hilft, die aktuelle Aufgabe wiederaufzunehmen. Ein [Memory Space](/docs/a13n-service/memory/) macht ausgewähltes Wissen auch in anderen Gesprächen verfügbar. Lege in einem Support-Workflow die Eskalationsrichtlinie unter `global/` und die Fallnotizen unter `sessions/{session_id}/` ab. Reguläre Runs sehen die gemeinsamen Dateien und die Notizen der eigenen Sitzung. Der Organizer kann sitzungsübergreifend lesen. Prüfe deshalb seinen Zugriffsbereich, bevor du die automatische Organisation aktivierst.

Gib Agenten, die in der Richtlinie nachschlagen, zunächst nur Lesezugriff. Schreibzugriff erhält der Workflow, der die Richtlinie pflegt. Standardmäßig wird `global/MEMORY.md` immer geladen. Halte die Datei kurz und verweise darin auf die ausführlichen Anleitungen. Teste zwei Sitzungen mit unterschiedlichen Beispielfallnummern und prüfe, welche Dateien aus dem Agent-Speicher in die jeweilige Antwort eingeflossen sind.

## Backend anbinden und Wiederherstellung proben

Die Service-URL und die Agenten-ID findest du unter **Connect to app**. Die [SDKs](/docs/a13n-service/sdks/) stellen den Workflow in Python, TypeScript, Go und Rust bereit. Wenn du [direkt über HTTP](/docs/a13n-service/connect-application/) arbeitest, speichere den Anfrageschlüssel, die Thread-ID, die ID des Posteingangseintrags und die Run-ID zusammen mit dem zugehörigen Datensatz deiner Anwendung.

- Sende die erste Eingabe an `POST /api/v1/threads`. Geht die Antwort verloren, wiederhole die Anfrage mit demselben Body und demselben `Idempotency-Key`.
- Verfolge den Posteingangseintrag, bis er den Status `consumed` erreicht. Rufe dann mit seiner `assigned_run_id` den Run über `GET /api/v1/runs/{run_id}` ab. Bei `waiting` steht eine Entscheidung oder ein Tool-Ergebnis aus. Sende die Antworten mit einem neuen Anfrageschlüssel und verfolge den nachfolgenden Run.
- Verfolge den Fortschritt im Livestream. Stellt ein Client nach einer Unterbrechung die Verbindung wieder her, lies zuerst das gespeicherte Ergebnis aus, bevor du anbietest, den Auftrag erneut einzureichen.

Stelle vor einem Upgrade PostgreSQL, den Objektspeicher und die Verschlüsselungsschlüssel gemeinsam in einer isolierten Instanz wieder her. Lies ein früheres Gespräch, öffne ein darin referenziertes Artefakt und prüfe die Verbindung zu einem Testanbieter. Mit diesen drei Schritten prüfst du unterschiedliche Teile der Sicherung.

Standardmäßig führen `control` und `all` Migrationen unter einem PostgreSQL Advisory Lock aus. Worker führen nie Migrationen aus. Übernimmt ein eigener Job die Migrationen, deaktiviere `database.auto_migrate` auf den Replikaten, die Anfragen bedienen, und führe den Job zuerst aus. Der [Betriebsleitfaden](/docs/a13n-service/operations/) beschreibt die Prüfung der Betriebsbereitschaft, die Fristen für ein geordnetes Herunterfahren und die Reihenfolge beim Rollout. Teste bei dieser Probe auch einen unterbrochenen Run. Damit prüfst du genau den Ablauf, auf den sich die Nutzer verlassen, wenn ein Rollout laufende Arbeit unterbricht.

Der [Anwendungsfall für selbst gehostete verwaltete Agenten (Englisch)](/use-cases/self-hosted-managed-agents/) verfolgt einen Run von der Einreichung bis zum Abruf gespeicherter Ergebnisse. [Claude Managed Agents und a13n Service (Englisch)](/blog/claude-managed-agents-vs-a13n-service/) vergleicht, wo die Bereitstellungsvarianten den Verlauf speichern und die Worker ausführen.
