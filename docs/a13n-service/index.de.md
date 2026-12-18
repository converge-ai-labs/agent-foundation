---
title: Service
sidebarTitle: Überblick
description: Selbst gehostete Plattform für verwaltete KI-Agenten. Die mandantenfähige Laufzeitumgebung koordiniert verteilte Worker, steuert Zugriffe über Rollen (RBAC) und speichert Daten dauerhaft.
---

**Service** ist eine ausfallsichere Plattform für KI-Agenten, die Plattform- und Infrastrukturteams in Unternehmen selbst hosten können. Service verwaltet Identitäten, isoliert Workspaces und sorgt für die ausfallsichere Ausführung von Aufgaben (Durable Execution). Auf verteilter Infrastruktur stellt Service außerdem ein Langzeitgedächtnis für Agenten bereit und plant Hintergrundaufgaben.

In **Console**, der Weboberfläche von Service, konfiguriert und testet dein Team Agenten interaktiv. Anwendungen und Microservices greifen über die offiziellen SDKs oder die HTTP- und SSE-APIs auf dieselben Agenten zu. Service trennt die Steuerungsebene von den Worker-Knoten, die die Aufgaben ausführen. So laufen die Aufgaben auch dann im Hintergrund weiter, wenn die Verbindung abbricht.

## Einstieg

Wähle die Anleitung, die zu deiner Infrastruktur und deinem Vorhaben passt:

| Vorhaben                              | Anleitung                                                  | Ergebnis                                                                                                                     |
| :------------------------------------ | :--------------------------------------------------------- | :--------------------------------------------------------------------------------------------------------------------------- |
| **Lokaler Test und Proof of Concept** | [Service mit Docker Compose bereitstellen](get-started.md) | Console, PostgreSQL und Redis laufen. Dein Agent hat zum ersten Mal geantwortet.                                             |
| **Einstieg ins Team**                 | [Console verwenden](use-platform.md)                       | Du kannst auf einen bestehenden Workspace zugreifen, konfigurierte Agenten ausprobieren und gemeinsame Threads starten.      |
| **Anwendung integrieren**             | [Deine Anwendung anbinden](connect-application.md)         | Deine Anwendung authentifiziert sich mit API-Schlüsseln, startet Runs im Hintergrund und empfängt Ereignisse per Stream.     |
| **Produktivbetrieb**                  | [Mit Helm auf Kubernetes bereitstellen](operations.md)     | Du kannst die Steuerungsebene und die Worker horizontal skalieren und nutzt extern verwaltetes PostgreSQL sowie S3-Speicher. |

## Einen Agenten für deine Aufgaben erstellen

Lege zuerst die Anweisungen und Modelle für deinen Agenten fest. Binde dann die Ressourcen ein, die dein Unternehmen für seine Abläufe braucht:

| Funktion                        | Zweck                                                                                                       | Anleitung                                |
| :------------------------------ | :---------------------------------------------------------------------------------------------------------- | :--------------------------------------- |
| **Visueller Editor**            | Beschreibe Arbeitsabläufe in natürlicher Sprache und erstelle Agenten mit KI-Unterstützung.                 | [Agent Composer](agent-composer.md)      |
| **Modellanbindung**             | Binde OpenAI, Anthropic, Gemini oder selbst gehostete vLLM- und Ollama-Endpunkte an.                        | [Modelle](models.md)                     |
| **Unternehmensintegration**     | Binde externe MCP-Server (Model Context Protocol) und Tools deines Unternehmens ein.                        | [Tools und Verbindungen](tools.md)       |
| **Standardverfahren**           | Binde versionierte Dateien mit Arbeitsanweisungen und fachlichen Richtlinien ein.                           | [Skills](skills.md)                      |
| **Ausführung in einer Sandbox** | Stelle isolierte Containerumgebungen für Shell-Befehle und die Automatisierung von Desktop-Aufgaben bereit. | [Ausführungsumgebungen](environments.md) |
| **Memory Spaces für Teams**     | Speichere Projektentscheidungen, Präferenzen und Dokumentation über Sitzungen hinweg.                       | [Agent-Speicher](memory.md)              |

Jede Konfigurationsänderung erzeugt eine unveränderliche, nachvollziehbare **Revision**. So kannst du Änderungen sicher in den Produktivbetrieb übernehmen und bei Bedarf zu einer früheren Version zurückkehren.

## Mit Unterhaltungen arbeiten

