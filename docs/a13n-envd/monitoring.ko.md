---
title: 디바이스 모니터링과 지표
sidebarTitle: 모니터링
description: Envd 디바이스에서 호스트와 컨테이너의 CPU, 메모리, 디스크, 네트워크 텔레메트리를 수집하고 Prometheus 또는 OTLP로 지표를 내보냅니다.
---

Envd 배포 전반의 호스트, 컨테이너, 파일 시스템, 데몬 상태를 모니터링합니다. 데몬 기동과 리스너 설정은 [데몬 구성](configuration.md)을 참조하세요.

## 시스템 정보와 리소스 모니터링

OS, 커널, 아키텍처, CPU의 정적 정보는 EIP의 `initialize` 또는 `device.describe`에서 읽습니다. `connect` 모드이거나 OTLP 내보내기를 구성했다면 리소스 표본을 10초마다 자동으로 수집합니다. 다른 시작 모드에서는 데몬 JSON의 `"monitoring"`을 활성화합니다. `"monitoring": null`로 설정하면 수집을 끕니다.

```json
{
  "monitoring": {
    "sample_interval_ms": 10000,
    "filesystems": {"workspace": "/workspace"}
  }
}
```

`sample_interval_ms`에는 `1000`–`60000`ms를 지정할 수 있습니다. `filesystems`에는 이름을 붙인 네이티브 절대 경로를 최대 16개 지정할 수 있으며, `monitoring: {}`는 기본값에 로컬 파일 시스템 자동 탐색을 더해 사용합니다. Linux 컨테이너에서 `"cgroup_v2_directory": "/sys/fs/cgroup/your-group"`을 추가하면 컨테이너 범위의 CPU, 메모리, I/O 및 PSI 지표를 수집할 수 있습니다.

초기화한 Python `device` 연결에서 세션을 열지 않고 캐시된 표본을 조회합니다.

```python
info = (await device.describe()).system_info
report = await device.metrics()
if report.sample is not None:
    sample = report.sample
    print(sample.system.cpu_busy_percent, sample.system.memory_available_bytes)
    print(sample.sample_age_ms, sample.sequence)
```

| 표본 그룹                                   | 주요 지표                                                                                                                                          |
| ------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| `sample.system`                             | `cpu_busy_percent`(0–100), `logical_cpu_count`, `memory_total_bytes`, `memory_available_bytes`, `cpu_time_seconds`, 스왑 및 커밋, Linux `pressure` |
| `sample.cgroup_v2`                          | 선택 항목인 Linux cgroup v2의 CPU 사용량과 스로틀링, 현재 메모리 사용량과 이벤트 및 한도, 태스크 수, 디바이스 I/O, PSI                             |
| `sample.filesystems` 및 `local_filesystems` | 이름을 지정한 대상과 자동 탐색된 로컬 마운트 최대 16개의 전체·여유·사용 가능 바이트 수 및 선택적 inode 지표                                        |
| `sample.network`, `disks`, `connections`    | 네트워크 인터페이스 최대 64개와 블록 디바이스 최대 64개의 누적 카운터, TCP 상태별 집계, UDP 소켓 수                                                |
| `sample.daemon`                             | 활성 Envd 세션, 명령 그룹, 파일 전송, 전송 연결, 보존된 출력의 바이트 수                                                                           |

`(device_id, generation, sample.sequence)`를 기준으로 시계열의 중복을 제거하고, `generation`이 바뀌거나 누적 카운터가 감소하면 변화율의 기준값을 초기화합니다.

## Prometheus 또는 OpenTelemetry로 내보내기

시계열이 중복되지 않도록 디바이스마다 수집 경로를 **하나** 선택합니다.

### 네이티브 OTLP 푸시(아웃바운드 `connect`를 포함한 모든 전송 방식)

```bash
export OTEL_METRICS_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_ENDPOINT=https://collector.example.com:4318
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_METRIC_EXPORT_INTERVAL=10000
a13n-envd connect https://host.example.com
```

| 환경 변수                                                                      | 동작                                                                             |
| ------------------------------------------------------------------------------ | -------------------------------------------------------------------------------- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` / `_METRICS_ENDPOINT`                            | 기본 URL(`/v1/metrics`가 붙음) 또는 정확한 지표 URL                              |
| `OTEL_EXPORTER_OTLP[_METRICS]_PROTOCOL`                                        | `http/protobuf`(기본값) 또는 `grpc`(일반적으로 포트 `4317`)                      |
| `OTEL_EXPORTER_OTLP[_METRICS]_HEADERS` / `_TIMEOUT`                            | 퍼센트 인코딩된 `key=value` 헤더 및 내보내기 제한 시간(ms)                       |
| `OTEL_EXPORTER_OTLP[_METRICS]_CERTIFICATE`, `CLIENT_*`                         | 사용자 지정 PEM 루트 CA와 선택적 mTLS 클라이언트 인증서 및 키 쌍                 |
| `OTEL_METRIC_EXPORT_INTERVAL`, `OTEL_SERVICE_NAME`, `OTEL_RESOURCE_ATTRIBUTES` | 푸시 간격(ms, 기본값 `60000`)과 리소스 태그(`service.instance.id` = 디바이스 ID) |

### Prometheus HTTP 스크레이프(HTTP 리스너의 `GET /metrics`)

Prometheus 또는 OpenTelemetry Collector 호스트에서 리스너의 Bearer 토큰을 접근을 제한한 시크릿 파일로 마운트합니다. 이 토큰은 `/metrics`와 EIP 양쪽의 접근을 허용합니다.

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

### 주요 시계열과 최신성

| 시계열                                                                           | 의미                                                                                                        |
| -------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| `envd_sample_available`, `envd_sample_fresh`, `envd_sample_age_seconds`          | 표본 수집 캐시의 상태. 표본의 경과 시간이 `2 * sample_interval`을 넘으면 `envd_sample_fresh == 0`이 됩니다. |
| `envd_system_cpu_busy_ratio`, `envd_system_cpu_time_seconds_total`               | 호스트 CPU 사용 비율(`0`–`1`)과 모드별 누적 시간(초)                                                        |
| `envd_system_memory_total_bytes`, `envd_system_memory_available_bytes`           | 호스트의 물리 메모리 전체 용량과 사용 가능 용량                                                             |
| `envd_cgroup_cpu_usage_seconds_total`, `envd_cgroup_cpu_throttled_seconds_total` | 컨테이너 cgroup v2 CPU 사용 및 스로틀링 시간(초)                                                            |
| `envd_cgroup_memory_current_bytes`, `envd_cgroup_memory_events_total`            | 컨테이너 cgroup v2 메모리 사용량과 OOM 및 한도 이벤트                                                       |
| `envd_system_pressure_ratio`, `envd_cgroup_pressure_ratio`                       | `10`초, `60`초, `300`초 구간의 Linux PSI 비율                                                               |
| `envd_filesystem_available`, `envd_filesystem_available_bytes`                   | 이름을 지정한 파일 시스템의 읽기 가능 여부와 계정에서 사용 가능한 바이트 수                                 |

`up{job="envd"} == 0`과 `envd_sample_fresh{job="envd"} == 0` 모두에 알림을 설정합니다. 모니터링을 끄면 `/metrics`가 `404`를 반환하며 자격 증명이 잘못되면 `401`을 반환합니다.
