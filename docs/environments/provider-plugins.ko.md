---
title: 제공자 카탈로그 확장
sidebarTitle: 제공자 플러그인
description: 사용자 정의 실행 환경 어댑터와 관리 드라이버를 Harness, Harness UI, Service에서 로드하는 Python 진입점 플러그인으로 패키징합니다.
---

호스트에서 제공자 카탈로그를 구성하거나 새 제공자를 구현할 때 이 가이드를 사용하세요. 내장 런타임 설정은 [제공자 및 런타임](providers.md)을 참고하세요.

## 제공자 카탈로그와 플러그인

`ProviderCatalog`로 호스트에서 지원하는 정의만 허용하세요. 같은 불변 카탈로그를 모델, 웹, 커넥터, 메모리, 실행 환경 도메인에서 사용합니다.

진입점 `acme`와 실행 환경 타입 `acme_sandbox`를 공개하는 플러그인을 설치한 후 선택한 내장 정의와 함께 로드하세요.

```python
from a13n_harness.providers.catalog import ProviderCatalog
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers
from a13n_harness.providers.plugins import load_provider_plugins

plugins = load_provider_plugins(("acme",))
catalog = ProviderCatalog(
    (
        *select_builtin_environment_providers(("direct_local", "docker")),
        *(item for plugin in plugins for item in plugin.manifest.environment),
    )
)
definition = catalog.require("acme_sandbox")
```

로더는 이름을 지정한 진입점만 가져옵니다. 선택 목록이 비어 있으면 설치 메타데이터도 검색하지 않습니다. 배포 패키지, 버전, 가져오기 출처를 보고하고 이름이 중복됐거나 형식이 잘못됐거나 누락됐거나 모호하면 거부합니다. 카탈로그는 중복 제공자 타입도 거부하므로 플러그인이 내장 제공자를 가릴 수 없습니다. 플러그인 코드를 바꿨다면 호스트를 다시 시작하세요.

플러그인을 배포하려면 배포 패키지의 `pyproject.toml`에 다음 진입점을 추가합니다.

```toml
[project.entry-points."a13n_harness.providers.plugins"]
acme = "acme_agent_environment:manifest"
```

`acme_agent_environment`에서 앞서 정의한 `ACME_SANDBOX`를 포함하는 매니페스트를 내보냅니다.

```python
from a13n_harness.providers.plugins import ProviderManifest

manifest = ProviderManifest(api_version=1, environment=(ACME_SANDBOX,))
```

실행 환경 정의는 다음 순서로 만듭니다.

1. 고정 `type`과 표시 이름, 필요한 경우 HTTPS 설정 링크를 선택합니다.
2. 계정 설정, 자격 증명, 대상 레시피의 모델을 각각 정의합니다.
3. 실행 메타데이터를 제공합니다. 관리용으로 별도의 Service `EnvironmentManagementDefinition`을 구성합니다.
4. 대상을 고정한 `EnvironmentConnector`를 반환하는 순수 함수 `connector_factory`를 구현합니다. 항상 사용하는 `session_recovery` 키워드 인수를 받고 `None`도 받아들여야 합니다. 네이티브 구현에서는 인수는 받되 세션 힌트를 생성하지 않습니다.
5. `open()`을 호출할 때마다 고유한 `execution_id`와 작업을 가진 준비된 새 `EnvironmentExecution`을 반환합니다.
6. 정본 상태를 변경하지 않고 대상 참조를 검증합니다. 생성, 시작, 교체, 갱신, 제거는 실행의 열기·검사·닫기 범위에서 분리해 관리 계층에 맡깁니다.

실행 가능한 [제공자 플러그인 예제](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins)와 [공통 플러그인 규약](../a13n-harness/plugins.md#provider-plugins)을 따르세요. 내장 백엔드의 전체 관리 절차, 저장된 상태로 다시 연결하는 방법, 제거는 [제공자 예제](examples.md)를 참고하세요.
