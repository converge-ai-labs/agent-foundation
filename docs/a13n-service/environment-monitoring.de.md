---
title: Ausführungsumgebungen überwachen
description: Zeige CPU-, Speicher-, Datenträger- und Netzwerkauslastung deiner Agent-Sandbox in Console an und speichere Messwerte mit Prometheus oder VictoriaMetrics dauerhaft.
---

Mit der Umgebungsüberwachung siehst du CPU-, Speicher-, Netzwerk- und Datenträgeraktivität auf einem Envd-Ziel unabhängig von Agenten-Runs. Starte mit **Local Cache**, um Diagramme ohne Metrikdatenbank anzuzeigen. Für einen dauerhaften Verlauf bindest du ein externes Backend an. Betriebszustand und Verbrauch von Service selbst findest du unter [Service überwachen](monitoring.md).

## Eine Ausführungsumgebung anbinden und prüfen

Du brauchst eine Ausführungsumgebung, die du verwalten darfst, ein unterstütztes Envd-Ziel und eine Service-Instanz mit aktiver Überwachung. Local Cache funktioniert mit externen HTTP-Zielen und verwalteten Docker- oder E2B-Zielen vom Typ `envd_http`. Das Ziel muss laufen, und die Envd-Messwerterfassung muss aktiviert sein.

