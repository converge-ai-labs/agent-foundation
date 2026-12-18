---
title: Service 운영하기
description: 제어 노드와 워커 규모를 조정하고 준비 상태를 확인합니다. 릴리스별 업그레이드 안내에 따라 상태를 백업하고 아웃박스 전송 설정을 조정합니다.
---

배포 환경의 공유 저장소와 암호화 키를 사용하도록 모든 `a13n-service` 하위 명령 **앞에** `--config service.toml`을 지정합니다.

## 프로세스 역할

| 역할          | 담당 기능                                                                                                |
| ------------- | -------------------------------------------------------------------------------------------------------- |
| `all`(기본값) | API, Console, 주기적인 백그라운드 점검, 자동 마이그레이션, 에이전트 실행                                 |
| `control`     | API, Console, SSE 스트림, 주기적인 백그라운드 점검                                                       |
| `worker`      | 에이전트 실행 시도를 할당받아 Harness로 처리합니다. HTTP로는 `/healthz`와 `/readyz` 프로브만 제공합니다. |

```sh
a13n-service --config service.toml run --role control
a13n-service --config service.toml run --role worker
```

모든 복제본에서 `/healthz`(`200 ok`)와 `/readyz`(`200 ready`)를 확인합니다. `"degraded": ["redis"]`는 Redis에 연결할 수 없지만 PostgreSQL에 영구 저장된 데이터는 계속 읽을 수 있다는 뜻입니다. 프로세스 관리자의 종료 유예 시간은 `worker.drain_seconds` + `tool_executions.shutdown_grace_seconds` + `finalization_seconds`의 합 이상으로 설정합니다.

## 백업

업그레이드 전에 다음 세 가지를 동일한 복구 시점에 맞춰 함께 백업합니다([업그레이드 안내](upgrade-notes.md) 참조).

1. **PostgreSQL:** 계정, 리소스, 실행 기록, 객체 참조 정보.
2. **객체 스토리지:** 체크포인트, 대화 기록, 에셋, 스킬 번들.
3. **암호화 키(`encryption.key_file` 또는 키 링):** 저장된 공급자 및 연결 시크릿을 복호화하는 데 필요합니다.

## 스키마 마이그레이션

`all`과 `control`은 시작할 때 PostgreSQL 권고 잠금을 사용해 자동으로 마이그레이션을 수행합니다(`database.auto_migrate = true`). `worker`는 마이그레이션을 수행하지 않습니다. 마이그레이션 전용 Job을 사용한다면 서비스를 제공하는 복제본에 `database.auto_migrate = false`를 설정하고 다음 명령을 실행합니다.

```sh
a13n-service --config service.toml migrate
a13n-service --config service.toml migrate --check
```

### 역할을 분리한 환경에 실시간 통화 기능 배포하기

1. 대상 이미지로 `a13n-service --config service.toml migrate`를 실행하고 마이그레이션 작업이 성공할 때까지 기다립니다.
2. 모든 `worker` 복제본을 대상 이미지로 교체합니다. 준비 상태를 확인하고 이전 버전의 워커가 모두 새 실행을 할당받지 않는 상태인지 확인한 뒤 다음 단계로 진행합니다.
3. `control` 복제본을 교체합니다. 테스트 통화를 시작해 `ready` 상태에 도달하고 정상적으로 종료되는지 확인합니다.

이 순서로 배포하면 새 제어 노드가 이전 버전의 워커에서 처리할 수 없는 실시간 실행을 받아들이는 일을 막을 수 있습니다. 워커가 종료를 위해 진행 중인 작업을 정리할 때 통화가 끝날 수 있습니다. 이전 실행의 종료가 확정되면 클라이언트는 해당 스레드에 다시 연결할 수 있습니다. [실시간 통화 용량과 메트릭](monitoring.md#realtime-capacity-and-health)을 참조합니다.

## 아웃박스 보관 기간과 처리 용량

웹훅, 이메일, 비동기 정리 작업은 영구 아웃박스를 통해 최소 한 번 전달됩니다. `service.toml`에서 작업 유형별로 보관 기간과 워커의 병렬 처리 수를 조정합니다.

```toml
[outbox.by_kind.webhook]
delivered_retention_seconds = 604800

[outbox.by_kind.checkpoint_cleanup]
delivered_retention_seconds = 3600
parallel = 2
```

모든 `all` 및 `control` 복제본을 대상으로 `a13n_outbox_backlog_alert == 1`과 `a13n_outbox_dead == 1`에 대한 알림을 설정합니다. vmagent 또는 Alloy로 풀 방식 모니터링을 할 때는 수집기마다 `writer = true`인 복제본을 정확히 하나만 실행합니다([수집기 초기 설정](environment-collectors.md#bootstrap-an-optional-collector) 참조).

## 운영자용 CLI 레퍼런스

| 명령(`a13n-service --config service.toml ...`)                | 용도                                                                                                         |
| ------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `bootstrap --email EMAIL [--password-stdin]`                  | 첫 조직, 워크스페이스, 관리자 계정 초기화([빠른 시작](get-started.md))                                       |
| `user disable --email EMAIL` / `user enable --email EMAIL`    | 사용자 계정 일시 중지 또는 재활성화([운영자의 계정 관리](identity.md#operator-account-control))              |
| `user reset-password --email EMAIL [--password-stdin]`        | 활성 상태인 로컬 비밀번호 계정의 비밀번호 재설정([운영자의 계정 관리](identity.md#operator-account-control)) |
| `migrate [--check]`                                           | 데이터베이스 스키마 업그레이드 또는 검증                                                                     |
| `migrate-run-objects [--apply --backup-dir PATH] [--limit N]` | 모든 복제본을 중지한 상태에서 이전 형식의 실행 객체 변환                                                     |
| `run [--role all\|control\|worker]`                           | Service 프로세스 시작                                                                                        |

<span id="convert-legacy-run-objects"></span>
