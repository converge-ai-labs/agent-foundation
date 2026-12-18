---
title: Docker Compose로 Service 셀프 호스팅하기
sidebarTitle: 빠른 시작
description: Docker Compose로 로컬에 a13n Service를 배포하고 관리자 계정을 초기화한 다음, LLM 공급자를 연결하고 Console에서 첫 에이전트를 실행합니다.
---

이 가이드에서는 빈 디렉터리에서 시작해 Console에서 에이전트와 대화하기까지의 과정을 안내합니다. Docker Compose가 포함된 Docker와 `curl`, 모델 공급자의 API 키를 준비합니다. 배포된 이미지로 스택을 실행하므로 Python이나 Node.js를 설치하거나 소스를 빌드할 필요가 없습니다. 모델 호출에는 공급자 계정을 사용하며 요금이 발생할 수 있습니다.

이미 Service에 접속할 수 있다면 [Console 사용하기](use-platform.md) 또는 [애플리케이션 연결하기](connect-application.md)부터 시작합니다.

## Docker Compose로 시작하기

터미널에서 다음 명령을 실행합니다. 디렉터리를 만들고 Compose 파일을 다운로드한 뒤 스택이 정상 상태가 될 때까지 기다립니다.

```sh
mkdir a13n-service
cd a13n-service
curl -fL https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/deploy/docker/compose/a13n-service.yaml -o a13n-service.yaml
docker compose -f a13n-service.yaml up -d --wait --pull always
curl -fsS http://127.0.0.1:8080/readyz
```

준비 상태 응답에 `"status":"ready"`가 포함되어 있는지 확인합니다. <http://127.0.0.1:8080>을 열면 Console을 사용할 수 있습니다. 시작에 실패하면 [문제 해결](#troubleshooting)을 참조해 문제를 해결한 뒤 계속합니다.

이 스택은 Service, Console, PostgreSQL, Redis를 실행합니다. 포트는 위의 루프백 주소에만 공개합니다. 호스트의 Docker 소켓을 마운트하므로 Service에 호스트의 Docker를 제어할 권한이 부여됩니다. Docker Engine에 연결할 수 있으면 Service가 각 워크스페이스에 Docker 공급자와 `Linux Sandbox` 환경 템플릿을 준비합니다. 모델만 사용하는 첫 대화에는 샌드박스가 필요하지 않습니다.

