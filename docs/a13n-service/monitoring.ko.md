---
title: 모니터링 및 문제 해결
description: Service에서 Prometheus 메트릭과 OpenTelemetry 트레이스를 내보내고 HTTP 요청 ID로 워커의 실행을 추적합니다. 워크스페이스별 사용량과 비용도 조회합니다.
---

| 궁금한 점                                        | 확인할 곳                                                  |
| ------------------------------------------------ | ---------------------------------------------------------- |
| HTTP 요청이나 실행이 실패한 이유는 무엇입니까?   | [요청 또는 실행 문제 해결](#troubleshoot-a-request-or-run) |
| 워커나 대기열에서 작업 처리가 지연되고 있습니까? | [Prometheus 메트릭](#metrics)                              |
| 에이전트의 실행 시도 중에 어떤 일이 있었습니까?  | 시도별 [트레이스](inspect-runs.md#traces)                  |
| 토큰을 얼마나 사용했고 비용은 몇 달러입니까?     | [워크스페이스 사용량](#usage)                              |
| 샌드박스의 CPU, RAM 또는 디스크가 부족합니까?    | [환경 모니터링](environment-monitoring.md)                 |

## 요청 또는 실행 문제 해결

1. 응답에서 `X-Request-Id`(`error.request_id`)를 복사하고 `control` 로그에서 해당 `request_id`를 검색합니다(`Request finished`, `Run accepted`).
2. `control`과 `worker` 로그에서 `run_id`를 따라 실행 과정을 추적하고(`Run accepted` → `Attempt claimed` → `Attempt ended` → `Run sealed`) `GET /api/v1/runs/{run_id}`의 응답을 확인합니다.
3. [트레이스 설정](configuration.md#logs-metrics-and-traces)을 마쳤다면 `GET /api/v1/runs/{run_id}/attempts/{attempt_id}/trace`의 응답을 확인합니다.
4. 웹훅이나 이메일 전송이 지연되면 로그에서 `Outbox`(`outbox_id`, `kind`)를 검색하고 [아웃박스 처리 용량](operations.md#outbox-retention-and-capacity)을 확인합니다.

`service.toml`에서 로그를 JSON 형식으로 표준 출력에 기록하거나(기본값) 파일에 기록하고 순환하도록 설정합니다(`telemetry.log_file`, `log_file_max_mb`, `log_file_backups`).

트레이스 백엔드에서 `a13n.observation.metadata.agent_id`는 Service 실행의 주체인 에이전트를 식별하고, `a13n.observation.metadata.agent_revision_id`는 실행을 접수할 때 확정된 게시 리비전을 식별합니다. 인라인 하위 스팬은 해당 실행의 에이전트와 계속 연결됩니다. 별도로 접수한 하위 실행에는 자체 원본 에이전트 정보가 포함됩니다. 동적 스냅샷 실행은 원본 에이전트 ID를 유지하며 게시 리비전 필드는 생략합니다. 기존에 보관한 트레이스에는 새로 추가된 속성이 없을 수 있습니다. 이 경우에도 기존 경로로 조회할 수 있습니다.

## 메트릭

`server.port`와 다른 포트에서 비공개 Prometheus 리스너를 활성화하고 **모든 `control` 및 `worker` 복제본**에서 메트릭을 수집합니다. Grafana 대시보드와 알림은 [`deploy/monitoring`](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/monitoring)을 참조합니다.

```toml
[telemetry]
metrics_port = 9464
```

| 모니터링 항목                        | 주요 Prometheus 메트릭                                                                                     |
| ------------------------------------ | ---------------------------------------------------------------------------------------------------------- |
| HTTP 지연 시간 및 오류               | `http_server_request_duration_seconds`(`a13n_request_kind="api"`)                                          |
| 실행 처리량                          | `a13n_runs_accepted_total`, `a13n_runs_sealed_total`                                                       |
| 워커 포화도                          | `a13n_worker_slots`(`free`/`busy`), `a13n_attempt_queue_wait_seconds`, `a13n_attempt_duration_seconds`     |
| 대기열 적체                          | `a13n_backlog_size`, `a13n_backlog_oldest_age_seconds`(최근 갱신 시각은 `a13n_backlog_updated_seconds`)    |
| 아웃박스 및 주기적인 백그라운드 점검 | `a13n_outbox_deliveries_total`, `a13n_outbox_backlog_alert`, `a13n_outbox_dead`, `a13n_sweep_passes_total` |

설치한 앱 플러그인도 같은 리스너를 통해 사용자 지정 OpenTelemetry 메트릭을 내보낼 수 있습니다([사용자 지정 메트릭 보고](app-plugins.md#report-custom-metrics) 참조).

### 실시간 통화 용량 및 상태

워커 복제본마다 `worker.realtime_slots`를 설정합니다(기본값 8). 이 슬롯 풀은 배치 작업용 슬롯과 독립적입니다. 롤링 업데이트 중에도 새로 시작할 것으로 예상되는 통화를 처리할 수 있도록 여유 슬롯을 확보합니다. 같은 `[worker]` 설정에서 워크스페이스별 수용 한도도 지정합니다.

| 한도                      | 기본값 | 집계 대상                                                                     |
| ------------------------- | -----: | ----------------------------------------------------------------------------- |
| `realtime_call_limit`     |     32 | WebSocket과 WebRTC에서 접수했거나 진행 중인 실시간 통화                       |
| `realtime_pcm_limit`      |      8 | 접수했거나 진행 중인 WebSocket 통화. Service를 통해 PCM을 중계할 수 있습니다. |
| `realtime_accepted_limit` |     16 | 접수 후 워커 배정을 기다리는 실시간 실행                                      |
| `realtime_ticket_limit`   |    128 | 발급 후 아직 사용하지 않았고 만료되지 않은 연결 티켓                          |

Redis 연결 용량을 산정할 때 Service 프로세스당 최대 128개 연결을 사용하는 별도의 실시간 클라이언트 풀을 포함합니다. 여기에는 실시간 통화 기능이 시작될 때 사용하는 공유 Pub/Sub 구독 2개가 포함됩니다. 풀이 가득 차면 각 작업은 연결을 확보하기 위해 최대 `redis.timeout`만큼 기다립니다. 일반 Redis 클라이언트와 모든 복제본의 연결 수도 합산합니다. 통화 하나당 제어용 Redis Stream을 최대 2개 사용하며 각 Stream에는 항목이 512개씩 들어갑니다. 최대 동시 통화 수, 평소와 피크 시의 제어 프레임 크기, 최근 40초 이내에 종료되어 Stream이 아직 만료되지 않은 통화 수를 바탕으로 메모리 사용량을 추정합니다. PCM은 Pub/Sub을 거치며 프로세스별로 크기가 제한된 버퍼를 사용합니다. WebRTC 오디오는 공급자로 직접 전송됩니다. 예상 동시 통화 수를 기준으로 부하 테스트를 진행해 Redis 연결 수와 메모리 사용량을 모두 확인합니다.

| Prometheus 메트릭                           | 용도                                                                                                                                    |
| ------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| `a13n_worker_realtime_slots`                | 상태(`state`)별로 사용 가능한 실시간 슬롯과 사용 중인 슬롯을 확인하고 모든 워커의 값을 합산합니다.                                      |
| `a13n_realtime_connections_active`          | WebRTC 시그널링을 포함해 열려 있는 시그널링 WebSocket 수를 `transport`별로 확인합니다.                                                  |
| `a13n_realtime_handshakes_duration_seconds` | 접수부터 `ready`까지의 지연 시간과 핸드셰이크 결과(`transport`, `result`)를 확인합니다. 실패율과 시간 초과율에는 `_count`를 사용합니다. |
| `a13n_realtime_calls_ended_total`           | 시그널링 연결 종료 건수를 `transport`와 `reason`별로 확인합니다.                                                                        |
| `a13n_realtime_pcm_discontinuities_total`   | 감지된 PCM 누락을 `direction`(`ingress` 또는 `egress`)별로 확인합니다.                                                                  |
| `a13n_realtime_control_overflows_total`     | 순서가 보장되는 제어 메시지의 누락과 대기열 오버플로를 `side`(`control` 또는 `worker`)별로 확인합니다.                                  |
| `a13n_realtime_orphan_hangups_total`        | 연결이 끊긴 뒤 남은 WebRTC 통화의 정리 시도 횟수를 `result`별로 확인합니다.                                                             |

먼저 Operations 대시보드와 용량 및 실행 프리셋에서 선택적으로 제공하는 실시간 통화 알림을 확인합니다. 핸드셰이크 실패가 늘면 용량을 늘리기 전에 여유 슬롯, 핸드셰이크 시간 초과, 제어 메시지 오버플로를 비교합니다. `abandoned`에는 클라이언트 자체 시작 제한 시간이 지나 소켓을 닫은 경우도 포함되므로 별도로 추적합니다. 남은 통화를 종료하는 작업이 계속 실패하면 공급자 연결 상태나 정리에 사용하는 자격 증명을 점검합니다.

## 사용량

Console의 **Insights → Usage**에서 총 토큰 수, 캐시 비율, 미국 달러 기준 비용을 확인합니다. 워크스페이스 관리자는 구성원별로 필터링할 수 있습니다. API로 조회할 때는 RFC 3339 형식으로 시작 시각은 포함하고 종료 시각은 제외하는 `[start, end)` 구간을 지정합니다. 최대 조회 기간은 366일입니다.

```sh
curl --get "${A13N_SERVICE_URL%/}/api/v1/usage/overview" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  --data-urlencode "start=$START" \
  --data-urlencode "end=$END" \
  --data-urlencode "timezone=UTC"
```

페이지별 상세 내역은 `/api/v1/usage/agents`, `/api/v1/usage/models`, `/api/v1/usage/members`(`admin` 필요)에서 조회합니다. 실행, 스레드, 세션별 요약은 `GET /api/v1/usage`에서 확인합니다([실행 점검](inspect-runs.md#usage) 참조).

### 정기 예산 설정하기

워크스페이스 관리자는 **Insights → Usage → Budgets**에서 **New budget**을 선택한 뒤 워크스페이스, 에이전트 또는 서비스 계정을 대상으로 미국 달러 또는 토큰 단위의 한도를 설정할 수 있습니다. 일별 또는 월별 주기, 시간대, 초기화 시각을 선택합니다. 월별 초기화 날짜는 매월 1일부터 28일 사이로 지정할 수 있습니다.

한도에 도달해도 작업을 계속 받으려면 **Notify only**를 선택합니다. 기록된 누계가 한도에 도달했을 때 새 실행을 차단하려면 **Block and notify**를 선택합니다. 필요하면 사전 경고 임곗값을 설정합니다. 외부 엔드포인트로 알림을 보내려면 [예산 웹훅](webhooks.md#budget-alerts)을 사용합니다. 달러 단위 예산에는 비용을 알 수 있는 모델 사용분만 집계합니다. 가격 정보가 없는 요청은 계속 허용되며 예산 화면에 별도로 표시됩니다.

예산 화면에는 다음 자동 초기화 시각이 현지 시간으로 정확하게 표시됩니다. 차단을 즉시 해제하려면 한도를 높이거나 **Reset current period**를 선택합니다. 수동으로 초기화하면 누계는 0부터 다시 시작하고 사용 내역과 다음 초기화 시각은 유지됩니다. 동시에 접수한 작업으로 인해 누계가 한도를 넘을 수 있으므로 화면에 표시되는 진행률로 실제 사용량을 확인합니다.

HTTP API에서는 `/api/v1/budgets`로 예산을 관리합니다. 변경, 삭제, 초기화 요청을 보내기 전에 예산의 `ETag`를 읽고 `If-Match`에 지정합니다. 워크스페이스 관리자는 서비스 계정 예산을 조회하고 모든 유형의 예산을 관리할 수 있습니다.

<span id="bind-and-verify-an-environment"></span> <span id="system-information-and-resource-monitoring"></span>
