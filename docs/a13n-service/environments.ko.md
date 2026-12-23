---
title: 실행 환경
description: Service에서 Docker, Kubernetes, E2B, Daytona, Modal, Vercel, Sprites 샌드박스를 프로비저닝하고, 인스턴스를 직접 또는 템플릿으로 생성하며, 유휴 정책을 관리하고, 스레드에 영구 워크스페이스를 마운트합니다.
---

파일, 셸 명령 또는 데스크톱이 필요한 작업에는 에이전트에 실행 환경을 제공합니다.

실행 환경의 구성과 사용에는 네 가지 개념이 쓰입니다.

| 개념          | 설정 항목                                             | 결과                                                           |
| ------------- | ----------------------------------------------------- | -------------------------------------------------------------- |
| 공급자        | Docker 엔진, Kubernetes 클러스터 또는 클라우드 계정   | Service가 해당 위치에 인스턴스를 생성할 수 있습니다.           |
| 템플릿        | 이미지, CPU/메모리, 환경 변수, 유휴 시 중지·삭제 정책 | 인스턴스 할당에 재사용할 수 있는 선택적 설정입니다.            |
| 인스턴스      | 실행 중이거나 중지 또는 예약된 샌드박스               | 워크스페이스 파일과 프로세스, 실제 적용되는 정책을 보유합니다. |
| 스레드 마운트 | 인스턴스, 마운트 이름, 디렉터리, 권한                 | 스레드의 실행에서 인스턴스를 사용할 수 있게 합니다.            |

