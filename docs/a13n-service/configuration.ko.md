---
title: Service 설정하기
description: service.toml에서 PostgreSQL, Redis, S3 객체 스토리지, 암호화 키 링, 아웃바운드 네트워크 정책, Kubernetes 샌드박스, 텔레메트리를 설정합니다.
---

Service를 설정하려면 공유 저장소를 연결하고 영구 보관할 암호화 키를 지정한 뒤 `control`과 `worker` 역할을 시작합니다. `--role all`로 두 역할을 함께 실행할 수도 있습니다. 모든 필드와 기본값은 [설정 레퍼런스](configuration-reference.md)를 참조합니다.

## 설정 위치와 우선순위

설정을 `service.toml`에 저장하고 하위 명령 **앞에** `--config service.toml`을 지정하거나 `A13N_SETTINGS_FILE`을 설정합니다. 개별 필드는 `A13N_<SECTION>__<FIELD>` 형식의 환경 변수로 재정의합니다(예: `A13N_WORKER__SLOTS=6`). 맵, 목록, 중첩 섹션은 `A13N_AUTH__MAIL`처럼 해당 환경 변수에 전체 값을 JSON으로 지정합니다.

```toml
[server]
host = "0.0.0.0"
port = 8000
public_url = "https://agents.example.com"
trusted_proxies = ["10.0.0.0/8"]

[database]
url = "postgresql+psycopg://a13n_service@db.internal:5432/a13n_service"

[redis]
url = "redis://redis.internal:6379/0"

[objects]
backend = "s3"
bucket = "a13n-service-objects"
region = "us-east-1"

[providers]
return_urls = ["https://agents.example.com/connections/callback"]

[telemetry]
log_format = "json"
```

Service를 시작하고 준비 상태를 확인합니다.

```sh
a13n-service --config service.toml run --role all
curl --fail --silent --show-error https://agents.example.com/readyz
```

조직 관리자는 **Settings → Organization → General**에서 안정 버전 릴리스와 보안 공지를 확인할 수 있습니다. 오프라인 환경에서는 `A13N_CONTROL__UPDATE_NOTICES_ENABLED=false`를 설정해 PyPI와 GitHub에 대한 조회를 중지합니다.

## 필수 인프라

모든 역할(`control`, `worker`, `all`)은 동일한 PostgreSQL, Redis, 객체 스토리지, 암호화 키를 공유해야 합니다.

