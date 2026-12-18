---
title: Monitoramento e métricas de dispositivos
sidebarTitle: Monitoramento
description: Colete telemetria de CPU, memória, disco e rede de hosts e contêineres Envd e exporte métricas via Prometheus ou OTLP.
---

Monitore a integridade de hosts, contêineres, sistemas de arquivos e daemons nas suas implantações Envd. Para configurar a inicialização do daemon e o listener, veja [Configuração do daemon](configuration.md).

## Informações do sistema e monitoramento de recursos

Consulte informações estáticas sobre o sistema operacional, kernel, arquitetura e CPU via `initialize` ou `device.describe` do EIP. No modo `connect`, ou quando a exportação OTLP está configurada, o Envd coleta amostras a cada 10 segundos. Nos demais modos de inicialização, habilite `"monitoring"` no JSON do daemon. `"monitoring": null` desativa a amostragem:

```json
{
  "monitoring": {
    "sample_interval_ms": 10000,
    "filesystems": {"workspace": "/workspace"}
  }
}
```

`sample_interval_ms` aceita de `1000` a `60000` ms. `filesystems` aceita até 16 caminhos nativos absolutos e nomeados; `monitoring: {}` aplica os padrões e a descoberta automática dos sistemas de arquivos locais. Contêineres Linux podem adicionar `"cgroup_v2_directory": "/sys/fs/cgroup/your-group"` para métricas de CPU, memória, E/S e PSI no escopo do contêiner.

Consulte a amostra em cache por uma conexão Python `device` inicializada, sem abrir uma sessão:

```python
info = (await device.describe()).system_info
report = await device.metrics()
if report.sample is not None:
    sample = report.sample
    print(sample.system.cpu_busy_percent, sample.system.memory_available_bytes)
    print(sample.sample_age_ms, sample.sequence)
```

| Grupo de amostras                          | Observações principais                                                                                                                                 |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `sample.system`                            | `cpu_busy_percent` (0–100), `logical_cpu_count`, `memory_total_bytes`, `memory_available_bytes`, `cpu_time_seconds`, swap/commit e `pressure` no Linux |
| `sample.cgroup_v2`                         | Uso e limitação de CPU, memória atual, eventos e limites de memória, contagem de tarefas, E/S do dispositivo e PSI; opcional no cgroup v2 do Linux     |
| `sample.filesystems` e `local_filesystems` | Bytes totais, livres e disponíveis e inodes opcionais nos destinos nomeados e em até 16 montagens locais descobertas                                   |
| `sample.network`, `disks`, `connections`   | Até 64 interfaces de rede e 64 dispositivos de bloco com contadores acumulados, além do estado TCP agregado e contagens de sockets UDP                 |
| `sample.daemon`                            | Sessões ativas do Envd, grupos de comandos, transferências de arquivos, conexões de transporte e bytes de saída retida                                 |

Elimine duplicatas de séries temporais por `(device_id, generation, sample.sequence)` e reinicie as referências de cálculo das taxas quando `generation` mudar ou os contadores acumulados diminuírem.

## Exportação via Prometheus ou OpenTelemetry

Escolha **um** caminho de ingestão por dispositivo para evitar séries duplicadas:

### Envio OTLP nativo (todos os transportes, inclusive a saída `connect`)

```bash
export OTEL_METRICS_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_ENDPOINT=https://collector.example.com:4318
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_METRIC_EXPORT_INTERVAL=10000
a13n-envd connect https://host.example.com
```

| Variável de ambiente                                                           | Comportamento                                                                                                |
| ------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------ |
| `OTEL_EXPORTER_OTLP_ENDPOINT` / `_METRICS_ENDPOINT`                            | URL base (acrescenta `/v1/metrics`) ou URL exata de métricas                                                 |
| `OTEL_EXPORTER_OTLP[_METRICS]_PROTOCOL`                                        | `http/protobuf` (padrão) ou `grpc` (geralmente na porta `4317`)                                              |
| `OTEL_EXPORTER_OTLP[_METRICS]_HEADERS` / `_TIMEOUT`                            | Cabeçalhos `key=value` com codificação por porcentagem e timeout de exportação em ms                         |
| `OTEL_EXPORTER_OTLP[_METRICS]_CERTIFICATE`, `CLIENT_*`                         | CA raiz personalizada em PEM e par opcional de certificado e chave do cliente para mTLS                      |
| `OTEL_METRIC_EXPORT_INTERVAL`, `OTEL_SERVICE_NAME`, `OTEL_RESOURCE_ATTRIBUTES` | Intervalo de envio em ms (padrão `60000`) e etiquetas de recurso (`service.instance.id` = ID do dispositivo) |

### Coleta HTTP pelo Prometheus (`GET /metrics` em listeners HTTP)

Monte o token Bearer do listener em um arquivo privado com acesso restrito no host do Prometheus ou do OpenTelemetry Collector. O token autoriza acesso tanto ao EIP quanto a `/metrics`:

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

### Principais séries e atualidade das amostras

| Série                                                                            | Significado                                                                                        |
| -------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| `envd_sample_available`, `envd_sample_fresh`, `envd_sample_age_seconds`          | Estado do cache de amostras (`envd_sample_fresh == 0` quando a idade supera `2 * sample_interval`) |
| `envd_system_cpu_busy_ratio`, `envd_system_cpu_time_seconds_total`               | Fração de uso da CPU do host (`0`–`1`) e segundos acumulados por modo                              |
| `envd_system_memory_total_bytes`, `envd_system_memory_available_bytes`           | Capacidade física e memória disponível no host                                                     |
| `envd_cgroup_cpu_usage_seconds_total`, `envd_cgroup_cpu_throttled_seconds_total` | Segundos de uso e de limitação de CPU do contêiner em cgroup v2                                    |
| `envd_cgroup_memory_current_bytes`, `envd_cgroup_memory_events_total`            | Uso de memória e eventos de OOM ou de limite no contêiner em cgroup v2                             |
| `envd_system_pressure_ratio`, `envd_cgroup_pressure_ratio`                       | Frações de PSI no Linux nas janelas de `10`/`60`/`300` segundos                                    |
| `envd_filesystem_available`, `envd_filesystem_available_bytes`                   | Indica se o sistema de arquivos nomeado pode ser lido e quantos bytes estão disponíveis à conta    |

Configure alertas para `up{job="envd"} == 0` e `envd_sample_fresh{job="envd"} == 0`. Se o monitoramento estiver desativado, `/metrics` retorna `404`. Credenciais inválidas resultam em `401`.
