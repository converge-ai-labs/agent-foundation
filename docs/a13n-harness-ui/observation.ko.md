---
title: Harness UI 실행 추적
sidebarTitle: 추적
description: Harness UI의 OpenTelemetry 추적과 메트릭을 Logfire, Langfuse 또는 로컬 OTLP 수집기로 내보내 프롬프트, 도구 스팬, 토큰 사용량을 확인합니다.
---

실행에 시간이 걸린 구간, 사용한 모델과 도구, 이어서 실행할 상태의 저장 여부는 추적으로 확인합니다. 추적은 기본으로 꺼져 있습니다. [첫 대화](setup.md)를 확인하고 OTLP/HTTP 수집기를 준비하거나 아래의 로컬 개발 절차를 사용합니다.

## 자동 OTLP 내보내기 활성화

1. **`none`으로 내보내기를 확인합니다.** Bash 호환 터미널에서 수집기 URL과 인증 정보를 설정합니다. Langfuse나 Logfire를 사용한다면 아래 해당 섹션의 엔드포인트와 헤더를 사용하세요.

   ```bash
   export A13N_HARNESS_TRACE_LEVEL=verbose
   export A13N_HARNESS_TRACE_CONTENT=none
   export A13N_HARNESS_METRICS=off
   export OTEL_SERVICE_NAME=a13n-harness-ui
   export OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local
   export OTEL_TRACES_EXPORTER=otlp
   export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
   export OTEL_EXPORTER_OTLP_ENDPOINT=https://your-collector.example
   export OTEL_EXPORTER_OTLP_HEADERS='Authorization=YOUR_COLLECTOR_CREDENTIAL'
   ```

   `a13n-harness-ui` 또는 `a13n-harness-ui webui`를 시작하고 짧은 테스트 메시지를 보냅니다. 수집기에서 `harness_ui.root`, `harness.run` 및 모델 스팬을 찾습니다. `none`에서는 소요 시간과 ID를 볼 수 있으며 프롬프트와 응답 본문은 생략됩니다.

2. **`standard`로 내용을 확인합니다.** 내보내기 정책에서 대화 기록과 도구 내용 전송을 허용한다면 `export A13N_HARNESS_TRACE_CONTENT=standard`를 실행하고 Harness UI를 다시 시작한 뒤 새 메시지를 보냅니다. 새 추적에서 모델 메시지와 도구 결과를 확인하세요.

환경 변수는 CLI, WebUI 또는 임베딩 앱을 시작하기 **전에** 설정해야 합니다. `OTEL_EXPORTER_OTLP_ENDPOINT`는 기본 URL이고, 신호별 `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`는 `/v1/traces`를 포함해야 합니다. 백엔드를 바꿀 때는 충돌하는 `OTEL_EXPORTER_OTLP_TRACES_*` 재정의를 지웁니다.

호스트 제공자가 없으면 앱이 비공개 OTLP/HTTP 추적 제공자를 만듭니다. 자동 설정은 `OTEL_TRACES_EXPORTER=otlp` 또는 `none`과 `http/protobuf`를 지원합니다. 표준 OTel 리소스, 샘플링, 배치, TLS, 시간 제한 설정이 적용됩니다. `OTEL_SDK_DISABLED=true`는 자동 SDK 설정을 막습니다. 메트릭에는 별도로 설정한 미터 제공자가 필요합니다.

앱의 자동 내보내기는 gzip을 사용하며, 요청당 압축 전 protobuf를 16 MiB로 제한합니다. 수집기나 프록시가 더 작은 요청을 요구하면 `A13N_OTLP_TRACES_MAX_REQUEST_BYTES`를 더 작은 바이트 수로 지정합니다. 압축은 `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` 또는 `OTEL_EXPORTER_OTLP_COMPRESSION`으로 재정의합니다.