[저장소의 Compose 파일](https://github.com/converge-ai-labs/agent-foundation/blob/main/deploy/docker/compose/a13n-service.yaml)은 배포된 `latest` 이미지를 사용합니다. 릴리스에 첨부된 파일은 이미지 버전이 해당 릴리스로 고정되어 있습니다. 저장소를 체크아웃한 디렉터리에서 `make compose-up`을 실행하면 같은 스택이 시작되고 Console URL이 출력됩니다.

## 관리자 계정 등록하기

1. Console을 열고 이메일 주소와 **8자 이상**의 비밀번호로 가입합니다. 미리 생성된 관리자 계정은 없습니다.
2. 자동으로 로그인되면 새로 생성된 조직과 워크스페이스에서 계속 진행합니다.
3. 다음에 로그인할 때 사용할 수 있도록 계정 정보를 보관합니다. 스택을 다시 시작해도 계정과 데이터는 유지됩니다. 다른 사용자는 [초대](identity.md#invitations)를 통해 참여합니다.

가장 먼저 가입한 사용자가 관리자가 됩니다. 설정하는 동안에는 로컬 스택을 루프백 주소에서만 사용할 수 있도록 유지합니다. 관리자가 Console을 열기 전에 다른 사용자가 접속할 수 있는 환경이라면 외부에 공개하기 전에 [운영자 명령으로 초기화](#initialize-a-shared-deployment)합니다.

## 모델 추가하기

1. **Models → Add model**을 엽니다. 연결된 공급자가 없으면 연결 양식이 바로 열립니다. 이미 연결된 공급자가 있으면 **Connect a new provider**를 선택합니다.
2. OpenAI나 Anthropic 등 공급자 유형을 선택하고 해당 공급자의 API 키를 입력한 뒤 **Connect provider**를 선택합니다.
3. 카탈로그에서 모델을 선택하거나 **Custom model**을 선택한 뒤 업스트림 모델 ID를 입력합니다.
4. 모델 이름을 지정하고 업스트림 ID와 API를 확인한 다음 **Add model**을 선택합니다. OpenAI 호환 서버를 사용하는 경우 **OpenAI Chat Completions** 등 해당 서버가 지원하는 API를 선택합니다.

공급자 계정으로 사용할 수 있는 모델을 선택합니다. 아웃바운드 요청에는 기본적으로 HTTPS가 필요합니다. 암호화되지 않은 HTTP 서버를 사용하려면 먼저 [아웃바운드 요청 설정](configuration.md#outbound-requests)에서 해당 서버의 정확한 출처(origin)를 허용합니다. 사용 가능한 공급자 유형은 [모델](models.md)에서 확인합니다.

## 에이전트 만들고 테스트하기

1. **Agents → Create manually**를 엽니다.
2. 이름을 `Project notes`로 지정하고 모델을 선택한 뒤 다음 지침을 입력합니다. `Turn project notes into two concrete next steps. Keep the answer brief.`
3. **Create agent**를 선택합니다. Console은 **Versions**에 초기 설정을 변경할 수 없는 리비전으로 저장합니다.
4. **Try agent**를 선택하고 다음 메시지를 보냅니다. `Draft ready; review pending; release planned for Friday. What should I do next?`
5. 응답이 오면 이어서 다음과 같이 요청합니다. `Make the first step more specific.`

이제 에이전트가 저장되고 대화 내역이 스레드에 남습니다. 응답 문구는 모델에 따라 달라집니다. 첫 응답이 프로젝트 메모를 반영하는지, 후속 응답에서 앞선 대화의 맥락을 활용하는지 확인합니다. 여기까지는 모델과 지침만 있으면 됩니다. 작업에 따라 도구, 환경, 메모리를 추가합니다.

스레드로 돌아가거나 대화를 분기하고 질문이나 승인 요청을 처리하는 방법은 [Console 사용하기](use-platform.md)에서 이어서 살펴봅니다.

## API 사용하기

에이전트 메뉴에서 **Connect to app**을 선택합니다. Service URL과 에이전트 ID를 복사합니다. [애플리케이션 연결하기](connect-application.md)에 따라 워크스페이스 API 키를 만들고 SDK나 HTTP로 메시지를 보낸 뒤 Console에서 해당 실행을 확인합니다.

## 스택 중지, 재시작 또는 초기화하기

`a13n-service.yaml`이 있는 디렉터리에서 다음 명령을 실행합니다.

```sh
# Stop containers and keep the data volumes.
docker compose -f a13n-service.yaml down

# Start again with the same accounts, conversations, credentials, and files.
docker compose -f a13n-service.yaml up -d --wait
```

기존 Compose 프로젝트와 볼륨을 그대로 사용합니다. 업그레이드하려면 대상 릴리스를 선택하고 [Compose 백업 및 업그레이드 절차](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#backups-and-upgrades)를 따릅니다.

스택을 초기화하려면 먼저 Service에서 [매니지드 환경을 삭제](environments.md#stop-rename-and-delete)합니다. 이 환경의 컨테이너는 Compose 스택 외부에서 실행되므로 Service가 컨테이너를 정리하려면 기존 환경 기록이 필요합니다. 그런 다음 `docker compose -f a13n-service.yaml down --volumes`를 실행하면 **스택의 모든 데이터가 영구 삭제됩니다**. 다음에 시작할 때는 관리자 계정을 새로 등록해야 합니다.

## 문제 해결

| 증상                                                  | 해결 방법                                                                                                                                                                                       |
| ----------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 8080 포트를 이미 사용 중입니다.                       | `A13N_PORT=8081 docker compose -f a13n-service.yaml up -d --wait`로 시작한 뒤 <http://127.0.0.1:8081>을 엽니다. 이후에도 같은 포트 설정으로 시작합니다.                                         |
| 시작 절차가 완료되지 않습니다.                        | `docker compose -f a13n-service.yaml ps -a`와 `docker compose -f a13n-service.yaml logs service`의 출력을 확인합니다. Service가 마이그레이션을 마치고 준비 상태가 되어야 합니다.                |
| 준비 상태 응답에 `"degraded":["redis"]`가 포함됩니다. | Redis 컨테이너와 연결을 확인합니다. Service는 준비 상태를 유지하지만 Redis 기반 가속 기능의 성능이 저하됩니다.                                                                                  |
| Console에서 로그인을 요청합니다.                      | 이미 초기화된 인스턴스입니다. 등록한 계정으로 로그인합니다. 다시 시작해도 계정은 초기화되지 않습니다.                                                                                           |
| 모델이 응답하지 않습니다.                             | 공급자 키, 업스트림 모델 ID, 선택한 API, 계정의 접근 권한을 확인합니다. 암호화되지 않은 HTTP 엔드포인트라면 해당 [출처를 명시적으로 허용](configuration.md#outbound-requests)했는지 확인합니다. |

## Service 배포하기

여러 사용자가 함께 사용할 인스턴스는 Service를 외부에 공개하기 전에 공개 URL과 접근 권한을 설정합니다. [필수 인프라](configuration.md#required-infrastructure)에 따라 PostgreSQL, Redis, 공유 객체 스토리지, 암호화 키를 준비합니다.

배포 방식에 맞는 가이드를 선택합니다.

- [단일 호스트에서 Docker Compose 사용하기](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#single-host-deployment-with-native-docker): 한 대의 머신에서 스택을 실행하고 해당 머신의 Docker Engine으로 환경을 운영합니다.
- [Helm으로 Kubernetes에 배포하기](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes): 제어 노드와 워커를 각각 별도의 Deployment로 실행하고 마이그레이션에는 Job을 사용합니다. 가이드에는 로컬 kind 클러스터용 설정값도 포함되어 있습니다.

Service는 `a13n-service` Python 패키지, `linux/amd64` 및 `linux/arm64`용 `ghcr.io/converge-ai-labs/a13n-service` 이미지, `oci://ghcr.io/converge-ai-labs/charts/a13n-service` Helm 차트로 배포됩니다. 선택한 가이드에 따라 `/readyz`가 준비 상태를 반환할 때까지 진행합니다.

## 공유 인스턴스 초기화하기

아직 초기화하지 않은 인스턴스에 다른 사용자가 접속할 수 있도록 설정하기 전에 `bootstrap`으로 관리자 계정을 생성합니다. 위의 Compose 스택을 사용한다면 Service가 시작된 후 YAML 파일이 있는 디렉터리에서 다음 명령을 실행합니다.

```sh
docker compose -f a13n-service.yaml exec service \
  a13n-service --config /app/service.toml bootstrap --email admin@example.com
docker compose -f a13n-service.yaml restart service
```

`admin@example.com`을 본인의 이메일 주소로 바꿉니다. 명령을 실행하면 비밀번호 입력을 요청하고 조직, 워크스페이스, 사용자 ID를 JSON으로 출력합니다. Service를 다시 시작하면 CLI의 `bootstrap`으로 만든 워크스페이스에 기본 설정이 준비됩니다. 다른 방식으로 배포했다면 설정을 마친 Service 컨테이너 안에서 같은 `a13n-service` 명령을 실행하고 해당 배포 도구로 Service를 다시 시작합니다.

설정한 공개 URL에서 로그인하고 [모델을 추가](#add-a-model)합니다. 브라우저 인증 요청은 Service의 공개 출처를 사용합니다. 공개 URL이 루프백 주소라면 `localhost`와 `127.0.0.1` 중 어느 쪽을 사용해도 됩니다.
