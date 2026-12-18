---
title: Collectoren für Ausführungsumgebungen betreiben
description: Konfiguriere Remote Write und OTLP für die Telemetrie verwalteter Agent-Sandboxen und rückwärts angebundener Envd-Geräte in Service.
---

Diese Referenz richtet sich an Betreiber, die bereits ein [erstes Diagramm mit Local Cache](environment-monitoring.md) geprüft haben. Lege fest, wo Messwerte erfasst und gespeichert werden, und richte bei Bedarf einen Collector ein. Prüfe getrennt, ob die Messwerte im Speicher ankommen und welchen Zeitraum Abfragen abdecken. Workspace-Administratoren wählen die Datenquellen aus; die Betreiber der Bereitstellung sind für Collector-Prozesse und deren Zugangsdaten zuständig.

## Datenquelle auswählen

Wähle Erfassung und Verlauf getrennt. Ein Collector überträgt Messwerte an den Speicher; Console liest sie über ein Abfrage-Backend.

| Erfassung  | Geeignet, wenn …                                                   | Was du konfigurierst                                                                          |
| ---------- | ------------------------------------------------------------------ | --------------------------------------------------------------------------------------------- |
| `proxy`    | du temporäre Diagramme oder Rückverbindungen von Devices brauchst. | Service und Redis; optional OTLP-Export über HTTP und ein Abfrage-Backend.                    |
| `native`   | ein verwaltetes Envd-Ziel direkt exportieren soll.                 | Einen OTLP-Empfänger; für Diagramme zusätzlich ein Abfrage-Backend.                           |
| `pull`     | vmagent oder Alloy die Ziele abfragen soll.                        | Einen Collector mit Pipeline zur Weiterleitung; für Diagramme zusätzlich ein Abfrage-Backend. |
| `external` | du die Messwerterfassung bereits selbst betreibst.                 | Ein Abfrage-Backend mit Prometheus-HTTP-API.                                                  |

**Local Cache** ist die integrierte Proxy-Quelle mit fester Konfiguration. Workspace-Administratoren legen eigene Quellen in Console oder mit `POST /api/v1/metrics-data-sources` an. Dieser Request-Body richtet beispielsweise den nativen Export und ein separates Abfrageziel ein:

```json
{
  "name": "Production metrics",
  "config": {
    "collection": "native",
    "export": {"endpoint": "https://ingest.example.com/v1/metrics", "protocol": "http/protobuf"},
    "query": {"endpoint": "https://metrics.example.com", "scope_labels": {"workspace_id": "ws_example"}}
  },
  "export_credentials": {"headers": {"Authorization": "Bearer <write-token>"}},
  "query_credentials": {"headers": {"Authorization": "Bearer <read-token>"}}
}
```

Setze die Endpunkte, Labels und Tokens deines Backends ein und wähle die zurückgegebene Quelle in der Ausführungsumgebung aus. Gib für den nativen Export über HTTP die vollständige Metrik-URL an, für natives gRPC den Origin des Empfängers. Proxy-Export unterstützt HTTP/protobuf. Verwende für Abfragen die API-Basis-URL ohne `/api/v1/query` oder `/api/v1/query_range`. Prüfe für jedes Ziel die Richtlinien der Bereitstellung für Endpunkte, die Vertrauenswürdigkeit der TLS-Zertifikate und die Erreichbarkeit im Netzwerk.