Service gliedert Unterhaltungen in mehrere Ebenen, damit zusammengehörige Aufgaben einen gemeinsamen Kontext haben und einzelne Ausführungen getrennt bleiben:

```mermaid
flowchart TB
    Session["Sitzung: gemeinsamer Projektkontext"] --> Main["Hauptthread: Dialog mit dem Nutzer"]
    Session --> Task["Delegierter Task-Thread: spezialisierter Sub-Agent"]
    Main --> Runs["Runs: Anfragen zur Verarbeitung von Eingaben"]
    Runs --> Attempts["Versuche: Leases für verteilte Worker"]

    class Session,Main,Task store
    class Runs,Attempts a13n
```

- **Sitzungen:** Bündeln zusammengehörige Threads, in denen dein Team gemeinsam an einem Projekt arbeitet.
- **Threads:** Speichern den vollständigen Gesprächsverlauf, Anhänge und Prüfprotokolle der Tool-Aufrufe.
- **Runs:** Jeder Run steht für eine einzelne Anfrage, eine Eingabe zu verarbeiten oder eine pausierte Aufgabe fortzusetzen.
- **Ausführungsversuche:** Für jeden Versuch erhält ein Worker-Knoten ein zeitlich begrenztes Ausführungsrecht (Lease). Bei wiederherstellbaren Runs kann der Scheduler die Ausführung am letzten dauerhaft gespeicherten Checkpoint fortsetzen. Bricht ein Echtzeitanruf ab, starte einen neuen Anruf, sobald der Thread wieder frei ist.

Wenn ein Agent auf deine Bestätigung wartet, zeigt Console die offenen Punkte als interaktive Karten an. Über die API erhältst du sie als Daten zur unterbrochenen Ausführung. Bearbeite alle Punkte und sende deine Antworten zusammen ab, damit die Ausführung weiterläuft.

## Deine Anwendung anbinden

Externe Systeme bindest du über die HTTP-API von Service und die offiziellen Client-SDKs an:

- **SDKs:** Nutze die offiziellen Bibliotheken für Python, TypeScript/Node.js, Go oder Rust. Weitere Informationen findest du unter [SDKs und CLI](sdks.md).
- **Streaming-Endpunkte:** Abonniere `/api/v1/sessions/{id}/stream`, um typisierte AG-UI- und SSE-Ereignisse in Echtzeit zu empfangen.
- **Sprachdialog in Echtzeit:** Über die [Realtime API (Alpha)](realtime.md) kannst du Audio und Text mit Modellen austauschen, die Sprache nativ verarbeiten.
- **Webhooks:** Registriere unter [Webhooks](webhooks.md) HTTPS-Endpunkte, die Push-Benachrichtigungen erhalten, wenn ein Run abgeschlossen wird, fehlschlägt oder ein Zeitplan eine Aufgabe auslöst.
- **Plattform-MCP:** Verbinde IDEs und Client-Tools direkt mit dem MCP-Endpunkt von Service, um Ressourcen im Workspace zu finden und zu verwalten.

## Eine gemeinsame Instanz betreiben

Für den Produktivbetrieb im Unternehmen bietet Service folgende Funktionen:

- **Identitäten und RBAC:** Steuere den Zugriff über fein abgestufte [Rollen für Organisationen und Workspaces](identity.md).
- **Konfiguration:** Binde externe PostgreSQL-Cluster, Redis-Caches, S3-kompatiblen Objektspeicher und Egress-Proxys ein. Die Einstellungen findest du unter [Konfiguration](configuration.md).
- **Hochverfügbarkeit und Betrieb:** Skaliere zustandslose Steuerungsknoten und Worker-Pools unabhängig voneinander und richte automatische Backups ein. Die unter [Betrieb](operations.md) verlinkten Hinweise zum jeweiligen Release beschreiben die unterstützten Upgrade-Pfade.
- **Monitoring und Telemetrie:** Überwache mit OpenTelemetry Collectors den Tokenverbrauch, die Anfragelatenz und verteilte Traces. Weitere Informationen findest du unter [Monitoring](monitoring.md).
- **API-Referenz:** In der [API-Referenz](api-reference/index.md) findest du Endpunkte, Schemas und Fehlercodes.

Das Image der Python-Distribution (`ghcr.io/converge-ai-labs/a13n-service`) enthält die vorkompilierten Dateien für Console. Für den Produktivbetrieb brauchst du keine Node.js-Laufzeitumgebung.