추적이 도착하지 않으면 엔드포인트, 자격 증명, 신호별 재정의, 샘플링 설정, [로컬 진단](automation-and-troubleshooting.md#logs-updates-and-exit)을 확인합니다. 답변으로 모델 실행을, 수집기의 추적 표시로 내보내기를 확인합니다. 대화 기록은 추적이나 백엔드의 보존 기간과 별도로 유지됩니다.

## Langfuse

해당 리전의 엔드포인트나 자체 호스팅 URL을 사용합니다. Bearer 인증에는 Langfuse 토큰과 프로젝트 ID를 입력하세요.

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://cloud.langfuse.com/api/public/otel
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=Bearer%20YOUR_TOKEN,langfuse-project-id=YOUR_PROJECT_ID,x-langfuse-ingestion-version=4'
```

Basic 인증을 사용하려면 헤더를 다음 줄로 바꿉니다. `public-key:secret-key`를 한 줄의 Base64 문자열로 인코딩하세요. 두 예시 모두 OTLP를 통해 v4 실시간 수집을 사용합니다.

```bash
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=Basic%20BASE64_PUBLIC_KEY_COLON_SECRET_KEY,x-langfuse-ingestion-version=4'
```

Langfuse에서 스레드 ID를 `session.id`로 검색합니다. 각 턴에는 별도의 추적이 있습니다. 인라인 하위 실행은 세션을 공유하고 비동기 하위 실행은 자체 스레드 ID를 `session.id`로 사용해 연결된 새 추적을 시작합니다. `root_thread_id`로 필터링하면 관련 추적을 모두 볼 수 있습니다.

## Logfire

같은 추적 정책을 유지하고 엔드포인트와 헤더를 모두 바꿉니다.

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://logfire-us.pydantic.dev
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=YOUR_LOGFIRE_WRITE_TOKEN'
```

프로젝트의 쓰기 토큰과 리전을 사용합니다. EU 프로젝트는 `https://logfire-eu.pydantic.dev`를 사용합니다. Harness가 이미 에이전트를 계측하므로 `logfire.instrument_pydantic_ai()`를 추가로 호출하지 않습니다.

이미 Logfire 또는 OTel 제공자를 소유한 임베딩 호스트라면 해당 제공자를 앱에 전달합니다. [임베딩](embedding.md)의 비동기 진입점에서 `settings`와 `configuration_path`를 로드한 뒤 다음 통합 코드를 사용합니다.

```python
from a13n_harness import HarnessInstrumentation, HarnessTraceContent
from a13n_harness_ui.app import open_harness_ui_app

instrumentation = HarnessInstrumentation(
    tracer_provider=provider,
    trace_content=HarnessTraceContent.NONE,
)
async with open_harness_ui_app(
    settings,
    configuration_path=configuration_path,
    instrumentation=instrumentation,
) as app:
    thread = await app.create_thread()
    receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Say hello.")
    operation = await app.wait_root_operation(receipt.receipt_id)
    print(operation.status)
```

여기서 `provider`는 호스트가 이미 구성한 추적 제공자입니다. 명시적으로 계측 설정을 전달하면 환경 변수 기반 선택보다 우선하며, `None`을 직접 지정하면 UI/Harness 관측을 끕니다. 기본 선택에서는 `A13N_HARNESS_*` 정책이 기존 전역 OTel 제공자를 사용할 수 있습니다. 어떤 외부 제공자를 사용하든 내보내기와 종료는 호스트가 담당합니다. 앱은 제공자를 교체하거나 내보내기를 추가하지 않습니다.

두 제공자 경로 모두 UI/Harness 메타데이터 보강을 지원합니다. 별도로 계측한 SDK는 임베딩 호스트가 관리합니다. 기존 `HarnessUiSpanProcessor`는 더 이상 제공하지 않습니다.

## 저장소에서 개발

준비한 [소스 체크아웃](installation.md#run-from-source)에서 로컬 Langfuse를 시작한 뒤 앱 스모크 테스트를 실행합니다.

```bash
make langfuse-up
make harness-ui-smoke
```

스모크 테스트는 로컬 스크립트 모델을 사용하고 스레드 및 실행 ID를 출력합니다. Langfuse에서 루트 추적 두 개와 연결된 하위 추적을 찾습니다. 임시 인스턴스를 `var/harness-ui-smoke/<id>/`에 보관하며 실제 모델 자격 증명은 필요하지 않습니다.

대화형 작업을 추적하려면 `make cli`를 실행합니다. 체크아웃 로컬 설정과 데이터를 사용하며 Git에서 무시하는 `dev/harness-ui/.env`를 명시적으로 로드합니다. 실행기는 이 비공개 파일이 없으면 예제에서 만들고, 파일이 있으면 유지합니다. 실제 대화에 사용하기 전에 파일의 콘텐츠 정책을 확인합니다. `CLI_ARGS`는 일반 CLI 옵션을 전달하고 `HARNESS_UI_ENV`는 다른 비공개 환경 파일을 선택합니다.

별도의 Harness 개발 워크플로는 `dev/harness/.env`와 `make harness-dev HARNESS_ARGS=summary`를 사용합니다. 이 실행기는 `opentelemetry-instrument`로 제공자를 초기화합니다. Harness UI 실행기는 앱의 자동 설정을 사용합니다.

## 배포 환경

새 관측 데이터에 `local` 레이블을 붙이려면 `OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local`을 설정합니다. 개발 템플릿에는 이 값이 이미 포함되어 있습니다. 기존 비공개 환경 파일의 다른 리소스 속성과 합친 뒤 앱을 재시작합니다. 셸에서 내보낸 값이 파일보다 우선합니다.

이 레이블은 실행 환경 프로필이나 마운트 이름과 별도로 배포 환경을 나타냅니다. 기존 추적의 레이블은 그대로 유지됩니다. 외부 제공자를 쓰는 호스트는 그 제공자에 배포 리소스를 설정해야 합니다.

## 루트부터 실행 추적 읽기

1. `harness_ui.root`를 열고 하위 구간은 `harness_ui.subagent`를 엽니다. 작업 상태와 스레드 및 실행 ID를 확인합니다. 앱 스팬에는 실행 외에 준비 및 이어서 실행할 상태의 저장도 포함됩니다.
2. `configuration`을 펼쳐 캡처한 에이전트, 모델, 기능, 통합, 실행 환경을 확인합니다. 제한된 이 요약에는 프롬프트, 자격 증명, 엔드포인트, 파일 시스템 루트가 들어 있지 않습니다.
3. `harness.run`과 모델 및 도구 스팬에서 시간, 복구, 사용량, 비용을 확인합니다. 요청 수준 모델 필드에는 모델 리졸버가 적용한 변경이 표시됩니다.
4. 위임 작업은 `root_thread_id`로 필터링합니다. 하위 구간은 `parent_thread_id`, `subagent_role`, `execution_id`, `segment_index`로 식별합니다. 재개한 하위 실행은 스레드 및 세션 ID를 유지하고 `resumed_from_execution_id`를 추가하지만 새 추적을 시작합니다.

하위 실행의 디스패치 Link는 유효한 라이브 추적 컨텍스트를 연결합니다. 영속적인 실행 계보는 그 컨텍스트보다 오래 남을 수 있으므로, 재개한 하위 실행에 라이브 상위 컨텍스트가 없으면 새 추적을 시작합니다. 일반 취소는 스팬 오류가 아닌 취소로 기록합니다.

### 호스트 단계와 스킬 검사

| 스팬 또는 필드                        | 확인할 내용                                               |
| ------------------------------------- | --------------------------------------------------------- |
| `harness_ui.prepare`                  | 설정, 상태 로드, 실행 환경 준비가 성공했는지              |
| `harness_ui.finalize`                 | 실행 환경 마무리와 이어서 실행할 상태의 저장이 성공했는지 |
| `a13n.phase.step`                     | 준비나 마무리 중 어느 단계가 실패했는지                   |
| `a13n.ui.continuation.status`         | 다음 실행에서 이어갈 상태를 선택했는지                    |
| 작업 루트와 `harness.run`의 스킬 요약 | 스레드에서 어떤 스킬이 제공됐고 어떤 스킬을 읽었는지      |

답변이 보이는데 앱 작업이 실패했다면 다시 시도하기 전에 마무리 단계를 확인합니다. Harness 실행이 성공해도 저장에 실패할 수 있습니다. 스팬에는 `SKILL.md`를 읽은 사실이 기록됩니다. 이후의 도구 호출과 출력을 살펴 에이전트가 절차를 적용한 방식을 확인합니다.

## 수집하는 콘텐츠와 제한

실제 대화를 내보내기 전에 콘텐츠 정책을 선택합니다.

| `A13N_HARNESS_TRACE_CONTENT` | 캡처 내용                                                                          |
| ---------------------------- | ---------------------------------------------------------------------------------- |
| `none`                       | 구조 진단만 기록하고 일반 실행 본문은 생략합니다.                                  |
| `standard`                   | 작업 루트의 현재 제출 내용과 최종 출력, 네이티브 모델 및 도구 콘텐츠를 기록합니다. |
| `full`                       | 표준 콘텐츠에 더해 업스트림 바이너리와 요청 매개변수를 캡처합니다.                 |

작업 루트의 입력과 출력은 각각 8 KiB로 제한합니다. 값이 없거나 일부만 보인다면 `a13n.input.capture`, `a13n.output.capture`, 잘림 표시를 확인합니다. 루트는 네이티브 미디어를 설명하되 바이너리, 전체 기록, 자격 증명, 원본 예외, 체크포인트 본문을 복사하지 않습니다. 업스트림 모델과 도구 스팬에는 각자의 캡처 규칙이 적용됩니다. `none`에서도 예외, 에이전트 설명, 메타데이터, 도구 스키마가 나타날 수 있습니다. 내보내기 정책을 고를 때 [Harness 추적](../a13n-harness/observation.md)을 참고합니다.

종료 시 활성 작업과 협업 리소스가 닫힌 다음 앱이 자체 내보내기의 남은 데이터를 전송합니다. 이벤트 루프 밖에서 정해진 대기 시간 안에 처리합니다. 내보내기는 최선형이며, 작업을 재개할 때는 로컬 저장소에 기록된 스레드 상태를 기준으로 합니다.
