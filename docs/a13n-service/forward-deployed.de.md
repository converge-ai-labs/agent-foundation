---
title: Forward Deployed Engineering (FDE)
sidebarTitle: Forward Deployed Engineering
description: 'Stelle Service selbst gehostet in der Kunden-Cloud bereit: Infrastruktur einrichten, Modelle und MCP-Server anbinden, Tool-Freigaben regeln und den Betrieb übergeben.'
---

Setze zunächst einen Kundenworkflow vollständig um, bevor du die Plattform ausbaust. Erstelle zum Beispiel einen Agenten, der Projektnotizen liest und Folgeaufgaben vorschlägt. Lass das Kundenteam die Ergebnisse testen und Änderungen an den eigenen Systemen freigeben. Diese Anleitung führt dich durch Bereitstellung, Integration, Abnahme und Übergabe.

Service betreibt Console, die HTTP-API, die Worker und die von Service verwalteten Speicher auf der Infrastruktur des Kunden. Wähle Backends für Modelle, Tools, Traces und gespeicherte Gedächtniseinträge, die die Datenanforderungen des Kunden erfüllen. Diese Backends erhalten die Daten, die Service ihnen sendet. Wenn der Kunde Agenten direkt im Prozess einer bestehenden Python-Anwendung ausführen möchte, bette [Harness](../a13n-harness/index.md) ein.

```mermaid
flowchart TB
    Deploy["Service bereitstellen"] --> Models["Modelle anbinden"]
    Models --> Systems["Systeme anbinden"]
    Systems --> Build["Agenten erstellen"]
    Build --> Control["Tool-Aufrufe steuern"]
    Control --> Review["Runs prüfen"]
    Review --> Build
    Review --> Handover["Betrieb übergeben"]

    class Deploy,Build,Control,Review a13n
    class Models,Systems ext
    class Handover success
```

## In der Kunden-Cloud bereitstellen

Beginne mit einem Bereitstellungskonto des Kunden, einer vereinbarten öffentlichen URL und klaren Zuständigkeiten für PostgreSQL, Redis, Objektspeicher und Verschlüsselungsschlüssel. Alle Service-Prozesse verwenden dieselben dauerhaften Datenspeicher und denselben Schlüsselbund. Als Objektspeicher eignet sich ein S3-kompatibler Bucket oder ein gemeinsam genutztes Volume.