Service speichert Zugangsdaten verschlüsselt und gibt in Antworten nur an, ob sie hinterlegt sind. Lass die Zugangsdaten beim Aktualisieren weg, um sie beizubehalten, sende `null`, um sie zu entfernen, oder übergib ein Objekt, um sie zu ersetzen. Wenn du ein Ziel änderst, musst du seine Zugangsdaten ausdrücklich ersetzen oder entfernen. Verwende [bedingte Aktualisierungen](http.md#concurrency-control). Löse alle Zuordnungen zu Ausführungsumgebungen und Devices, bevor du eine Quelle löschst.

Beschränke die Leseberechtigung im Backend auf die Daten, auf die der Workspace zugreifen darf. Scope-Labels filtern integrierte Abfragen. Freie PromQL-Abfragen setzen Workspace-Administratorrechte voraus und können auch Daten außerhalb dieser Labels abfragen. Die Monitoring-Endpunkte stehen Menschen und Anwendungen zur Verfügung; KI-Agenten können sie weder über ihre Tools noch über MCP aufrufen. Abfragefehler des Backends erscheinen direkt in der Oberfläche; es gibt keinen Rückgriff auf Local Cache.

> [!WARNING]
> Beim nativen Export erhält der Zielprozess die Zugangsdaten mit Schreibberechtigung. Benutzer und KI-Agenten, die dort Code ausführen, können sie lesen und wiederverwenden. Verwende reine Schreibzugänge, die auf den Empfänger beschränkt sind, und prüfe, ob alle, die dort Code ausführen, in diesem Umfang Daten einspeisen dürfen. Labels liefern keinen Nachweis für die Herkunft der Messwerte. Wähle Pull oder Proxy, wenn die Zugangsdaten des Empfängers das Ziel nicht erreichen dürfen.

## Voreinstellung der Bereitstellung bestätigen

Betreiber können eine Voreinstellung für Pull-Erfassung und Abfragen für bestimmte Workspaces freigeben. In einem freigegebenen Workspace können Administratoren daraus eine Quelle erstellen:

1. Öffne **Add data source** und prüfe den vorausgewählten Collector und den eingetragenen Abfrage-Endpunkt.
2. Lass **Use deployment query credentials** auf **No** oder wähle **Yes**, um das aktuelle Lese-Token der Bereitstellung am ursprünglichen Endpunkt zu verwenden. Wenn du den Endpunkt bearbeitest, wird die Auswahl zurückgesetzt.
3. Wähle **Save data source** und ordne die Quelle anschließend einer Ausführungsumgebung zu. Das Speichern und die Zuordnung nimmst du selbst vor.

Schlägt das Laden fehl, versuche es erneut oder wähle **Configure manually**. Öffne das Formular erneut, wenn sich die öffentlich sichtbaren Einstellungen der Voreinstellung geändert haben. Bei der Übernahme speichert Service eine verschlüsselte Kopie der Zugangsdaten auf dem Server; das Token gelangt nicht in den Browser. Wenn du später die Zugangsdaten der Bereitstellung rotierst oder die Voreinstellung entfernst, bleiben gespeicherte Quellen unverändert. Ersetze ihre Zugangsdaten deshalb ausdrücklich.

API-Clients lesen die Voreinstellung mit `GET /api/v1/metrics-data-sources/deployment-preset` und übergeben beim Anlegen deren `deployment_preset_revision` sowie bei Bedarf `use_deployment_query_credentials: true`. Du kannst Zugangsdaten für Abfragen entweder übernehmen oder explizit angeben. Der Abruf setzt Administratorrechte voraus und liefert `null`, wenn die Überwachung oder die Collector-Konfiguration fehlt oder der Workspace nicht freigegeben ist. Die Freigabeliste bestimmt, welche Workspaces die Voreinstellung abrufen können. Setze die Zugriffstrennung für Metrikabfragen im Metrik-Backend durch.

Betreiber konfigurieren die Voreinstellung in den [Service-Einstellungen](configuration.md#environment-monitoring) oder in der [Helm-Bereitstellung](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes#environment-monitoring-collectors).

## Optionalen Collector einrichten

Dieser Abschnitt gilt für die Erfassung per `pull`. Service schreibt ein Fragment der Scrape-Konfiguration und fordert den Collector zum Neuladen auf. Die bestehende Pipeline des Collectors leitet die Messwerte an deinen Speicher weiter. Richte den Endpunkt für Verlaufsabfragen separat ein.

Wenn du vmagent über Helm verwaltest, aktiviere `monitoring.vmagent.enabled` und konfiguriere das Ziel für Remote Write. Das Chart stellt einen dedizierten Schreibprozess, geschützte gemeinsam genutzte Fragmente, einen Reload-Endpunkt über Loopback und eine persistente Warteschlange für die Weiterleitung bereit. Folge zum Leeren der Warteschlange und zur Außerbetriebnahme der [Helm-Anleitung zum Lebenszyklus](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes#environment-monitoring-collectors). Der PVC bleibt bei Deaktivierung und Deinstallation erhalten. Isoliere einen nicht erreichbaren Knoten, bevor du seinen Austausch erzwingst.

So richtest du eine externe Installation von vmagent oder Alloy ein:

1. Hänge ein geschütztes gemeinsames **Verzeichnis** in Service und den Collector ein. Service ersetzt die erzeugten Dateien atomar; ein Mount für eine einzelne Datei eignet sich dafür nicht.
2. Verwende kompatible Prozess-UIDs, damit beide Prozesse Fragmente mit dem Dateimodus 0600 lesen können. Die Fragmente enthalten Zugangsdaten für die Listener, die auch den EIP-Zugriff erlauben.
3. Verwende Speicher, der beratende POSIX-Sperren (Advisory Locks) und atomare Umbenennungen unterstützt. Nutze beim Austausch des Schreibprozesses dasselbe Verzeichnis weiter.
4. Setze `writer = true` pro Collector für genau einen `all`- oder `control`-Prozess. Die übrigen API-Repliken melden denselben Collector mit `writer = false`.
5. Stelle sicher, dass der Collector die HTTP-Listener der Ziele und der Schreibprozess den geschützten Reload-Endpunkt erreichen kann. Service hängt `/-/reload` an den konfigurierten Origin oder das Gateway-Präfix an. Optionale `headers` für den Reload gehören in die geschützten Service-Einstellungen.

### vmagent

Lege im gemeinsamen Verzeichnis `a13n-managed.yml` mit dem Inhalt `[]` und dem Dateimodus 0600 an. Binde den Pfad aus Sicht des Collectors in die bestehende vmagent-Konfiguration ein:

```yaml
scrape_config_files:
  - /etc/vmagent/a13n/a13n-managed.yml
```

Behalte deine bestehenden Scrape-Jobs und `-remoteWrite.url` bei. Gib in Service dessen eigenen Mount-Pfad an:

```toml
[monitoring.collectors.vmagent]
directory = "/var/lib/a13n/vmagent"
endpoint = "http://vmagent:8429"
allow_http_reload = true
writer = true
```

Service ersetzt nur `a13n-managed.yml` mit der Liste der Scrape-Jobs und fordert anschließend einen Reload an. Die Hauptkonfiguration und die Einstellungen für die Weiterleitung bleiben in deiner Verantwortung.

### Grafana Alloy

Starte Alloy mit einem Konfigurationsverzeichnis, das deinen Empfänger und deine Pipelines enthält. Wenn dort `prometheus.remote_write "metrics"` definiert ist, verwende diesen Empfänger in Service:

```toml
[monitoring.collectors.alloy]
directory = "/var/lib/a13n/alloy"
endpoint = "http://alloy:12345"
allow_http_reload = true
receiver = "prometheus.remote_write.metrics.receiver"
writer = true
```

Hänge dasselbe Verzeichnis auch in Alloy ein. Service ersetzt nur `a13n-managed.alloy`. Den benannten Empfänger, sein Ziel und die Zugangsdaten musst du vorab in deinen eigenen Dateien konfigurieren. Du kannst OpenTelemetry Collector und Prometheus Server in eigenen Pipelines einsetzen. Service stellt für beide keinen Adapter für die Scrape-Konfiguration bereit.

### Abgleich und Außerbetriebnahme

Erstelle eine Quelle mit der Konfiguration `{"collection":"pull","collector":"vmagent"}` oder `{"collection":"pull","collector":"alloy"}` und einer separaten `query`-Konfiguration für Diagramme. Ordne die Quelle einem unterstützten HTTP-Ziel zu und prüfe jeden Schritt:

| Prüfung                                     | Was sie bestätigt                                    | Nächster Schritt                                                                                                       |
| ------------------------------------------- | ---------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `/api/v1/metrics-data-sources/capabilities` | Ein Collector ist konfiguriert.                      | Prüfe den Status der Ausführungsumgebung unter `/metrics/collector`.                                                   |
| `reload_requested`                          | Der Collector hat die Reload-Anforderung angenommen. | Prüfe die angewandte Konfiguration und den Status der Scrape-Jobs im Collector.                                        |
| Erfolgreicher Scrape                        | Der Collector kann das Ziel abfragen.                | Prüfe, ob die Messwerte im Speicher ankommen und über eine Verlaufsabfrage für einen aktuellen Zeitraum abrufbar sind. |

Der Abgleich läuft standardmäßig alle 30 Sekunden und berücksichtigt bis zu 512 Ziele pro Collector. `truncated: true` bedeutet, dass weitere Einträge im Inventar liegen, die das Scan-Limit oder Ziellimit überschreiten. Service überspringt nicht unterstützte oder nicht verfügbare Ziele und meldet sie. Fehlgeschlagene Reloads werden beim nächsten Abgleich wiederholt; vmagent führt Reloads asynchron aus.

Wenn du ein Ziel außer Betrieb nimmst, löse die Zuordnung zur Quelle oder deaktiviere die Quelle, während der Schreibprozess noch läuft. Prüfe dann, ob der nächste erfolgreiche Abgleich den Job entfernt. Bevor du einen externen Schreibprozess stoppst oder die Überwachung deaktivierst, entferne das verwaltete Fragment und lade den Collector selbst neu. Bereits geladene Jobs bleiben beim Stoppen des Schreibprozesses aktiv.

## Device per Rückverbindung anbinden

Registriere ein Device für die Überwachung, wenn ein Envd-Ziel die Verbindung zu Service selbst aufbauen soll. Die Registrierung ist unabhängig von einer ausführbaren Umgebung und legt weder einen Mount noch ein Ausführungsziel an.

1. Registriere das Device mit Workspace-Administratorrechten. Gib die erwartete native Geräteidentität an und wähle eine Proxy-Quelle.
2. Speichere das Verbindungs-Token, das Service einmalig beim Anlegen zurückgibt. Beim Abruf der Metadaten ist es nicht verfügbar.
3. Aktiviere die Envd-Messwerterfassung und konfiguriere die Rückverbindung zu `/api/v1/devices/{device_id}/connect` über WSS mit dem Subprotokoll `eip.v1`. Übergib das Verbindungs-Token im `Authorization`-Header mit dem Schema `Bearer`.
4. Wähle das Device in Console aus und prüfe, ob aktuelle Messwerte eingehen. Die empfangende Replik verwaltet die Verbindung und den temporären Verlauf. Andere Repliken leiten berechtigte Abfragen an sie weiter.

Nur für die lokale Entwicklung über eine direkte Loopback-Verbindung kannst du WS mit `A13N_MONITORING__ALLOW_LOOPBACK_WS=true` erlauben. Lass diese Option hinter Reverse-Proxys deaktiviert. Wenn ein Proxy TLS terminiert, konfiguriere `server.trusted_proxies`, damit Service den Header des vertrauenswürdigen Proxys akzeptiert, der das sichere URL-Schema angibt. Service lehnt Verbindungen mit Zugangsdaten im Query-String, einem Browser-Origin oder reiner Cookie-Authentifizierung ab.

Die Verbindung endet, wenn du das Token rotierst, die Registrierung deaktivierst oder ihre Zuordnung löst oder die Replik ihre Zuständigkeit verliert. Devices mit Rückverbindung bieten keinen HTTP-Endpunkt, den ein Collector erreichen könnte. Deshalb unterstützen sie kein Pull. Für Devices mit nativer oder externer Erfassung betreiben die Betreiber die Messwertaufnahme selbst; der Verlauf bleibt auch ohne aktive Rückverbindung abfragbar.

## Temporären Verlauf abfragen und dimensionieren

Typisierte Abfragen wählen eine Metrik und einen Zeitraum. `history = "configured"` verwendet das ausgewählte Abfrage-Backend oder, falls keines konfiguriert ist, den Proxy-Puffer. Mit `history = "temporary"` wählst du den Puffer ausdrücklich aus. Ergänze für eine Übersichts- oder Inventaransicht `include_snapshot = true`, um den neuesten EIP-Snapshot abzurufen.

| Verlauf im Local Cache                                                          | Aufbewahrung                        |
| ------------------------------------------------------------------------------- | ----------------------------------- |
| Gauge-Metriken für die Übersicht, pro Minute aggregiert                         | 24 Stunden                          |
| Netzwerkraten je Schnittstelle sowie Datenträger- und cgroup-I/O-Raten je Gerät | 1 Stunde, bis zu 64 Quellen pro Typ |

Prüfe in jedem Ergebnis den abgedeckten Zeitraum und ob das Ergebnis gekürzt wurde. Wenn Zähler zurückgesetzt oder Quellen ausgetauscht werden, bricht die Zeitreihe der Raten ab. Fehlende oder veraltete Messwerte hinterlassen Lücken. Schnittstellen und Datenträger behalten jeweils ihre eigene Identität. Der Verlauf für Ressourcendruck und Dateisysteme setzt ein externes Backend voraus.

Der Proxy erlaubt standardmäßig 64 Verbindungen pro Control-Prozess und lässt sich auf bis zu 512 konfigurieren. Bei voll ausgeschöpftem Inventar belegen die numerischen Verlaufsdaten weniger als 2 MiB pro Verbindung, zuzüglich Speicher für Objekte, Snapshots und Export. Dimensioniere den Prozessspeicher, bevor du die Kapazität erhöhst. Bei einem Datenbankausfall können vorhandene Verlaufsdaten und Rückverbindungen bis zu drei Abfrageintervalle erhalten bleiben, solange die in Redis verwaltete Zuständigkeit gültig ist. Messwerterfassung, Abfragen und Export warten, bis die Berechtigung wieder aktuell geprüft werden kann. Dauert der Ausfall länger oder geht die Zuständigkeit verloren, gibt Service den Cache auf.

Für externe Abfragen gelten standardmäßig acht parallele Requests, eine Frist von fünf Sekunden und höchstens 4 MiB pro Antwort. Pro Abfrage sind bis zu 200 Zeitreihen, 90 Tage und 11.000 Datenpunkte pro Reihe möglich. Wähle eine Schrittweite, die zur Diagrammbreite passt. Das externe Backend berechnet Raten mit fünfminütigen PromQL-Fenstern; der temporäre Verlauf verwendet aufeinanderfolgende Messwerte. Die Schätzwerte können daher abweichen. Die Grenzwerte findest du in der [Konfigurationsreferenz](configuration-reference.md#monitoring). Nutze externen Speicher für einen dauerhaften Verlauf oder eine größere Anzahl an Zielen.
