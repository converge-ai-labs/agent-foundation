---
title: 세션 이그레스
description: Envd에서 세션별 아웃바운드 도메인 허용 목록을 적용하고, 교체된 HTTPS 자격 증명을 비밀 값 노출 없이 로컬 이그레스 프록시를 통해 주입합니다.
---

이그레스 제어를 사용하면 Linux 세션에서 승인된 업스트림 호스트를 호출할 수 있습니다. 명령 실행 환경에는 실제 비밀 값 대신 의미를 알 수 없는 대체 문자열(센티널)만 전달합니다. Envd는 워커 외부의 브로커에서 목적지를 검사하고, 허용된 `443` 포트의 HTTPS 요청 헤더에 실제 비밀 값을 삽입하며, 응답에서 비밀 값과 정확히 일치하는 내용을 가립니다.

Linux 6.1.2 이상 환경에서 `A13N_ENVD_EGRESS_MODE=controlled`, `--egress-mode controlled` 또는 JSON 구성으로 데몬의 이그레스 제어를 활성화합니다. root 네임스페이스 권한과 `seccomp`, `pidfds`, `/usr/bin/unshare`, `/usr/sbin/ip`, `/usr/sbin/nft`, `/usr/bin/ldd`가 필요합니다. [샌드박스 이미지](sandbox.md)에는 필요한 도구가 미리 설치되어 있습니다.

```json
{
  "full_control": true,
  "default_working_directory": "/workspace",
  "egress": {"mode": "controlled"}
}
```

## 이그레스 제어 세션을 열고 자격 증명 삽입하기

`session.open`에 `egress_mode: "controlled"`와 명시적인 `egress` 정책을 전달합니다.

```json
{
  "expected_device_id": "device-example",
  "expected_generation": 123,
  "required_methods": [],
  "configuration": {
    "working_directory": "/workspace",
    "egress_mode": "controlled",
    "egress": {
      "destinations": {"mode": "allowlist", "hosts": ["api.github.com"]},
      "secrets": [
        {
          "env": "GH_TOKEN",
          "value": "<real token supplied by the trusted caller>",
          "inject_hosts": ["api.github.com"]
        }
      ]
    }
  }
}
```

명령은 `$GH_TOKEN`으로 센티널 값을 전달받습니다 (`{"env": "GH_TOKEN", "sentinel": "a13n_...", "inject_hosts": ["api.github.com"]}`). 커널 라우팅이 모든 트래픽을 브로커로 보내므로 `HTTP_PROXY` 환경 변수를 설정할 필요가 없습니다.

```bash
curl https://api.github.com/user -H "Authorization: Bearer $GH_TOKEN"
# Under sudo, preserve Session CA bundle variables if needed:
sudo --preserve-env=SSL_CERT_FILE,CURL_CA_BUNDLE curl https://api.github.com/
```

```mermaid
flowchart TB
    Caller["신뢰할 수 있는 호출자"] -->|"session.open에 비밀 값 전달"| Envd["Envd"]
    subgraph Session["이그레스 제어 세션"]
        Command["명령: GH_TOKEN에는 센티널 값만 제공"]
    end
    Envd --> Command
    Command -->|"커널이 모든 트래픽을 라우팅"| Broker["Envd 브로커"]
    Broker -->|"허용된 호스트: HTTPS 헤더에 실제 비밀 값 삽입"| Upstream["api.github.com"]
    Broker -->|"허용 목록에 없거나 공인 주소가 아님"| Refused["거부"]
```

Envd는 시스템 CA와 세션 CA를 합친 번들을 `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE`, `NODE_EXTRA_CA_CERTS`에 설정합니다. 브로커가 가로채는 HTTPS(`443`)에서는 HTTP/1.1을 지원합니다. `80` 포트에서는 비밀 값을 삽입하지 않으며 센티널이 포함된 헤더를 거부합니다.

## 목적지 정책과 무중단 교체

| `destinations` 정책                                  | 아웃바운드 동작                                                                                                                               |
| ---------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `{"mode": "public"}`                                 | 공개 DNS 호스트 이름을 허용합니다. 비밀 값을 삽입할 호스트는 여전히 `inject_hosts`로 제한합니다.                                              |
| `{"mode": "allowlist", "hosts": []}`                 | 외부 네트워크 접근을 모두 차단합니다.                                                                                                         |
| `{"mode": "allowlist", "hosts": ["api.github.com"]}` | 목록과 정확히 일치하는 DNS 호스트 이름 또는 공인 IP만 허용합니다. 와일드카드는 지원하지 않으며 사설, 루프백, 메타데이터 IP는 항상 차단합니다. |

`egress.update`로 세션을 다시 시작하지 않고 비밀 값이나 허용 호스트를 원자적으로 갱신합니다. 비밀 값을 교체해도 기존 센티널은 유지되므로 실행 중인 프로세스는 다음 HTTPS 요청부터 새 자격 증명을 사용합니다.

```json
{
  "jsonrpc": "2.0",
  "id": 7,
  "eip_session": "session-example",
  "method": "egress.update",
  "params": {
    "expected_revision": 1,
    "destinations": {"mode": "allowlist", "hosts": ["api.github.com", "example.com"]},
    "set_secrets": [
      {"env": "GH_TOKEN", "value": "<replacement token>", "inject_hosts": ["api.github.com"]}
    ],
    "remove_secrets": []
  }
}
```

## 파일, 소켓, 수명 주기

명령과 파일 작업은 전용 워커를 공유합니다. Envd는 워커를 복제하기 전에 데몬 구성, 전송 자격 증명, 브로커 상태를 가립니다. 네이티브 `sudo`를 사용하는 `sandbox.mode: disabled`와 `sandbox.mode: restricted` 모두 네임스페이스 또는 마운트 경계 이탈, 원시 패킷 소켓, 네트워크 관리 권한, `io_uring`을 이용한 우회를 차단합니다. 관련 없는 특권 데몬이 실행 중이지 않고 Docker나 프록시 소켓이 마운트되어 있지 않은 일회용 샌드박스에서 이그레스 제어를 사용하세요. 세션이 닫히거나 만료되면 워커의 네트워크 연결을 중단하고 메모리에서 비밀 값을 지웁니다.

## 샌드박스 이미지 검증하기

저장소의 EIP 통합 테스트 모음을 사용해 일회용 컨테이너에서 사용자 정의 Linux 샌드박스 이미지를 검증합니다. 이전 프로바이더 테스트 기록은 [클라우드 검증 이력](egress-validation.md)을 참고하세요.

```bash
python3 crates/a13n-envd/tests/egress_linux.py /path/to/a13n-envd
python3 crates/a13n-envd/tests/execution_linux.py /path/to/a13n-envd --controlled
```
