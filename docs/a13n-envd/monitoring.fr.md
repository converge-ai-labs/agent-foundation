---
title: Supervision et métriques des appareils
sidebarTitle: Supervision
description: Collectez les métriques CPU, mémoire, disque et réseau des hôtes et conteneurs des appareils Envd, et exportez-les via Prometheus ou OTLP.
---

Surveillez l’état des hôtes, conteneurs, systèmes de fichiers et démons de vos déploiements Envd. Pour le lancement du démon et les paramètres d’écoute, consultez [Configuration du démon](configuration.md).

## Informations système et suivi des ressources

Récupérez les informations statiques (système d’exploitation, noyau, architecture et processeur) via les méthodes EIP `initialize` ou `device.describe`. L’échantillonnage des ressources s’effectue automatiquement toutes les 10 secondes en mode `connect` ou lorsque l’export OTLP est configuré. Pour les autres modes, activez `"monitoring"` dans le JSON du démon (`"monitoring": null` désactive l’échantillonnage) :

```json
{
  "monitoring": {
    "sample_interval_ms": 10000,
    "filesystems": {"workspace": "/workspace"}
  }
}
```

`sample_interval_ms` accepte une valeur de `1000` à `60000` ms. `filesystems` accepte jusqu’à 16 chemins absolus natifs nommés (`monitoring: {}` applique les valeurs par défaut et découvre automatiquement les systèmes de fichiers locaux). Les conteneurs Linux peuvent ajouter `"cgroup_v2_directory": "/sys/fs/cgroup/your-group"` pour obtenir des métriques CPU, mémoire, E/S et PSI propres au conteneur.

Récupérez l’échantillon en cache depuis une connexion Python `device` initialisée, sans ouvrir de Session :

```python
info = (await device.describe()).system_info
report = await device.metrics()
if report.sample is not None:
    sample = report.sample
    print(sample.system.cpu_busy_percent, sample.system.memory_available_bytes)
    print(sample.sample_age_ms, sample.sequence)
```

| Groupe d’échantillons                       | Observations principales                                                                                                                                                     |
| ------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `sample.system`                             | `cpu_busy_percent` (0 à 100), `logical_cpu_count`, `memory_total_bytes`, `memory_available_bytes`, `cpu_time_seconds`, swap et mémoire engagée, `pressure` sous Linux        |
| `sample.cgroup_v2`                          | Pour les cgroups v2 Linux, données facultatives d’utilisation CPU et de bridage, consommation mémoire, événements et limites, nombre de tâches, E/S des périphériques et PSI |
| `sample.filesystems` et `local_filesystems` | Nombre total d’octets, octets libres et disponibles, et éventuellement inodes pour les cibles nommées et jusqu’à 16 montages découverts                                      |
| `sample.network`, `disks`, `connections`    | Jusqu’à 64 interfaces réseau et 64 périphériques bloc avec compteurs cumulés, plus les états TCP agrégés et le nombre de sockets UDP                                         |
| `sample.daemon`                             | Sessions Envd actives, groupes de commandes, transferts de fichiers, connexions de transport et octets de sortie conservés                                                   |

Dédupliquez les séries temporelles par `(device_id, generation, sample.sequence)` et réinitialisez la base de calcul des débits lorsque `generation` change ou qu’un compteur cumulé diminue.

## Exporter via Prometheus ou OpenTelemetry

Choisissez **un seul** chemin de collecte par appareil pour éviter les séries en double :

### Envoi OTLP natif (tous les transports, y compris `connect` sortant)

```bash
export OTEL_METRICS_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_ENDPOINT=https://collector.example.com:4318
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_METRIC_EXPORT_INTERVAL=10000
a13n-envd connect https://host.example.com
```

| Variable d’environnement                                                       | Effet                                                                                                                       |
| ------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` / `_METRICS_ENDPOINT`                            | URL de base (ajoute `/v1/metrics`) ou URL exacte des métriques                                                              |
| `OTEL_EXPORTER_OTLP[_METRICS]_PROTOCOL`                                        | `http/protobuf` (par défaut) ou `grpc` (port `4317` en général)                                                             |
| `OTEL_EXPORTER_OTLP[_METRICS]_HEADERS` / `_TIMEOUT`                            | En-têtes `key=value` encodés avec des pourcentages et délai d’export en ms                                                  |
| `OTEL_EXPORTER_OTLP[_METRICS]_CERTIFICATE`, `CLIENT_*`                         | AC racine PEM personnalisée et paire certificat-clé client mTLS facultative                                                 |
| `OTEL_METRIC_EXPORT_INTERVAL`, `OTEL_SERVICE_NAME`, `OTEL_RESOURCE_ATTRIBUTES` | Intervalle d’envoi en ms (`60000` par défaut) et attributs de ressource (`service.instance.id` = identifiant de l’appareil) |

### Collecte HTTP Prometheus (`GET /metrics` sur les points d’écoute HTTP)

Montez le jeton Bearer du point d’écoute dans un fichier secret à accès restreint sur l’hôte Prometheus ou OpenTelemetry Collector. Ce jeton autorise l’accès à EIP comme à `/metrics` :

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

### Séries principales et fraîcheur des métriques

| Série                                                                            | Signification                                                                                     |
| -------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| `envd_sample_available`, `envd_sample_fresh`, `envd_sample_age_seconds`          | État du cache d’échantillonnage (`envd_sample_fresh == 0` si l’âge dépasse `2 * sample_interval`) |
| `envd_system_cpu_busy_ratio`, `envd_system_cpu_time_seconds_total`               | Taux d’occupation CPU de l’hôte (`0` à `1`) et secondes cumulées par mode                         |
| `envd_system_memory_total_bytes`, `envd_system_memory_available_bytes`           | Capacité mémoire physique de l’hôte et mémoire disponible                                         |
| `envd_cgroup_cpu_usage_seconds_total`, `envd_cgroup_cpu_throttled_seconds_total` | Utilisation CPU et secondes de bridage du cgroup v2 du conteneur                                  |
| `envd_cgroup_memory_current_bytes`, `envd_cgroup_memory_events_total`            | Utilisation mémoire et événements de manque de mémoire ou de limite du cgroup v2 du conteneur     |
| `envd_system_pressure_ratio`, `envd_cgroup_pressure_ratio`                       | Ratios PSI sur des fenêtres de `10`, `60` et `300` s                                              |
| `envd_filesystem_available`, `envd_filesystem_available_bytes`                   | Accessibilité en lecture des systèmes de fichiers nommés et octets disponibles pour le compte     |

Configurez des alertes sur `up{job="envd"} == 0` et `envd_sample_fresh{job="envd"} == 0`. `/metrics` renvoie `404` si la supervision est désactivée et `401` si les identifiants sont invalides.
