---
title: Monitoreo y métricas de dispositivos
sidebarTitle: Monitoreo
description: Recopila telemetría de CPU, memoria, disco y red de equipos y contenedores con Envd y exporta métricas mediante Prometheus u OTLP.
---

Supervisa el estado de los equipos, los contenedores, los sistemas de archivos y los daemons de tus despliegues de Envd. Para el arranque y los ajustes de escucha, consulta [Configuración del daemon](configuration.md).

## Información del sistema y monitoreo de recursos

Consulta la identidad estática del sistema operativo, el kernel, la arquitectura y la CPU con `initialize` o `device.describe` de EIP. El muestreo de recursos se ejecuta automáticamente cada 10 segundos en modo `connect` o cuando se configura la exportación por OTLP. Para otros modos de arranque, habilita `"monitoring"` en el JSON del daemon (`"monitoring": null` desactiva el muestreo):

```json
{
  "monitoring": {
    "sample_interval_ms": 10000,
    "filesystems": {"workspace": "/workspace"}
  }
}
```

`sample_interval_ms` admite de `1000` a `60000` ms y `filesystems` acepta hasta 16 rutas absolutas nativas con nombre (`monitoring: {}` aplica los valores predeterminados y detecta automáticamente los sistemas de archivos locales). En contenedores Linux puedes añadir `"cgroup_v2_directory": "/sys/fs/cgroup/your-group"` para obtener métricas de CPU, memoria, E/S y PSI del contenedor.

Consulta la muestra en caché desde una conexión `device` de Python ya inicializada, sin abrir una sesión:

```python
info = (await device.describe()).system_info
report = await device.metrics()
if report.sample is not None:
    sample = report.sample
    print(sample.system.cpu_busy_percent, sample.system.memory_available_bytes)
    print(sample.sample_age_ms, sample.sequence)
```

| Grupo de muestras                          | Observaciones principales                                                                                                                                               |
| ------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `sample.system`                            | `cpu_busy_percent` (0–100), `logical_cpu_count`, `memory_total_bytes`, `memory_available_bytes`, `cpu_time_seconds`, swap y memoria comprometida, y `pressure` en Linux |
| `sample.cgroup_v2`                         | Datos opcionales de cgroup v2 en Linux: uso y limitación de CPU, memoria actual, eventos y límites, recuentos de tareas, E/S de dispositivos y PSI                      |
| `sample.filesystems` y `local_filesystems` | Bytes totales, libres y disponibles e inodos opcionales de los destinos con nombre y hasta 16 montajes locales detectados                                               |
| `sample.network`, `disks`, `connections`   | Hasta 64 interfaces de red y 64 dispositivos de bloques con contadores acumulativos, más recuentos por estado TCP y de sockets UDP                                      |
| `sample.daemon`                            | Sesiones de Envd activas, grupos de comandos, transferencias de archivos, conexiones de transporte y bytes de salida retenidos                                          |

Deduplica las series temporales por `(device_id, generation, sample.sequence)` y reinicia la línea base de las tasas cuando cambie `generation` o disminuyan los contadores acumulativos.

## Exportar mediante Prometheus u OpenTelemetry

Elige **una sola** vía de ingestión por dispositivo para evitar series duplicadas:

### Envío nativo por OTLP (todos los transportes, incluido `connect` saliente)

```bash
export OTEL_METRICS_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_ENDPOINT=https://collector.example.com:4318
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_METRIC_EXPORT_INTERVAL=10000
a13n-envd connect https://host.example.com
```

| Variable de entorno                                                            | Comportamiento                                                                                                      |
| ------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` / `_METRICS_ENDPOINT`                            | URL base (añade `/v1/metrics`) o URL exacta de métricas                                                             |
| `OTEL_EXPORTER_OTLP[_METRICS]_PROTOCOL`                                        | `http/protobuf` (predeterminado) o `grpc` (por lo general, puerto `4317`)                                           |
| `OTEL_EXPORTER_OTLP[_METRICS]_HEADERS` / `_TIMEOUT`                            | Encabezados `key=value` con codificación porcentual y tiempo de espera de exportación en ms                         |
| `OTEL_EXPORTER_OTLP[_METRICS]_CERTIFICATE`, `CLIENT_*`                         | CA raíz en PEM y par opcional de certificado y clave de cliente para mTLS                                           |
| `OTEL_METRIC_EXPORT_INTERVAL`, `OTEL_SERVICE_NAME`, `OTEL_RESOURCE_ATTRIBUTES` | Intervalo de envío en ms (`60000` por defecto) y etiquetas del recurso (`service.instance.id` = ID del dispositivo) |

### Recolección HTTP con Prometheus (`GET /metrics` en escuchas HTTP)

Monta el token Bearer del punto de escucha en un archivo de secretos con acceso restringido en el equipo de Prometheus u OpenTelemetry Collector. El token autoriza tanto EIP como `/metrics`:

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

### Series de métricas principales y vigencia de las muestras

| Serie                                                                            | Significado                                                                                             |
| -------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| `envd_sample_available`, `envd_sample_fresh`, `envd_sample_age_seconds`          | Estado de la caché de muestreo (`envd_sample_fresh == 0` si la antigüedad supera `2 * sample_interval`) |
| `envd_system_cpu_busy_ratio`, `envd_system_cpu_time_seconds_total`               | Proporción de CPU ocupada en el equipo (`0`–`1`) y segundos acumulados por modo                         |
| `envd_system_memory_total_bytes`, `envd_system_memory_available_bytes`           | Capacidad física y memoria disponible en el equipo                                                      |
| `envd_cgroup_cpu_usage_seconds_total`, `envd_cgroup_cpu_throttled_seconds_total` | Segundos de uso y limitación de CPU en el cgroup v2 del contenedor                                      |
| `envd_cgroup_memory_current_bytes`, `envd_cgroup_memory_events_total`            | Uso de memoria y eventos de agotamiento y de límite en el cgroup v2 del contenedor                      |
| `envd_system_pressure_ratio`, `envd_cgroup_pressure_ratio`                       | Proporciones PSI de Linux en ventanas de `10`/`60`/`300` s                                              |
| `envd_filesystem_available`, `envd_filesystem_available_bytes`                   | Accesibilidad en lectura del sistema de archivos con nombre y bytes disponibles para la cuenta          |

Configura alertas tanto para `up{job="envd"} == 0` como para `envd_sample_fresh{job="envd"} == 0`. Con el monitoreo desactivado, `/metrics` devuelve `404`. Si las credenciales no son válidas, devuelve `401`.
