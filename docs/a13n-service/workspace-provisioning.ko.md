---
title: 워크스페이스 프로비저닝 설정
description: Service에서 새 워크스페이스를 만들 때마다 기본 Docker 또는 Kubernetes 샌드박스 템플릿과 사전 구성된 리소스를 자동으로 프로비저닝합니다.
---

다음 배포 설정으로 워크스페이스에 기본 Local 또는 Docker 실행 리소스를 만들 수 있습니다. 자동 프로비저닝은 `all` 역할에서만 동작합니다. 제어 프로세스와 워커를 분리한 배포에서는 리소스를 직접 설정합니다. Docker 프로비저닝을 활성화하기 전에 Docker 엔진 접근을 설정하고, 리소스가 만들어지면 실제 환경을 띄워 확인합니다.

## 워크스페이스 프로비저닝

Local과 Docker의 공급자 및 템플릿 자동 생성은 `all` 역할에서만 동작합니다. 일반 설정에서는 둘 다 비활성화되어 있습니다. Docker 소켓을 사용하는 기본 Compose 스택은 Docker만 활성화합니다. 제어 프로세스와 워커를 분리한 배포에서는 실행 리소스를 직접 설정합니다.

Docker를 초기화하려면 `environments.docker_host` 또는 Service 프로세스의 Docker 환경 변수를 통해 사용할 엔진에 접근할 수 있도록 설정합니다. CLI 설치만으로는 엔진에 접근할 수 없습니다. 그런 다음 다음 설정을 적용합니다.

```toml
[provisioning.docker]
enabled = true
```

기본 템플릿은 Service가 검토한 샌드박스 이미지와 `pull_policy = "if_missing"`을 사용합니다. 워크스페이스를 만들 때는 기본 공급자와 템플릿의 메타데이터를 등록합니다. 환경 인스턴스를 시작할 때 컨테이너가 실행되며, 이미지도 필요한 시점에 가져옵니다. 나중에 설정을 변경해도 기존 템플릿은 덮어쓰지 않습니다. 기존 템플릿을 바꾸려면 Console이나 API에서 편집합니다. 기존 인스턴스는 사용하던 이미지를 유지합니다.

저장소를 체크아웃한 곳에서 직접 빌드한 이미지를 사용하려면 다음과 같이 합니다.

1. 저장소 루트에서 `make image-sandbox`를 실행합니다.
2. 같은 디렉터리에 아래 재정의 설정을 `compose.local.yaml`로 저장합니다.

```yaml
services:
  service:
    environment:
      A13N_PROVISIONING__DOCKER: '{"enabled":true,"image":"a13n-sandbox:local","pull_policy":"never"}'
```

3. 두 파일을 모두 지정해 스택을 시작합니다.

```sh
docker compose -f deploy/docker/compose/a13n-service.yaml -f compose.local.yaml up -d --wait
```

TOML로 직접 배포한다면 `[provisioning.docker]`에 같은 `image`와 `pull_policy` 필드를 지정합니다. 레지스트리에서 가져오는 이미지에는 `if_missing`을 사용합니다. 환경 변수로 재정의하면 JSON 객체 전체가 교체됩니다. 이전에 쓰던 `A13N_DOCKER_ENVIRONMENT_IMAGE` 환경 변수는 더 이상 읽지 않습니다.

Local 실행은 개발 배포에서만 활성화하고, 루트 디렉터리를 절대 경로로 명시합니다.

```toml
[provisioning.local]
enabled = true
root = "/srv/a13n/environments"
```

Local은 격리 없이 워커 호스트에서 직접 실행합니다. Local을 비활성화해도 디렉터리와 리소스는 유지되지만 이후 실행에 Local을 사용할 수 없습니다. Docker 프로비저닝을 비활성화해도 수동으로 구성한 Docker 공급자는 계속 사용할 수 있습니다. 재시도와 소유권 처리 방식은 [워크스페이스 프로비저닝](environments.md#workspace-provisioning)을 참고하세요.