1. Wähle [Docker Compose auf einem Host](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#single-host-deployment-with-native-docker) oder [Helm auf Kubernetes](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes). Service ist auch als Python-Paket `a13n-service` verfügbar. Die veröffentlichten Container-Images unterstützen `linux/amd64` und `linux/arm64`. Das Helm-Chart startet Deployments für Control und Worker sowie einen Migrationsjob. Die Datenbank, Redis und den Objektspeicher des Kunden stellst du separat bereit.
2. Richte die [erforderliche Infrastruktur](configuration.md#required-infrastructure) und bei Bedarf einen [Proxy für ausgehende Anfragen](configuration.md#outbound-proxies) ein. Setze die Proxy-Variablen für jeden Service-Prozess, der sie braucht.
3. [Richte das erste Administratorkonto ein](get-started.md#initialize-a-shared-deployment), bevor du die Instanz für weitere Personen freigibst.
4. Prüfe `/readyz` auf den gestarteten Prozessen und melde dich in Console an. Ein betriebsbereiter Prozess hat den Start abgeschlossen. Den Modellzugriff prüfst du im nächsten Schritt separat. Behebe `degraded: ["redis"]`, bevor du die gemeinsame Instanz abnimmst.

Halte das gewählte Release, den Ort der Konfiguration und die Zuständigkeiten für die Infrastruktur im Übergabeprotokoll fest. Folge der Bereitstellungsanleitung für die Netzwerk- und Speichereinrichtung auf der Plattform des Kunden.

## Modellkonten des Kunden verwenden

Verbinde im Workspace des Kunden ein freigegebenes Anbieterkonto, speichere ein aktives Modell und sende mit dem neu angelegten Modell einen kurzen Testprompt. So prüfst du die gesamte Verbindung bis zur Modellantwort.

| Infrastruktur des Kunden                        | Konfiguration                                                                                                                                                                                                 |
| ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Azure OpenAI, AWS Bedrock oder Google Vertex AI | Wähle `azure_openai`, `aws_bedrock` oder `google_vertex`. Vertex AI unterstützt ein Google Cloud-Dienstkonto oder ein Gateway mit API-Schlüssel.                                                              |
| Modell-Gateway                                  | Setze `base_url`, wenn der Anbietertyp das unterstützt. Bis zu 32 zusätzliche Header können Werte für Routing oder Abrechnung übergeben. Service speichert die Werte verschlüsselt und gibt sie nicht zurück. |
| Modellserver im Kundennetz                      | Setze seinen Origin als `base_url`. Füge einen unverschlüsselten HTTP-Origin zu `providers.http_origins` hinzu.                                                                                               |

Die Felder für den jeweiligen Anbietertyp findest du unter [Modellanbieter](model-providers.md). Lege die [Modellpreise](models.md#usage-and-prices) fest und prüfe nach der Testanfrage den erfassten Verbrauch und die berechneten Kosten.

## Kundensysteme anbinden

Wähle die Integration, die du für die erste Aufgabe brauchst:

| Aufgabe                                                            | Einrichtung                                                                                                                                                                                                               |
| ------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Daten in einem Geschäftssystem über dessen Tools lesen oder ändern | Richte eine [Verbindung](tools.md#connections) zu einem Remote-MCP-Server ein. Authentifiziere sie per OAuth, Bearer-Token oder statischem Header. Wähle die benötigten Tools über `config.tools` anhand ihrer Namen aus. |
| Auf einem vorhandenen Rechner des Kunden arbeiten                  | Starte dort `a13n-envd` und [registriere ein externes Ziel](environments.md#register-an-external-target). Nur die registrierende Identität kann das Ziel einbinden.                                                       |
| Dateien erstellen oder Befehle in einer Sandbox ausführen          | Richte einen [Anbieter für Ausführungsumgebungen](environments.md#providers) ein, der die Docker Engine oder das Konto bei einem Sandbox-Anbieter des Kunden nutzt.                                                       |

Teste mit der Identität, die später den Workflow ausführt, einen unkritischen Vorgang. Lies zum Beispiel eine bekannte Projektnotiz. Prüfe das zurückgegebene Ergebnis und das Kundensystem. Behebe Probleme mit Authentifizierung, Netzwerk oder Tool-Auswahl, bevor du die Integration an den Agenten bindest.

## Agenten mit dem Kunden erstellen

1. Öffne [Agent Composer](agent-composer.md) und beschreibe Eingabe und gewünschtes Ergebnis: „Lies diese Projektnotizen und schlage Folgeaufgaben mit Zuständigkeiten vor. Frage nach, bevor du Aufgaben in unserem System anlegst.“
2. Prüfe die vorgeschlagenen Anweisungen, das ausgewählte Modell und die Tools. Gib Änderungen an Ressourcen frei, die zur vereinbarten Aufgabe passen.
3. Lass das Kundenteam [den gespeicherten Agenten in Console ausprobieren](use-platform.md), und zwar mit repräsentativen Projektnotizen. Prüfe, ob die Ausgabe konkrete Maßnahmen nennt und Aufgaben ohne Zuständigkeit als ungeklärt markiert.
4. Passe den Agenten an und teste ihn erneut mit demselben Beispiel. Halte die abgenommene Agentenrevision und das Testergebnis fest. Zu jedem Run ist die verwendete Revision gespeichert.

Wenn eine Anwendung den Agenten aufrufen soll, wiederhole den abgenommenen Workflow mit den Zugangsdaten dieser Anwendung. Folge dazu [Deine Anwendung anbinden](connect-application.md).

## Tool-Aufrufe steuern

Setze Tools mit Schreibzugriff auf das Kundensystem zuerst auf **Ask** und teste sowohl Freigabe als auch Ablehnung. Ein wartender Run soll erst dann weiterlaufen, wenn alle noch ausstehenden Antworten übermittelt wurden. Wähle je nach Workflow **Allow**, **Deny** oder **Automatic review**. Bei der automatischen Prüfung bewertet ein Modell das Risiko. Aufrufe unter dem Schwellenwert werden ausgeführt, Aufrufe ab dem Schwellenwert werden abgelehnt oder warten auf eine menschliche Entscheidung. Siehe [Tool-Berechtigungen](agent-configuration.md#tool-permissions).

Setze `allowed_hosts` für unterstützte [ausgehende Anfragen](configuration.md#outbound-requests). Begrenze Shell- und anderen für Service nicht einsehbaren Netzwerkverkehr auf Ebene der Instanz oder der Ausführungsumgebung.

Nimm das Deaktivieren von Verbindungen in das Betriebshandbuch auf. Service prüft die Verbindung vor jedem Tool-Aufruf. Eine deaktivierte Verbindung blockiert deshalb weitere Aufrufe auch aus bereits laufenden Runs. Eine schon gesendete Anfrage an das Kundensystem kann Service nicht zurückholen. Siehe [Verbindungen](tools.md#connections).

## Arbeit des Agenten prüfen

Halte für jeden Abnahmefall Eingabe, erwartetes Ergebnis, tatsächliches Ergebnis und Run-ID fest. Prüfe in der Debug-Ansicht von Console die Konfiguration, Ausführungsdetails, Verbrauch und Kosten.

- Öffne **Traces**, um einen Tool-Aufruf oder Fehler nachzuvollziehen, nachdem du ein [Trace-Backend](inspect-runs.md#traces) eingerichtet hast. Jeder Ausführungsversuch exportiert seine Spans.
- Unter **Insights → Findings** findest du bei wiederkehrenden Ausführungsproblemen Diagnoseinformationen und Änderungsvorschläge. Siehe [Ausführungsprobleme erkennen und beheben](inspect-runs.md#find-and-improve-execution-issues).
- Prüfe [Audit-Ereignisse](identity.md#audit), um Änderungen am Zugriff oder an der Kontosicherheit nachzuvollziehen.
- Richte betriebliche Prüfungen für Logs, Metriken und Workspace-Verbrauch nach [Überwachung und Fehlersuche](monitoring.md) ein.

## Einen Schreibzugriff auf das Kundensystem prüfen

Wenn der Workflow Issues anlegt, verwende ein Test-Repository, das über den MCP-Server des Kunden angebunden ist. Prüfe, ob die Verbindung ein Tool zum Erstellen von Issues bereitstellt und ob dessen Zugangsdaten Schreibzugriff auf das Test-Repository haben. Wähle nur die für den Test nötigen Tools aus und setze das schreibende Tool auf **Ask**.

1. Bitte den Agenten in Console, im Test-Repository ein Issue mit dem Titel `Service acceptance test` zu erstellen. Prüfe vor der Freigabe den Tool-Namen, das Ziel-Repository und den Titel.
2. Lehne den Aufruf ab. Suche im Repository nach dem Titel und bestätige, dass kein Issue angelegt wurde.
3. Wiederhole die Anfrage mit den Zugangsdaten der Anwendung. Sammle die ausstehenden Anfragen, gib den Schreibzugriff frei und [verfolge den Folge-Run](connect-application.md#handle-a-waiting-result).
4. Öffne das Issue im Kundensystem und prüfe Titel und Repository. Halte seine URL, die Thread-ID und die ID des Folge-Runs fest. Lass das Kundenteam denselben Thread in Console öffnen und das Tool-Ergebnis in der Debug-Ansicht finden.

## Betrieb übergeben

Schließe die Übergabe gemeinsam mit einem Administrator des Kunden ab:

1. Weise den Kundenteams ihre [Workspaces und Rollen](identity.md#organizations-and-workspaces) zu. Lass jemanden aus dem Kundenteam den abgenommenen Workflow über das eigene Konto ausführen.
2. Gib jeder Anwendung ein eigenes [Dienstkonto](identity.md#service-accounts) und eigene API-Schlüssel. Prüfe die Anwendung mit diesen Zugangsdaten.
3. Dokumentiere Release, Konfiguration, Zuständigkeiten für die Integrationen, die abgenommene Agentenrevision und den Ablauf der Fehlersuche. Sichere PostgreSQL, die Daten des Objektspeichers und den Verschlüsselungsschlüsselbund gemeinsam. Prüfe dann das [Wiederherstellungsverfahren](operations.md#backups) des Kunden. Für gespeicherte Zugangsdaten brauchst du den Schlüssel, mit dem sie verschlüsselt wurden.
4. Entferne am Ende des Einsatzes deine [Berechtigungen](identity.md#members-and-grants). Prüfe danach erneut, ob der Kunde den Workflow mit seinem eigenen Zugriff ausführen kann.

Die Übergabe ist abgeschlossen, wenn der Kunde den vereinbarten Workflow mit eigenen Zugangsrechten ausführen, prüfen und pflegen kann.