- **PostgreSQL(`database.url`):** 상태를 영구 저장합니다(`postgresql+psycopg://`). [스키마 마이그레이션](operations.md#schema-migrations)을 참조합니다.
- **Redis(`redis.url`):** 실시간 출력 스트림, 대기 중인 작업 깨우기, 요청률 제한, 모니터링 조율에 사용합니다.
- **객체 스토리지(`objects.*`):** 단일 호스트에서는 `backend = "local"`과 공유 `root`를 사용하고, 여러 호스트에서는 `backend = "s3"`를 사용합니다. Alibaba Cloud OSS와 같은 공급자에 맞춰 `addressing_style`을 `"auto"`, `"path"`, `"virtual"` 중 하나로 설정할 수 있습니다. S3 호환 스토리지가 스트리밍 체크섬 트레일러를 거부하면 `AWS_REQUEST_CHECKSUM_CALCULATION=when_required`를 설정합니다.
- **암호화 키(`encryption.*`):** 저장된 자격 증명, 토큰, 이메일 링크를 AES-GCM으로 보호합니다. 공유 `encryption.key_file`(권한 `0600`)을 사용하거나 다음과 같이 키 링을 직접 지정합니다.

```sh
export A13N_ENCRYPTION__ACTIVE_KEY_ID=primary
export A13N_ENCRYPTION__KEYS="{\"primary\": \"$(openssl rand -base64 32)\"}"
```

키를 교체하려면 `keys`에 새 ID를 추가하고 `active_key_id`를 새 ID로 변경합니다. 기존 레코드를 복호화할 수 있도록 이전 키도 보관합니다.

## HTTP 서버, 인증 및 이메일

- **HTTP 서버(`[server]`):** `public_url`에 외부 HTTPS 출처(origin)를 지정하고 `trusted_proxies`에 리버스 프록시의 IP 주소나 CIDR 범위를 나열합니다. 역할을 분리해 배포하고 워커가 내부 주소로 `control`에 접속한다면 `control_url`을 사용합니다.
- <span id="identity-and-mail"></span>**인증 및 이메일(`[auth.mail]`):** 초대, 비밀번호 재설정, 이메일 주소 변경 링크를 이메일로 보내려면 암호화 키와 함께 SMTP를 설정합니다.

```toml
[encryption]
key_file = "/var/lib/a13n/encryption.key"

[auth.mail]
smtp_host = "smtp.example.com"
smtp_port = 587
smtp_security = "starttls"
sender = "agents@example.com"
```

## 아웃바운드 요청

Service에서 비공개 Ollama, vLLM, Langfuse, MCP 서버 또는 웹훅에 직접 연결하려면 `providers.private_network_access`를 `allow_local`로 설정합니다. 기본값은 `deny`이며 환경 변수는 `A13N_PROVIDERS__PRIVATE_NETWORK_ACCESS`입니다.

Service는 기본적으로 공급자, MCP, 웹훅 대상에 HTTPS를 요구합니다. 필요하면 신뢰할 수 있는 내부 HTTP 출처를 명시적으로 허용합니다.

```toml
[providers]
private_network_access = "allow_local"
http_origins = ["http://host.docker.internal:11434"]
```

직접 연결에서도 알려진 클라우드 메타데이터 주소는 계속 차단됩니다. 프록시, Envd 워크로드, 브라우저 샌드박스에는 각자의 네트워크 정책이 적용됩니다. [실행별 네트워크 옵션](execution-options.md#private-network-access)을 참고하세요.

실행별로 허용할 대상 목록은 `options.configuration.allowed_hosts`로 전달할 수 있습니다([호스트 규칙](../a13n-harness/context.md#host-rules-and-regular-expressions) 참조).

### 아웃바운드 프록시

모델, MCP, 커넥터, 웹, 웹훅으로 나가는 트래픽에 프록시를 사용하려면 각 Service 프로세스나 컨테이너에 `http_proxy`, `https_proxy`, `no_proxy`를 설정합니다. 로컬 디버깅을 위해 `A13N_OUTBOUND_TLS_VERIFY=false`를 명시적으로 설정한 경우에만 TLS 검증이 비활성화됩니다([아웃바운드 TLS 검증](../a13n-harness/models.md#outbound-tls-verification) 참조).

## 실행

각 `worker`는 최대 `worker.slots`개까지 실행 시도를 동시에 처리합니다(기본값 `128`, 범위 `1`~`1024`). `service.toml`에서 관련 한도를 함께 조정합니다.

- **워커 실행 시도 및 임대:** `worker.max_attempts`, `lease_seconds`, `authority_seconds`.
- **위임 및 수신함:** `worker.child_depth`, `child_count`, `control.inbox_count`, `inbox_bytes`.
- **실행을 유지하는 도구 및 정상 종료 대기:** `tool_executions.max_active`(기본값 `64`), `shutdown_grace_seconds`(`300`), `finalization_seconds`(`10`).
- **실시간 통화:** `[worker]`에서 전용 워커 슬롯과 워크스페이스별 통화 수용 한도를 설정합니다([실시간 통화 용량](monitoring.md#realtime-capacity-and-health) 참조). WebRTC 클라이언트에 STUN 또는 TURN 서버를 제공하려면 `control.realtime_ice_servers`를 설정합니다(기본값은 빈 목록이며 [설정 레퍼런스](configuration-reference.md#control) 참조).
- **플러그인:** `plugins.keys`에 설치된 Harness 플러그인 팩토리 중 사용을 허용할 항목을 지정합니다.

### 모델 호출 재시도

일시적인 업스트림 과부하처럼 재시도할 수 있는 원인으로 모델 호출이 중단되면 Service는 현재 워커의 실행 시도 안에서 모델을 다시 호출합니다. 워커는 주 에이전트와 서브에이전트에 같은 설정을 적용합니다. 기본적으로 연속 8회까지 시도하며, 최초 호출 후 최대 7회까지 재시도합니다. 첫 재시도 전에는 1~2초를 기다립니다. 7회 모두 재시도하면 총 대기 시간은 91~182초입니다. 모델 요청에 걸리는 시간은 별도로 더해집니다.

`service.toml`에서 시도 횟수와 대기 시간을 조정합니다.

```toml
[worker]
model_recovery_max_attempts = 8
model_recovery_backoff_initial_seconds = 2.0
model_recovery_backoff_max_seconds = 60.0
```

필드 하나만 재정의하려면 `A13N_WORKER__MODEL_RECOVERY_MAX_ATTEMPTS=10`처럼 해당 환경 변수를 설정합니다. 대기 시간 중 하나를 `0`으로 설정하면 즉시 재시도합니다. 한 번만 시도하려면 `model_recovery_max_attempts`를 `1`로 설정합니다. 두 대기 시간이 모두 양수라면 초기 대기 시간은 최대 대기 시간 이하여야 합니다. 허용 범위는 [설정 레퍼런스](configuration-reference.md#worker)를 참조합니다.

## 로그, 메트릭 및 트레이스

`telemetry.log_level`과 `log_format`(`json`)을 설정하고, 필요하면 로그 순환을 지원하는 `log_file`을 지정합니다. Prometheus 수집용으로 별도의 `telemetry.metrics_port`를 설정합니다([모니터링](monitoring.md#metrics) 참조).

| `telemetry.trace_backend` | 필수 설정                                                 |
| ------------------------- | --------------------------------------------------------- |
| `none`                    | 기본값(트레이싱 비활성화)                                 |
| `langfuse` (Bearer)       | `trace_url`, `langfuse_project_id`, `langfuse_secret_key` |
| `langfuse` (HTTP Basic)   | `trace_url`, `langfuse_public_key`, `langfuse_secret_key` |
| `logfire`                 | `trace_url`, `logfire_write_token`, `logfire_read_token`  |

Langfuse 인증 방식은 하나만 선택하세요. Service는 트레이스를 내보내고 조회할 때 같은 인증 정보를 사용합니다.

필요에 따라 `telemetry.trace_environment`로 배포 환경(`deployment.environment.name`)을, `telemetry.trace_release`로 릴리스(`langfuse.release`)를 트레이스에 기록할 수 있습니다. 각 값은 최대 256자이며 공백이 아닌 문자를 하나 이상 포함해야 합니다.

`telemetry.trace_content`를 `none`, `standard`, `full` 중 하나로 설정해 프롬프트와 도구 페이로드를 내보내는 범위를 제어합니다.

트레이스를 내보낼 때 gzip을 사용하며, OTLP/HTTP 요청 하나당 압축 전 protobuf 크기를 16 MiB로 제한합니다. 백엔드나 프록시의 제한이 더 작다면 `A13N_OTLP_TRACES_MAX_REQUEST_BYTES`에 더 작은 바이트 수를 지정합니다. 표준 환경 변수 `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION`과 `OTEL_EXPORTER_OTLP_TRACES_TIMEOUT`으로 트레이스 압축 방식과 요청별 제한 시간을 재정의할 수 있습니다. 이 변수를 지정하지 않으면 해당하는 공통 `OTEL_EXPORTER_OTLP_*` 변수를 사용합니다.

## 환경 모니터링

`monitoring.enabled`의 기본값은 `true`입니다. `monitoring.collectors.vmagent` 또는 `.alloy`에서 풀 방식 수집기를 설정합니다([수집기 초기 설정](environment-collectors.md#bootstrap-an-optional-collector) 참조). 필요하면 선택한 워크스페이스에 프리셋을 게시합니다.

```toml
[monitoring.deployment_preset]
name = "Deployment metrics"
collector = "vmagent"
query_endpoint = "https://metrics.example.com"
workspace_ids = ["ws_example"]
```

## Kubernetes 환경

Helm으로 Kubernetes 샌드박스 Pod를 활성화합니다(`kubernetesEnvironments.enabled: true`, `namespace: agent-sandboxes`, 신뢰할 수 있는 사설 네트워크에서는 `allowPlaintextEnvd: true`). 또는 `control`과 `worker` 양쪽에 동일한 클러스터 프로필을 선언합니다.

```toml title="service.toml"
[environments.kubernetes_clusters.in-cluster]
authentication = "in_cluster"
namespaces = ["agent-sandboxes"]
ownership_id = "production-service"
sandbox_service_account = "agent-sandbox"
allow_plaintext_envd = true
```

Kubernetes 외부에서 로컬 `kind` 클러스터에 연결할 때는 `authentication = "kubeconfig"`와 함께 `kubeconfig`, `context`, `allow_port_forward = true`를 지정합니다(`kubectl` 필요). 그런 다음 [Kubernetes 샌드박스](environments.md#kubernetes-sandboxes)에 따라 워크스페이스 공급자와 템플릿을 만듭니다.

## Kubernetes 브라우저

NetworkPolicy와 PVC를 지원하는 Kubernetes 1.32 이상에서 Helm으로 매니지드 Chromium Pod를 활성화합니다(`kubernetesBrowsers.enabled: true`, `namespace: agent-browsers`). 그런 다음 Console에서 공급자를 설정합니다([브라우저 가이드](browsers.md#kubernetes) 참조).

## 관련 가이드

- [워크스페이스 프로비저닝 설정하기](workspace-provisioning.md)
- [Docker Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose) 및 [Helm 차트](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes)로 배포하기
