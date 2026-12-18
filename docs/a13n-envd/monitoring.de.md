---
title: Device-Monitoring und Metriken
sidebarTitle: Monitoring
description: Erfasse CPU-, Arbeitsspeicher-, Datenträger- und Netzwerktelemetrie von Envd-Hosts und -Containern und exportiere Metriken über Prometheus oder OTLP.
---

Überwache den Zustand von Hosts, Containern, Dateisystemen und Daemons in deinen Envd-Deployments. Unter [Daemon-Konfiguration](configuration.md) findest du Start- und Listener-Einstellungen.

## Systeminformationen und Ressourcen-Monitoring

Lies statische Angaben zu Betriebssystem, Kernel, Architektur und CPU über EIP `initialize` oder `device.describe`. Im `connect`-Modus oder mit konfiguriertem OTLP-Export werden Ressourcen automatisch alle zehn Sekunden erfasst. Aktiviere für andere Startmodi `"monitoring"` im Daemon-JSON (`"monitoring": null` schaltet die Erfassung aus):

```json
{
  "monitoring": {
    "sample_interval_ms": 10000,
    "filesystems": {"workspace": "/workspace"}
  }
}
```

`sample_interval_ms` akzeptiert `1000`–`60000` ms. `filesystems` akzeptiert bis zu 16 benannte native absolute Pfade; `monitoring: {}` nutzt Standardwerte und erkennt lokale Dateisysteme automatisch. In Linux-Containern kannst du mit `"cgroup_v2_directory": "/sys/fs/cgroup/your-group"` CPU-, Speicher-, I/O- und PSI-Metriken auf den Container begrenzen.

Frage die zwischengespeicherte Messung über eine initialisierte Python-Verbindung `device` ab, ohne eine Session zu öffnen:

```python
info = (await device.describe()).system_info
report = await device.metrics()
if report.sample is not None:
    sample = report.sample
    print(sample.system.cpu_busy_percent, sample.system.memory_available_bytes)
    print(sample.sample_age_ms, sample.sequence)
```

| Messgruppe                                 | Wichtige Messwerte                                                                                                                                            |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `sample.system`                            | `cpu_busy_percent` (0–100), `logical_cpu_count`, `memory_total_bytes`, `memory_available_bytes`, `cpu_time_seconds`, Swap/Commit und Linux-`pressure`         |
| `sample.cgroup_v2`                         | Optionale cgroup-v2-Metriken unter Linux: CPU-Auslastung und -Drosselung, aktueller Speicher, Speicherereignisse und -limits, Task-Anzahl, Geräte-I/O und PSI |
| `sample.filesystems` & `local_filesystems` | Gesamte, freie und verfügbare Bytes sowie optionale Inodes für benannte Ziele und bis zu 16 automatisch erkannte lokale Mounts                                |
| `sample.network`, `disks`, `connections`   | Bis zu 64 Netzwerkadapter und 64 Blockgeräte mit kumulativen Zählern sowie zusammengefasste TCP-Zustände und Anzahl der UDP-Sockets                           |
| `sample.daemon`                            | Aktive Envd-Sessions, Befehlsgruppen, Dateiübertragungen, Transportverbindungen und gespeicherte Ausgabebytes                                                 |

Dedupliziere Zeitreihen nach `(device_id, generation, sample.sequence)`. Setze die Basiswerte für Raten zurück, wenn sich `generation` ändert oder kumulative Zähler sinken.

## Über Prometheus oder OpenTelemetry exportieren

Wähle pro Device **einen** Erfassungsweg, um doppelte Zeitreihen zu vermeiden:

### Nativer OTLP-Push (alle Transporte, auch ausgehendes `connect`)

```bash
export OTEL_METRICS_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_ENDPOINT=https://collector.example.com:4318
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_METRIC_EXPORT_INTERVAL=10000
a13n-envd connect https://host.example.com
```

| Umgebungsvariable                                                              | Verhalten                                                                                       |
| ------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` / `_METRICS_ENDPOINT`                            | Basis-URL (ergänzt `/v1/metrics`) oder exakte Metrik-URL                                        |
| `OTEL_EXPORTER_OTLP[_METRICS]_PROTOCOL`                                        | `http/protobuf` (Standard) oder `grpc` (typischerweise Port `4317`)                             |
| `OTEL_EXPORTER_OTLP[_METRICS]_HEADERS` / `_TIMEOUT`                            | Prozentkodierte `key=value`-Header und Export-Timeout in ms                                     |
| `OTEL_EXPORTER_OTLP[_METRICS]_CERTIFICATE`, `CLIENT_*`                         | Eigene PEM-Root-CA und optionales mTLS-Clientzertifikat samt Schlüssel                          |
| `OTEL_METRIC_EXPORT_INTERVAL`, `OTEL_SERVICE_NAME`, `OTEL_RESOURCE_ATTRIBUTES` | Push-Intervall in ms (Standard `60000`) und Ressourcen-Tags (`service.instance.id` = Device-ID) |

### Prometheus-HTTP-Scrape (`GET /metrics` am HTTP-Listener)

Binde das Bearer-Token des Listeners auf deinem Prometheus- oder OpenTelemetry-Collector-Host als Secret-Datei mit eingeschränktem Zugriff ein. Es berechtigt sowohl zu EIP-Zugriffen als auch zu `/metrics`:

```yaml
scrape_configs:
  - job_name: envd
    scrape_interval: 10s
    scrape_timeout: 5s
    scheme: https
    metrics_path: /metrics
    authorization:
      type: Bearer
      credentials_file: /run/secrets/envd-token
    tls_config:
      ca_file: /etc/prometheus/envd-ca.pem
    static_configs:
      - targets: [envd.example.com:8443]
```

### Zentrale Messreihen und Aktualität

| Zeitreihe                                                                        | Bedeutung                                                                                                  |
| -------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `envd_sample_available`, `envd_sample_fresh`, `envd_sample_age_seconds`          | Zustand des Messwert-Caches (`envd_sample_fresh == 0`, wenn das Alter `2 * sample_interval` überschreitet) |
| `envd_system_cpu_busy_ratio`, `envd_system_cpu_time_seconds_total`               | CPU-Auslastungsanteil des Hosts (`0`–`1`) und kumulierte Sekunden pro CPU-Modus                            |
| `envd_system_memory_total_bytes`, `envd_system_memory_available_bytes`           | Physischer Gesamtspeicher und verfügbarer Arbeitsspeicher des Hosts                                        |
| `envd_cgroup_cpu_usage_seconds_total`, `envd_cgroup_cpu_throttled_seconds_total` | CPU-Nutzungs- und Drosselungssekunden der cgroup v2 des Containers                                         |
| `envd_cgroup_memory_current_bytes`, `envd_cgroup_memory_events_total`            | Speichernutzung und OOM-/Limit-Ereignisse der cgroup v2 des Containers                                     |
| `envd_system_pressure_ratio`, `envd_cgroup_pressure_ratio`                       | Linux-PSI-Anteile in Fenstern von `10`/`60`/`300` Sekunden                                                 |
| `envd_filesystem_available`, `envd_filesystem_available_bytes`                   | Lesbarkeit benannter Dateisysteme und für das Konto verfügbare Bytes                                       |

Richte Warnungen sowohl für `up{job="envd"} == 0` als auch für `envd_sample_fresh{job="envd"} == 0` ein. Bei deaktiviertem Monitoring liefert `/metrics` `404`, bei ungültigen Zugangsdaten `401`.