공급자를 직접 지정해 관리형 인스턴스를 만들거나 저장한 템플릿으로 인스턴스를 할당할 수 있습니다. 이미 운영 중인 장비도 [아웃바운드 Envd](#connect-a-client-computer) 또는 [직접 HTTP 연결](#register-an-external-target)로 연결할 수 있습니다.

## 워크스페이스 프로비저닝

직접 만들기 전에 **Environments → Templates**를 확인합니다.

- **Docker Compose 빠른 시작(Docker 소켓 사용):** **Docker** 공급자와 **Linux Sandbox** 템플릿을 자동으로 만듭니다. 템플릿에는 Python, Node.js, Git과 쓰기 가능한 `/workspace`가 포함됩니다.
- **소스에서 개발(`make dev`):** `var/dev/environments` 아래에 **Local** 공급자와 **Local Workspace** 템플릿을 만듭니다. 격리 없이 Service의 OS 사용자 권한으로 직접 실행합니다.

기본값을 변경하거나 로컬에서 빌드한 이미지를 사용하려면 [워크스페이스 프로비저닝 설정](workspace-provisioning.md#workspace-provisioning)을 참고하세요.

## 공급자

**Workspace settings → Providers → Environment**에서 환경 공급자를 추가합니다. 워크스페이스 `write` 권한이 필요합니다.

1. 런타임(Docker, E2B, Daytona, Modal, Vercel, Sprites, boxd, kosa8 또는 Local)을 선택하고 인증 정보를 입력합니다.
2. 저장하고 공급자를 활성화 상태로 둡니다.
3. Docker의 경우 **Test connection**을 클릭해 엔진에 접근할 수 있는지 확인합니다.

![Console의 샌드박스 및 환경 공급자 카탈로그](../../.github/assets/console-sandbox-providers.webp)

Cloudflare Containers를 사용하려면 **Cloudflare Containers**를 선택하고 계정 ID와 API 토큰을 입력한 뒤 **Deploy provider**를 클릭합니다.

- 백엔드별 설정 방법은 [공급자 가이드](../environments/providers.md), 레시피 필드는 [설정 레퍼런스](../environments/configuration-reference.md)를 참고하세요.
- API 클라이언트는 `/api/v1/environment-providers`에서 공급자를 관리하고 `GET /api/v1/provider-types/environment`에서 스키마를 확인합니다.
- 원격 Docker 엔진에 대한 접근은 배포의 [아웃바운드 정책](configuration.md#outbound-requests)에서 허용해야 합니다. 호스트 바인드 마운트는 `environments.docker_mount_roots`에 지정된 경로로 제한됩니다.

## 템플릿

템플릿을 만들어 에이전트에 연결합니다.

1. **Environments → Templates → Create template**을 열고 이름을 지정합니다(예: **Python sandbox**).
2. 공급자를 선택하고 CPU/메모리 한도와 유휴 정책을 설정한 뒤 저장합니다.
3. 에이전트를 열어 **Files**와 **Shell**을 활성화합니다. 만든 템플릿을 **Default environment template**으로 선택하고 저장합니다.
4. 대화를 시작해 에이전트에 `hello.txt`를 쓰도록 요청합니다. 다음 메시지에서 그 파일을 다시 읽도록 해 파일이 유지되는지 확인합니다.

스레드에 `workspace` 마운트가 없으면 Service는 에이전트의 `default_environment_template_id`로 인스턴스를 예약하거나 `default_environment_id`의 인스턴스를 재사용합니다. 인스턴스는 처음 사용할 때 준비합니다.

API로 템플릿을 만드는 방법은 다음과 같습니다.

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environment-templates" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"Python sandbox","provider_id":"eprov_...",
       "config":{"recipe":{"cpus":2,"memory_gb":4},
                 "stop_after_seconds":1800,"delete_after_seconds":604800}}'
```

이 설정은 인스턴스가 30분 동안 유휴 상태이면 중지하고, 7일이 지나면 삭제합니다. 각 값을 `null`로 설정하면 해당 동작을 끌 수 있습니다. 템플릿의 유휴 정책 변경 사항은 해당 정책을 상속하는 인스턴스에 적용됩니다. `idle_policy`를 명시적으로 재정의한 인스턴스는 자체 타이머를 유지합니다. 템플릿 레시피의 변경 사항은 새 인스턴스부터 적용됩니다.

### 기본 환경 변수

시크릿이 아닌 명령 실행 기본값은 템플릿의 **Environment variables**(`config.recipe.environment`)에 추가합니다.

```json
{"environment":{"APP_MODE":"agent","TOOL_ENDPOINT":"https://tools.example.com"}}
```

명령은 이 값을 상속하며, [실행 정책](execution-options.md#execution-policy)으로 실행마다 값을 재정의할 수 있습니다. 템플릿 변수에는 읽을 수 있는 실행 설정만 두고, 시크릿은 [이그레스 인증 정보](#https-credentials-in-commands)에 저장합니다.

### Docker 이미지 버전

`recipe.image`를 생략하면 Service가 검토한 `ghcr.io/converge-ai-labs/a13n-sandbox` 이미지를 사용합니다.

| Service 빌드                                 | 기본 태그 |
| -------------------------------------------- | --------- |
| 정식 또는 RC                                 | `1.1.0`   |
| 소스(`0.0.0`, 로컬 접미사 포함) 또는 `.devN` | `dev`     |

다른 이미지를 고정하려면 태그나 다이제스트를 명시합니다. `pull_policy`(`if_missing` 또는 `never`)로 이미지 가져오기 정책을 설정합니다. 기존 인스턴스는 다시 생성할 때까지 확정된 이미지를 유지합니다.

## 인스턴스

**Environments → Instances** 또는 `GET /api/v1/environments`에서 인스턴스를 확인합니다.

| 상태                   | 의미                                                                       |
| ---------------------- | -------------------------------------------------------------------------- |
| `reserved`             | 스레드에 할당됐으며, 처음 사용할 때 시작합니다.                            |
| `creating`, `starting` | 프로비저닝하거나 재개하는 중입니다.                                        |
| `ready`                | 실행에서 사용할 수 있습니다.                                               |
| `stopping`, `stopped`  | 파일을 유지한 채 중지된 상태입니다. 다음 실행이나 수동 시작 시 재개합니다. |
| `deleting`, `deleted`  | 더 이상 사용할 수 없으므로 다른 인스턴스를 선택합니다.                     |

공급자가 관리형 `workspace` 마운트에서 `environment_lost`를 보고하면 다음 실행에서 동일한 템플릿 또는 수락된 레시피로 새 인스턴스를 자동 생성해 대체합니다. 앱에 원래 디스크가 필요하다면 세션에 `"auto_recreate_lost_environment": false`를 설정합니다.

### 관리형 환경 예약하기

인스턴스를 미리 만들어 점검하거나 여러 스레드에서 공유할 수 있습니다. 기존 템플릿에서 할당하거나 공급자를 직접 설정합니다.

#### 템플릿 없이 직접 만들기

Console에서 **Environments → Instances → Create environment → Configure directly**를 엽니다. 런타임과 공급자 계정을 선택하고 리소스와 유휴 정책 필드를 설정한 다음 **Create environment**를 클릭합니다. 같은 설정을 재사용하려면 **Save as template**을 활성화합니다.

API를 사용하려면 공급자 `write` 권한이 필요합니다.

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"Shared workbench","provider_id":"eprov_...",
       "recipe":{"cpus":2,"memory_gb":4},
       "idle_policy":{"stop_after_seconds":1800,"delete_after_seconds":null}}'
```

직접 설정한 인스턴스는 자체 수명 주기 정책을 적용합니다. `idle_policy`와 `reclamation`을 모두 생략하면 Kubernetes 인스턴스는 기본 `reclamation` 설정을 사용하고, 다른 공급자는 `{"stop_after_seconds": 1800, "delete_after_seconds": null}`을 기본값으로 사용합니다.

#### 템플릿으로 만들기

저장된 템플릿으로 인스턴스를 만듭니다. 공급자 `run` 권한이 필요합니다. `idle_policy`를 생략하면 템플릿 타이머의 현재 값과 이후 변경 사항을 상속합니다. 이 인스턴스에만 별도 값을 적용하려면 `idle_policy`를 지정합니다.

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"template_id":"envtpl_...","name":"Shared data",
       "idle_policy":{"stop_after_seconds":3600,"delete_after_seconds":null}}'
```

E2B 템플릿을 사용한다면 **Create environment**에서 기존 볼륨을 선택하거나 요청에 `"recipe_overrides":{"volume_mounts":{"/data":"project-123"}}`를 넣습니다. 각 키는 샌드박스 내부의 절대 경로입니다. 재정의 항목을 생략하면 템플릿 마운트를 상속하며, 빈 맵을 전달하면 마운트를 해제합니다. 인스턴스가 자동으로 교체되어도 선택한 볼륨은 유지됩니다. 인스턴스를 삭제한 뒤에도 파일을 사용하려면 새 인스턴스에 같은 볼륨을 마운트합니다. E2B 계정에서 Volumes 기능이 활성화되어 있어야 합니다.

Daytona 템플릿을 사용한다면 **Create environment**에서 기존 볼륨을 선택하거나 생성 요청에 아래 설정을 추가합니다. 사용할 준비가 된 Daytona 볼륨의 ID와 샌드박스 내부의 절대 경로를 지정합니다. 선택 항목인 `subpath`를 사용하면 볼륨 내의 폴더 하나를 마운트할 수 있습니다. `volumes`를 생략하면 템플릿 마운트를 상속하며, `[]`를 전달하면 마운트를 해제합니다. 인스턴스가 교체되어도 해당 인스턴스에서 선택한 볼륨 설정은 유지됩니다. 샌드박스를 삭제한 뒤 파일을 다시 읽으려면 새 인스턴스에 같은 볼륨과 하위 경로를 마운트합니다.

```json
{
  "recipe_overrides": {
    "volumes": [
      {
        "volume_id": "<daytona-volume-id>",
        "mount_path": "/data",
        "subpath": "projects/a"
      }
    ]
  }
}
```

Modal 템플릿을 사용한다면 **Create environment**에서 기존 볼륨을 이름으로 선택하거나 아래 재정의 설정을 전달합니다. 공급자는 자신에게 설정된 Modal 환경에서 이름을 조회합니다. `mount_path`는 샌드박스 안의 디렉터리입니다. 볼륨 내부의 디렉터리를 마운트하려면 `sub_path`를, 읽기 전용으로 접근하려면 `read_only: true`를 사용합니다. `volumes`를 생략하면 템플릿 마운트를 상속하며, `[]`를 보내면 마운트를 해제합니다. 인스턴스를 재개하거나 자동으로 교체할 때도 해당 인스턴스에서 고른 볼륨 설정을 그대로 사용합니다. 인스턴스를 삭제한 뒤에도 저장된 파일을 읽으려면 새 인스턴스에 같은 볼륨과 하위 디렉터리를 마운트합니다.

```json
{
  "recipe_overrides": {
    "volumes": [
      { "volume_name": "project-files", "mount_path": "/data", "sub_path": "/projects/a" }
    ]
  }
}
```

boxd 템플릿을 사용한다면 **Create environment**에서 기존 디스크를 ID로 선택하거나 아래 재정의 설정을 전달합니다. 공급자 리전에서 연결할 수 있는 미사용 디스크를 지정합니다. 디스크 하나는 한 번에 장비 한 대에만 연결할 수 있습니다. 장비를 중지해도 디스크는 연결된 상태로 유지됩니다. 장비를 삭제한 뒤 파일을 읽으려면 같은 디스크를 새 인스턴스에 마운트합니다. `volumes`를 생략하면 템플릿 마운트를 상속하며, `[]`를 전달하면 마운트를 해제합니다. `from_snapshot`이 설정된 템플릿은 생성 시 디스크를 연결할 수 없습니다.

```json
{
  "recipe_overrides": {
    "volumes": [
      {
        "disk_id": "<boxd-disk-id>",
        "mount_path": "/home/boxd/data",
        "read_only": false
      }
    ]
  }
}
```

### 시작, 중지, 업데이트 및 삭제하기

<span id="stop-rename-and-delete"></span>

환경의 현재 ETag를 `If-Match`로 전달합니다. `write` 권한이 필요합니다.

| 작업                                                                                                               | 효과                                                                            |
| ------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------- |
| `PATCH /api/v1/environments/{id}`에 `{"name":"New name"}` 전달                                                     | 인스턴스 이름 변경                                                              |
| `PATCH /api/v1/environments/{id}`에 `{"idle_policy":{"stop_after_seconds":3600,"delete_after_seconds":null}}` 전달 | 인스턴스별 유휴 타이머 설정(`null`인 필드의 타이머는 비활성화)                  |
| `PATCH /api/v1/environments/{id}`에 `{"idle_policy":null}` 전달                                                    | 템플릿 기반 인스턴스가 템플릿의 현재 값과 이후 변경 사항을 다시 상속하도록 설정 |
| `PATCH /api/v1/environments/{id}`에 `{"reclamation":{...}}` 전달                                                   | 준비 또는 중지 상태인 회수 정책 기반 인스턴스의 회수 타이머 업데이트            |
| `POST /api/v1/environments/{id}/start`                                                                             | 에이전트 실행을 시작하지 않고 중지된 관리형 인스턴스 재개                       |
| `POST /api/v1/environments/{id}/stop`                                                                              | 중지를 지원하는 관리형 인스턴스를 파일은 유지한 채 중지                         |
| `DELETE /api/v1/environments/{id}`                                                                                 | 관리형 인스턴스 삭제 또는 외부 등록 해제                                        |

인스턴스를 삭제하기 전에 진행 중인 실행을 마치고 스레드 마운트를 제거합니다. Console에서는 **Environments → Instances → Details → Effective retention policy**에서 유휴 정책을 관리합니다. 행 또는 패널 메뉴에서 **Start**, **Stop**, **Delete**를 선택할 수 있습니다.

## 스레드에 실행 환경 마운트하기

기존 인스턴스를 스레드에 연결할 때는 **스레드의** ETag를 사용합니다.

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "If-Match: $THREAD_ETAG" \
  -d "{\"name\":\"data\",\"environment_id\":\"$ENVIRONMENT\"}"
```

- `workspace`는 `/workspace`에 마운트됩니다. 이름을 지정한 마운트(예: `data`)는 `/mnt/data`와 같은 경로에 마운트됩니다.
- 마운트를 제거하려면 `DELETE /api/v1/threads/{thread_id}/environments/{name}`을 호출합니다.
- 기본값(`lazy_environment: true`)에서는 예약 또는 중지된 마운트를 처음 사용할 때 준비합니다. 실행 전에 모든 마운트를 준비하려면 `{"options":{"overrides":{"lazy_environment":false}}}`를 전달합니다.
- `fresh_environments`를 설정하지 않으면 포크가 마운트를 공유합니다. 비동기 [서브에이전트](agent-configuration.md#subagents)는 해당 연결의 환경 정책을 따릅니다.

### 프로젝트 디렉터리를 지정해 인스턴스 재사용하기

Console에서 새 대화라면 **Reuse existing**, 기존 대화라면 **Environments and memory → Add environment**를 선택합니다. 필요하면 **Working directory**(API의 `working_directory`)를 설정합니다. 상대 경로는 그 디렉터리를 기준으로 해석하며, 셸 명령도 거기서 실행합니다. 여러 스레드에서 서로 다른 디렉터리를 사용해 인스턴스 하나를 공유할 수 있습니다. 이 경우 OS 프로세스 공간과 파일 시스템 공간은 공유합니다.

## 단일 실행에만 적용할 환경 선택하기

스레드에 저장된 마운트를 변경하지 않고 한 번의 실행에 한해 기본 `workspace` 마운트를 재정의하려면 `options.environment`를 전달합니다.

```json
{"mode":"fresh","template_id":"envtpl_..."}
```

```json
{"mode":"existing","environment_id":"env_..."}
```

이름을 지정한 마운트는 유지하면서 해당 실행의 `workspace`만 건너뛰려면 `{"mode":"none"}`을 전달하거나 **No primary environment**를 선택합니다.

## 자체 장비 연결하기

### 클라이언트 컴퓨터 연결하기

컴퓨터에서 HTTPS/WSS를 통해 Control에 연결할 수 있지만 Service 워커가 해당 컴퓨터에 직접 연결할 수 없다면 아웃바운드 Envd를 사용합니다.

**Console에서 연결(권장):** **Environments → Instances → Connect my computer**를 열고 [macOS 런처](../a13n-envd/installation.md#connect-this-computer-from-console)를 설치하거나 화면에 표시된 터미널 명령을 실행합니다. 인증 코드를 입력하고 연결을 승인합니다.

**CLI / API에서 연결:** `a13n-envd connect-service`를 실행하거나([Service에 연결하기](../a13n-envd/configuration.md#connect-to-service) 참고) `POST /api/v1/client-environments?workspace_id=…`로 미리 등록합니다.

```json
{
  "device_id": "dev-example",
  "name": "Laptop",
  "default_working_directory": "/Users/example/project",
  "permission_ceiling": {"operations": ["environment.file.list", "environment.file.read_text"]}
}
```

응답의 `token`을 접근 권한이 `0600`인 비공개 파일에 저장하고, `A13N_ENVD_TRANSPORT=reverse_websocket`, `A13N_ENVD_REVERSE_WS_URL`, `A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE`을 설정해 Envd를 실행합니다. 워크스페이스 `run` 권한이 있는 사용자는 연결된 컴퓨터를 선택할 수 있습니다. 연결을 끊으려면 Envd에서 `Ctrl+C`를 누릅니다.

### 외부 대상 등록하기

Service 워커가 HTTPS(또는 루프백 HTTP)로 컴퓨터에 직접 연결할 수 있다면 다음 단계를 따릅니다.

1. 고정된 장치 ID와 토큰으로 [HTTP Envd 데몬](../environments/remote-envd.md#connect-to-an-existing-http-daemon)을 실행합니다.
2. [아웃바운드 정책](configuration.md#outbound-requests)에서 해당 엔드포인트를 허용합니다.
3. 워크스페이스 `write` 권한으로 등록합니다.

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"endpoint":"https://build-box.example.com:8443","token":"YOUR_ENVD_TOKEN","name":"Build box"}'
```

외부 HTTP 대상은 등록한 보안 주체만 사용할 수 있습니다. 토큰이나 엔드포인트를 바꾸려면 `If-Match`와 함께 `PATCH /api/v1/environments/{id}`를 호출합니다.

## 고급 옵션

### Kubernetes 샌드박스

Kubernetes는 각 인스턴스를 Pod로 실행하고, 지정된 컨테이너에서 Envd를 실행합니다.

1. 운영자에게 `environments.kubernetes_clusters` 설정을 요청합니다. 또는 [Kubernetes 운영자 설정](configuration.md#kubernetes-environments)의 Helm 옵션을 활성화합니다.
2. **Workspace settings → Providers → Environment**에서 Kubernetes 공급자를 만듭니다. 클러스터 프로필과 네임스페이스를 선택하고 **Check connection**을 클릭합니다.
3. 환경에 맞는 `a13n-sandbox` 이미지를 빌드하고 푸시하거나 `kind load`로 불러옵니다.

```sh
make image-sandbox SANDBOX_IMAGE=a13n-sandbox:local
kind load docker-image a13n-sandbox:local --name my-cluster
```

4. Console에서 템플릿을 만듭니다. API에서는 `config`로 지정합니다.

```json
{
  "recipe": {
    "execution_container": "envd",
    "envd_launcher": "non_root",
    "connection": "direct",
    "pod_template": {
      "spec": {
        "restartPolicy": "Never",
        "containers": [{"name": "envd", "image": "a13n-sandbox:local"}]
      }
    }
  },
  "reclamation": {
    "idle_delete_seconds": 1800,
    "preparation_seconds": 600,
    "failed_retention_seconds": 3600
  }
}
```

- **시작 모드(`envd_launcher`):** 기본값 `non_root`는 Restricted Pod Security를 준수합니다(UID/GID 1000, `inherit` 이그레스, 데스크톱과 sudo 사용 불가). `root`에는 루트 컨테이너를 허용하는 네임스페이스가 필요합니다.
- **연결:** `direct`는 Pod IP로 연결합니다. `port_forward`는 로컬 디버깅에 `kubectl`을 사용합니다.
- **스토리지 및 진단:** `recipe.storage`로 영구 볼륨을 추가합니다. `GET /api/v1/environments/{id}/kubernetes/diagnostics`와 `/kubernetes/logs`로 Pod의 이벤트와 로그를 확인하거나, `PUT /api/v1/environments/{id}/debug-hold`로 유휴 상태에서의 삭제를 늦출 수 있습니다.

### 관리형 샌드박스용 아웃바운드 WebSocket

Docker, E2B, Daytona, Modal, Sprites 또는 Vercel 템플릿에 `execution: "envd_ws"`를 설정하면 샌드박스의 Envd가 인바운드 HTTP 포트를 노출하지 않고 Control에 아웃바운드로 연결합니다. `server.public_url`에는 샌드박스에서 접근할 수 있고 WebSocket 포워딩이 활성화된 HTTPS 오리진을 설정합니다. Console의 독립형 데스크톱 미리 보기에는 `envd_http`가 필요합니다.

### Envd 설치 및 업그레이드

관리형 레시피에서는 `envd_management`를 설정할 수 있습니다.

| 값             | 관리 주체                                                                                         |
| -------------- | ------------------------------------------------------------------------------------------------- |
| `managed`      | Service가 버전을 고정한 Envd 릴리스를 설치하고, 생성·재개·업그레이드할 때 Envd를 다시 시작합니다. |
| `preinstalled` | 사용자가 Envd와 시작 명령을 제공하고, Service는 준비 상태만 확인합니다.                           |

자동 준비와 공식 Docker 이미지는 기본적으로 `managed`를 사용합니다. 사용자 지정 이미지, 템플릿, 스냅샷은 기본적으로 `preinstalled`를 사용합니다. 관리형 인스턴스를 업그레이드하면 활성 Envd 세션과 프로세스가 종료됩니다. 업그레이드에 실패하면 **Retry preparation**(`POST /api/v1/environments/{id}/retry-creation`)을 사용합니다.

### 명령에서 HTTPS 인증 정보 사용하기

실제 토큰을 환경 변수에 노출하지 않으면서 HTTPS 요청에 시크릿을 주입하려면 워크스페이스에 [이그레스 인증 정보](resources.md#egress-credentials)를 만들고 세션 설정에서 참조합니다.

```json
{
  "egress_mode": "controlled",
  "egress": {
    "destinations": { "mode": "allowlist", "hosts": ["api.github.com"] },
    "secrets": [
      {
        "env": "GH_TOKEN",
        "credential_id": "ecred_your_credential_id",
        "inject_hosts": ["api.github.com"]
      }
    ]
  }
}
```

에이전트의 `default_session_configuration`, 스레드 바인딩(`PUT /api/v1/threads/{thread_id}/session-bindings/{environment_id}/{name}`), `options.environment.session_configuration` 중 하나를 통해 이 정책을 연결합니다. Envd는 `$GH_TOKEN`에 자리표시자를 노출하고, `inject_hosts`에 지정된 호스트로 보내는 HTTPS 헤더에서만 실제 시크릿으로 바꿉니다.

### Envd 설정

모든 템플릿의 **Envd settings** 패널(API의 `recipe.envd`)에서 장치와 세션의 동시 처리 한도, 파일과 출력의 크기, 세션 타임아웃을 조정할 수 있습니다.

```json
{
  "envd": {
    "limits": {
      "max_concurrent_file_transfers": 32
    },
    "idle_timeout_ms": 3600000
  }
}
```

설정은 인스턴스를 생성할 때 고정됩니다. 바뀐 템플릿 설정을 적용하려면 새 인스턴스를 만듭니다.

## Computer Use(데스크톱 제어)

<span id="create-a-docker-desktop"></span> <span id="automatic-vercel-desktops"></span> <span id="enable-observation-and-interaction"></span> <span id="computer-coordinate-mode"></span> <span id="desktop-access-prerequisites"></span> <span id="get-and-return-desktop-control"></span> <span id="upgrade-desktop-control"></span> <span id="automatic-sprites-desktops"></span>

- [데스크톱 사용하기](computer-use.md)

### 스레드 마운트의 파일 읽기 및 편집하기

클라이언트는 워크스페이스 실행 권한으로 `POST /api/v1/threads/{thread_id}/environments/{mount_name}/files`를 호출할 수 있습니다. 모든 요청에 대상 마운트의 예상 `environment_id`를 지정합니다. 경로는 마운트된 작업 디렉터리 기준 상대 경로입니다. 예를 들어 루트를 탐색하려면 `{"action":"list","environment_id":"env_example","path":""}`를 보냅니다. 디렉터리의 페이지별 응답에는 일반 파일과 디렉터리 및 다음 페이지를 읽을 오프셋이 포함됩니다.

응답의 `binding`은 프로젝트와 함께 보관하고 이후 호출에 전달합니다. `read`로 파일 내용, 장치 내 절대 경로, SHA-256 리비전을 가져옵니다. 경로만 필요하면 `locate`를 사용합니다. 읽기 작업의 인코딩에는 UTF-8을, 바이너리 리소스에는 base64를 사용할 수 있습니다. UTF-8 파일의 내용을 바꾸려면 바인딩, 리비전, 새 내용을 `write`로 보냅니다. 파일 크기 제한은 16 MiB입니다.

- **HTTP 409**(`conflict`, `error.details.reason`은 `save_in_progress`)는 같은 환경의 동일한 절대 경로에서 다른 저장 작업이 진행 중이라는 뜻입니다. Service는 요청을 대기열에 넣지 않고 즉시 거부합니다. 다른 저장 작업이 끝나면 재시도합니다.
- **HTTP 412**(`precondition_failed`)는 파일을 읽은 뒤 변경 사항이 생겼다는 뜻입니다. 최신 파일을 읽고 편집 내용을 조정한 뒤 갱신된 내용과 함께 새 리비전을 제출합니다.

리비전 검사와 Envd의 원자적 파일 교체 사이에도 외부 도구는 독립적으로 파일을 쓸 수 있습니다.

이 엔드포인트는 마운트 디렉터리에 범위가 제한되고 명령을 실행할 수 없는 단기 Envd 세션을 엽니다. HTTP 또는 역방향 WebSocket으로 연결된 준비 상태의 Envd 대상과 마운트에 대한 파일 권한이 필요합니다. 네이티브 전용 공급자나 VM 격리 같은 사용자 지정 세션 정책을 적용한 마운트는 사용할 수 없습니다. 이 엔드포인트는 인스턴스나 모델 실행을 시작하지 않습니다.

### 스레드 없이 페어링된 장치에 접근하기

장치 등록 소유자는 등록된 워크스페이스에서 `run` 권한으로 `POST /api/v1/environments/{environment_id}/files`를 호출할 수 있습니다. 스레드 파일 작업과 같은 `list`, `locate`, `read`, `write` 요청 본문 및 응답을 사용합니다. 본문의 `environment_id`는 URL의 값과 일치해야 합니다. 경로는 등록된 기본 작업 디렉터리를 기준으로 해석합니다. 쓰기에는 이 엔드포인트가 반환한 바인딩과 리비전을 사용합니다. 스레드 마운트에서 반환한 값은 사용할 수 없습니다. 인증 정보를 교체하면 바인딩이 무효화되므로 다시 탐색하거나 파일을 읽어 새 바인딩을 받습니다.

장치는 준비 상태여야 하며 전용 인증 정보로 연결되어 있어야 합니다. Service는 등록된 권한 상한과 선언된 기능을 기준으로 각 작업을 검사합니다. 요청마다 해당 디렉터리에 범위가 제한되고 명령을 실행할 수 없는 Envd 세션을 엽니다. 작업이 `write`가 아니면 읽기 전용 권한을 부여합니다. 스레드, 마운트, 실행은 생성하지 않습니다.
