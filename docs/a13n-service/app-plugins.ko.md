---
title: App 플러그인으로 Service 확장하기
description: 신뢰할 수 있는 Python App 플러그인을 패키징하고 설치해 Service에 사용자 지정 API, Console 페이지, 데이터베이스 테이블, Harness 플러그인, 메트릭을 추가합니다.
---

App 플러그인은 Service의 인증, 워크스페이스, 에이전트 런타임을 그대로 사용하면서 도메인별 API(`/api/v1/apps/<app_id>/...`), 조직별 백그라운드 순회 작업, Harness 플러그인 팩터리, PostgreSQL 테이블, Console UI 페이지를 추가합니다.

> [!IMPORTANT]
> App 플러그인은 Service 프로세스 안에서 Service와 동일한 권한으로 실행됩니다. 모든 `control` 및 `worker` 프로세스(또는 `all` 프로세스)에 동일한 패키지 버전을 설치하고, 각 App을 조직별로 활성화합니다.

## App 프로젝트를 만들고 로컬에서 실행하기

[App 플러그인 템플릿](https://github.com/converge-ai-labs/agent-foundation/tree/template/app-plugin)으로 독립 프로젝트를 생성한 다음 로컬 스택을 시작합니다.

```bash
uvx cookiecutter gh:converge-ai-labs/agent-foundation --checkout template/app-plugin
cd my-service-app
make dev
```

`make dev`는 PostgreSQL과 Redis를 시작하고 마이그레이션을 실행한 뒤 핫 리로드를 켠 상태로 Service를 실행합니다. Service는 객체를 로컬의 `.a13n-dev/objects`에 저장하고 로컬 조직을 처음 만들 때 App을 자동으로 활성화합니다. 이후에는 Console의 **Settings → Organization → App plugins**에서 App을 활성화하거나 비활성화할 수 있습니다. 전체 구현 예제는 [`examples/service-app-plugin`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/service-app-plugin)을 참고합니다.

## App 정의 등록하기

`a13n_service.app_plugins` 아래에 인수를 받지 않는 팩터리를 등록합니다. 엔트리 포인트 이름은 `AppDefinition.app_id`와 일치해야 합니다.

```toml title="pyproject.toml"
[project.entry-points."a13n_service.app_plugins"]
"acme.reports" = "acme_reports.app:definition"
```

```python title="acme_reports/app.py"
from a13n_service.app_definitions import AppDefinition
from a13n_service.tenancy.app_plugins import app_router
from a13n_service.tenancy.requests import Actor, WorkspaceId

router = app_router("acme.reports")


@router.get(
    "/summary",
    name="get_acme_report_summary",
    openapi_extra={"x-a13n-mcp": True, "x-a13n-mcp-effect": "read"},
)
async def summary(actor: Actor, workspace_id: WorkspaceId) -> dict[str, str]:
    return {"workspace_id": workspace_id, "requested_by": actor.id}


def definition() -> AppDefinition:
    return AppDefinition(app_id="acme.reports", name="Reports", routers=(router,))
```

- **`factory_keys`:** App이 소유하는 Harness 플러그인 팩터리를 지정합니다. 팩터리는 `a13n_harness.plugins`에 등록합니다([플러그인과 확장](../a13n-harness/plugins.md#publish-a-plugin-factory) 참고). 예: `factory_keys=frozenset({"acme.audit"})`.
- **`OrganizationSweep`와 `startup`:** 프로세스별 리소스에는 `startup(runtime, stack)`을 사용합니다. App이 활성화된 조직에서 복제본이 여러 개여도 주기적인 백그라운드 작업을 안전하게 처리하려면 `OrganizationSweep`를 사용합니다.

## 프로세스 내 App SDK와 실행 상태 확정 알림 사용하기

`a13n_service.app_sdk`를 가져오면 Service의 기본 스레드와 스케줄, App이 소유한 이그레스 자격 증명을 비즈니스 테이블과 함께 원자적으로 관리할 수 있습니다.

- **스레드 및 메시지 제출:** App 테이블의 행을 잠그기 전에 `threads.prepare_admission(session, runtime, workspace_id, principal_id, app_id=...)`을 호출합니다. 그런 다음 `run` 권한이 있는 워크스페이스 서비스 계정으로 `threads.create_thread_in_transaction` 또는 `threads.submit_message_in_transaction`을 호출합니다. `threads.update_thread_resources`로 루트 스레드 및 그 환경을 공유하는 하위 스레드를 업데이트합니다.
- **App 소유 이그레스 자격 증명:** `egress.create_app_credential`, `rotate_app_credential`, `revoke_app_credential`로 토큰을 관리합니다. App 상태와 함께 커밋하려면 각각의 `*_in_transaction` 함수를 사용합니다. 활성 세션에는 커밋이 완료된 뒤 알림이 전달됩니다.
- **스레드 이그레스 바인딩:** 유휴 상태인 공유 스레드 하위 트리에서 `set_secrets`(`egress.SecretReference`) 또는 `remove_envs`를 지정해 `threads.update_app_egress_secrets`를 호출합니다. 기존 목적지와 다른 소유자의 시크릿은 유지합니다. 아직 설정하지 않은 바인딩을 초기화할 때는 `initial_destinations`를 전달합니다. 예를 들어 `a13n_envd_client.eip.v1`의 `AllowlistDestinations(mode="allowlist", hosts=("api.example.com",))`를 사용할 수 있습니다.
- **실행 상태 확정 알림:** `AppDefinition(run_seals=(...,))`에 `RunSealSubscription(callback, timeout=5)`를 등록합니다. 기본적으로 실행이 `completed`, `failed`, `cancelled` 중 하나로 종료되면 알림을 보냅니다. `waiting`도 구독하려면 `RunSealSubscription`에 `statuses=frozenset({"completed", "failed", "cancelled", "waiting"})`를 전달합니다. 알림은 누락되거나 중복될 수 있으므로 `OrganizationSweep`에서 영속 상태를 기준으로 처리 결과를 확인하고 누락된 작업을 처리합니다.

## 비즈니스 데이터 저장하기

`AppDatabase`로 App의 PostgreSQL 테이블과 마이그레이션을 관리합니다. 네이티브 리소스 ID는 App 테이블의 값으로 저장합니다. 이 노트는 Workspace ID를 인덱스가 있는 문자열로 저장합니다.

```python title="acme_reports/models.py"
from a13n_service.app_database import AppDatabase
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

database = AppDatabase("acme.reports", migrations="acme_reports:migrations")


class Base(DeclarativeBase):
    metadata = database.metadata


class Note(Base):
    __tablename__ = database.name("notes")
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[str] = mapped_column(index=True)
    body: Mapped[str]
```

`app_router`는 핸들러를 호출하기 전에 Workspace의 `read` 권한과 조직의 App 활성화 여부를 확인합니다. 노트를 추가하기 전에 `write` 권한을 명시적으로 확인하고 App 쿼리는 권한이 확인된 Workspace로 제한합니다. 읽기에는 `short_session`, 쓰기에는 `transaction`을 사용합니다. 두 함수 모두 `a13n_service.app_sdk`에서 가져옵니다.

```python title="acme_reports/app.py (continued)"
from a13n_service.app_sdk import require_workspace_access, transaction
from a13n_service.tenancy.requests import CurrentRuntime
from pydantic import BaseModel

from .models import Note, database


class NoteCreate(BaseModel):
    body: str


@router.post("/notes", name="create_acme_note", status_code=204)
async def create_note(note: NoteCreate, actor: Actor, workspace_id: WorkspaceId, runtime: CurrentRuntime) -> None:
    async with transaction(runtime.storage) as session:
        await require_workspace_access(session, actor, workspace_id, "write")
        session.add(Note(workspace_id=workspace_id, body=note.body))
```

`AppDefinition`에 `database=database`를 전달한 뒤 테스트용 PostgreSQL URL을 사용해 마이그레이션을 작성하고 검증합니다.

```bash
a13n-service apps db init --app acme.reports
a13n-service apps db revision --app acme.reports -m "create notes" --scratch-url "$APP_TEST_POSTGRES_URL"
a13n-service apps db check --app acme.reports --scratch-url "$APP_TEST_POSTGRES_URL"
```

`worker` 복제본이 시작되기 전에 `control`, `all` 또는 `a13n-service migrate`로 코어 및 설치된 App의 스키마를 업그레이드합니다.

네이티브 ORM 조인과 외래 키는 필요한 경우에만 사용합니다. `AppDatabase.reference(...)`를 사용하면 참조 대상 테이블의 마이그레이션 소유권을 가져오지 않고 네이티브 외래 키를 해석할 수 있습니다. 네이티브 테이블은 SDK 호환성 계약의 범위 밖입니다. App을 테스트한 Service 버전을 고정하고 두 업그레이드를 조율한 뒤, 대상 스키마에서 마이그레이션 이력과 업그레이드 경로를 검증합니다.

## Console 페이지 추가하기

`@a13n/console`을 외부 의존성으로 두고 프런트엔드 ESM 엔트리를 번들링합니다. `AppContribution`을 기본으로 내보내고 `Frontend`를 `AppDefinition`에 연결합니다.

```tsx
import { React, bridgeVersion, useApp, useQuery } from "@a13n/console";
import type { AppContribution } from "@a13n/console";

function ReportsPage() {
  const app = useApp();
  const summary = useQuery({
    queryKey: app.queryKey("summary"),
    queryFn: async ({ signal }) => (await app.request("/summary", { signal })).json(),
  });
  return <div>{summary.data?.workspace_id}</div>;
}

export default {
  bridge: bridgeVersion,
  pages: [{ id: "reports", label: { en: "Reports", "zh-CN": "报告" }, component: ReportsPage }],
} satisfies AppContribution;
```

```python
from a13n_service.app_plugins import Frontend

frontend = Frontend(
    package="acme_reports", directory="static", entry="index.js", styles=("index.css",)
)
```

편집기 자동 완성과 `make typecheck`에 필요한 TypeScript 선언은 다음 명령으로 내보냅니다.

```bash
python -m a13n_service.console_sdk frontend/.console-sdk/index.d.ts
```

## 사용자 지정 메트릭 보고하기

`opentelemetry-api`로 App의 접두사를 붙인 비즈니스 메트릭을 기록합니다. Service는 `/metrics` 엔드포인트에 호스트 메트릭과 함께 이 메트릭을 내보냅니다.

```python
from opentelemetry import metrics

meter = metrics.get_meter("acme.reports")
previews = meter.create_counter("acme.reports.previews", description="Report previews completed")
```

속성의 값 범위를 제한합니다. 워크스페이스, 사용자, 실행의 ID나 원본 URL, 시크릿을 메트릭 라벨로 사용하지 않습니다.

## App 배포 및 활성화하기

1. 모든 `control` 및 `worker` 환경에 정확히 같은 버전의 App wheel을 설치합니다. 자동 마이그레이션이 꺼져 있으면 `a13n-service migrate`를 실행합니다.
2. 필요하면 `service.toml`에서 최초 부트스트랩 시 App을 활성화하도록 설정합니다.

```toml
[plugins]
bootstrap_enabled_apps = ["acme.reports"]
```

3. **Settings → Organization → App plugins** 또는 API에서 설치한 App을 조직별로 활성화하거나 비활성화합니다. API를 사용할 때는 먼저 `GET`으로 조직의 ETag를 조회한 다음 `If-Match`와 `{"enabled": true}`를 담아 `PUT /api/v1/organizations/{org_id}/app-plugins/acme.reports`를 호출합니다. 이미 수락된 실행은 완료될 때까지 수락 당시의 활성 App 스냅샷을 유지합니다.