1. Öffne die Ausführungsumgebung in Console. Wähle unter **Monitoring** die Option **Configure**.
2. Setze **Metrics data source** auf **Local Cache** und wähle **Save selection**. Bei einer neuen verwalteten Docker- oder E2B-Umgebung vom Typ `envd_http` wählst du die Quelle vor dem Erstellen aus, damit Service die Messwerterfassung im Zehnsekundentakt aktiviert.
3. Bitte bei einem bestehenden Ziel ohne Messwerterfassung den Betreiber, die [Envd-Messwerterfassung](../a13n-envd/configuration.md#system-information-and-resource-monitoring) zu aktivieren. Die Wahl einer Quelle oder der Start einer bestehenden Umgebung ändert die Konfiguration ihres Daemons nicht.
4. Warte auf die ersten Messwerte und wähle **Open dashboard**. Wähle einen aktuellen Zeitraum und prüfe unter **Query details**, wie aktuell die Daten sind und welchen Zeitraum sie tatsächlich abdecken. Führe deine typische Arbeitslast aus und verfolge, wie sich die Ressourcennutzung verändert.

Local Cache hält die Messwerte im Arbeitsspeicher des zuständigen Service-Prozesses. Redis koordiniert Zuständigkeit und Abfragen zwischen Repliken. Bei einem Neustart oder Zuständigkeitswechsel kann der Verlauf verloren gehen. Nutze für eine dauerhafte Aufbewahrung ein externes Backend.

Die Daten der letzten 15 Minuten kannst du auch per HTTP prüfen. Setze `A13N_SERVICE_URL` auf den Origin von Service, `A13N_API_KEY` auf einen Workspace-Schlüssel mit Lesezugriff und `ENVIRONMENT_ID` auf die ID der ausgewählten Umgebung. Für eine private Umgebung brauchst du zusätzlich Eigentümer- oder Administratorrechte. Dieses Shell-Beispiel verwendet `curl` und die Unix-Sekunden von `date`:

```sh
END=$(date +%s)
START=$((END - 900))
curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H 'Content-Type: application/json' \
  --data "{\"metric\":\"system_memory_used_bytes\",\"history\":\"temporary\",\"start\":$START,\"end\":$END,\"step\":60}" \
  "${A13N_SERVICE_URL%/}/api/v1/environments/$ENVIRONMENT_ID/metrics/query"
```

Prüfe bei Local Cache `observation.status` und `history.series`. Kontrolliere nach dem Speichern der Zuordnung, ob laufend frische Messwerte und Datenpunkte im Diagramm erscheinen. Bleibt das Diagramm leer, prüfe zuerst die ausgewählte Quelle, die Betriebsbereitschaft des Ziels und die Messwerterfassung. Bei Pull-Quellen prüfst du auch `GET /api/v1/environments/{environment_id}/metrics/collector` und den Zielstatus im Collector.

API-Clients setzen beim Erstellen `metrics_data_source_id` oder rufen `PUT /api/v1/environments/{environment_id}/metrics-binding` mit dem ETag der Umgebung in `If-Match` auf. Setze die ID der Quelle auf `null`, um die Zuordnung zu lösen. Die Auswahl einer eigenen Quelle für externe Ziele und benutzerdefinierte Identitätslabels erfordern eine Administratorfreigabe.

Beim Erstellen einer verwalteten Umgebung hält `metrics_application` die beim Start verwendete Quellversion und den Erfassungsmodus fest. `applied_at` bestätigt die Erstellung mit diesen Einstellungen. Prüfe am Empfänger, ob Messwerte tatsächlich eingehen. Bei einem Ziel, das schon Messwerte liefert, kannst du die laufende Erfassung später durch Auswahl einer Proxy- oder Pull-Quelle ändern. Wenn sich die Einstellungen des nativen Exporters ändern, musst du das Ziel neu konfigurieren oder ersetzen. Wenn du eine Quelle trennst oder deaktivierst, bleiben zuvor hinterlegte Zugangsdaten auf dem Ziel, bis du den Exporter stilllegst oder neu konfigurierst.

## Dashboards in Console nutzen

Öffne **Environments → Metrics** und wähle eine Ausführungsumgebung oder ein Überwachungsgerät. Suche in der Zielauswahl nach Name, ID oder Labels wie `region=west` und kombiniere die Suche mit Filtern für Typ, Status und Datenquelle.

Wähle über die Zeitauswahl einen aktuellen Zeitraum, feste Datumsangaben oder die automatische Aktualisierung. Ziehe im Diagramm einen Bereich auf, um ihn zu vergrößern. **Back to live** schaltet zurück zur laufenden Aktualisierung. Fahre mit dem Mauszeiger über die Diagramme, um Werte zum selben Zeitpunkt zu vergleichen. Über die Legende blendest du Reihen aus; Bereiche mit mehr als vier Reihen bieten eine Suche.

So passt du **Environment overview** oder ein eigenes Dashboard an:

1. Wähle **Edit dashboard** und füge einen Bereich hinzu oder bearbeite einen bestehenden.
2. Wähle eine vordefinierte Metrik für eine Ausführungsumgebung oder ein Gerät. Administratoren können stattdessen eine Datenquelle auswählen und PromQL eingeben. Local Cache unterstützt nur vordefinierte Metriken.
3. Wähle **Run queries**, prüfe das Ergebnis und wähle **Apply panel**. Lege Einheit, Zeitreihen- oder Statistikansicht und Größe des Bereichs fest.
4. Ziehe die Bereiche an ihre Position und wähle **Save dashboard**, um das Layout zu teilen. **Discard** verwirft den Entwurf. **Restore defaults** lädt das Standardlayout als Entwurf, den du speichern kannst.

Zum Bearbeiten eines Dashboards brauchst du Schreibzugriff im Workspace. Wenn du innerhalb der Anwendung navigierst, bleiben die Entwürfe der Dashboards erhalten. Speichere vor dem Neuladen der Seite oder vor der Abmeldung. Speichert jemand anderes zuerst, bleibt dein Entwurf verfügbar, bis du ihn ausdrücklich neu lädst.

Diagramme fragen rund 600 Auswertungsschritte ab und zeigen pro Bereich höchstens 32 Zeitreihen. Prüfe unter **Query details**, ob das Ergebnis gekürzt wurde, welche Daten noch aufbewahrt werden und welchen Zeitraum sie abdecken. Grenze große Abfragen bei Bedarf ein. Schlägt eine Aktualisierung fehl, kann neben dem Fehler ein entsprechend gekennzeichnetes früheres Ergebnis sichtbar bleiben. Fehlende Messwerte erscheinen als Lücken in der Linie. Dashboard-Layouts bleiben gespeichert; Messwerte im Local Cache sind temporär.

## Datenquelle auswählen

<span id="confirm-a-deployment-preset"></span> <span id="bootstrap-an-optional-collector"></span> <span id="vmagent"></span> <span id="grafana-alloy"></span> <span id="reconciliation-and-retirement"></span> <span id="connect-a-reverse-device"></span> <span id="query-and-size-temporary-history"></span>

- [Collectoren für Ausführungsumgebungen betreiben](environment-collectors.md)
