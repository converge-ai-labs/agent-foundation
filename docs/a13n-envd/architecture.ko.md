---
title: 'Envd 내부 구조: EIP 와이어 프로토콜, 샌드박스 워커, 이그레스 브로커'
sidebarTitle: 아키텍처 상세
description: a13n-envd와 EIP 0.5의 제어·데이터 분리 프레이밍, 작업 재처리 유형, 디스크 출력 페이징, OS 샌드박스, 커널 라우팅 기반 HTTPS 비밀 값 주입을 설명합니다.
---

이 문서는 `a13n-envd`(Rust 데몬)와 `a13n-envd-client`(Python 클라이언트)가 stdio, HTTPS, 역방향 WebSocket 터널을 통해 파일 작업, 프로세스 실행, 데스크톱 GUI 조작을 어떻게 처리하는지 설명합니다. 중복 호출을 결정론적으로 처리하는 규칙, OS 커널 수준의 격리, 비밀 값을 노출하지 않는 HTTPS 이그레스도 다룹니다. 구성과 사용법은 [실행 경계](isolation.md), [세션 이그레스](egress.md), [Python 클라이언트 레퍼런스](python-client.md)를 참고하세요.

## 디바이스와 세션, EIP 0.5의 이중 플레인 프레이밍

EIP는 하나의 **디바이스**와 그 위에서 다중화하는 독립적인 **세션**을 구분합니다. 디바이스는 실행 중인 `a13n-envd` 프로세스 하나이며, `device_id`와 재시작할 때마다 증가하는 `generation`으로 식별합니다. 세션은 `session_id`와 `owner_epoch`로 식별합니다.

```mermaid
flowchart LR
    subgraph Client["a13n-envd-client (Python)"]
        Coord["RequestCoordinator<br/>단일 리더 및 요청 수용 한도"]
        Sess["EIPSession (eip_session + eip_owner_epoch)"]
    end

    subgraph Wire["전송 채널 (stdio / HTTPS / 역방향 WS)"]
        Control["ControlFrame: JSON-RPC 2.0"]
        Data["DataFrame: 원시 바이너리 청크"]
    end

    subgraph Daemon["a13n-envd (Rust)"]
        Router["디바이스 라우터와 세션 원장"]
        Worker["격리된 세션 워커<br/>(파일, 셸, 데스크톱)"]
        Spool["디스크 기반 출력 스풀"]
    end

    Sess --> Coord --> Control & Data --> Router
    Router --> Worker --> Spool

    class Coord,Sess,Router,Worker a13n
    class Control,Data ext
    class Spool store
```

1. **이중 플레인 다중화:** `ControlFrame` 메시지는 크기가 제한된 JSON-RPC 2.0 요청과 응답을 전송합니다. 배치 요청은 지원하지 않습니다. 대용량 파일 읽기, 업로드, 데스크톱 스크린샷은 원시 바이너리 `DataFrame` 스트림으로 전송합니다. 이렇게 하면 Base64 인코딩으로 크기가 33% 늘어나거나 대형 JSON을 힙에 할당하는 일을 피할 수 있습니다.
2. **세대 및 에포크 펜싱:** `session.open`은 `expected_device_id`와 `expected_generation`을 확인합니다. 재시작한 데몬은 이 검사를 통해 이전 세대의 상태를 연결하려는 요청을 거부합니다. `session.attach`로 다시 연결하면 `owner_epoch`가 증가하여, 이전 클라이언트 연결에서 뒤늦게 도착하는 패킷을 즉시 차단합니다.

## 작업 원장과 세 가지 재처리 유형

모든 세션 작업에는 `EIPCallContext(operation_id, timeout_ms)`가 포함됩니다. Envd는 `(protocol, method, canonical_params)`를 해시합니다. 호출자는 재연결 후 다음 세 가지 재처리 규칙에 따라 진행 중이거나 이미 끝난 변경 작업의 결과를 일관되게 확인할 수 있습니다.

| 재처리 유형         | 대표 메서드                                                                                                                        | 중복 `operation_id`에 대한 데몬 동작                                                                                                                                                        |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ledger_external`   | `initialize`, `device.*`, `session.open`, `session.attach`, `session.close`, `egress.update`                                       | 세션 원장 외부에서 명시적인 `generation`, `owner_epoch` 또는 `expected_revision` CAS로 관리합니다.                                                                                          |
| `active_only`       | `file.read_text`, `file.list`, `file.search`, `process.wait`, `output.read`, `computer.observe`, `computer.a11y_*`                 | 진행 중인 호출의 중복을 차단하고(`operation_in_progress`) `operation.cancel`을 처리합니다. 완료된 작업의 응답 페이지는 보관하지 않습니다.                                                   |
| `terminal_evidence` | `file.write_text`, `file.patch_text`, `shell.exec`, `process.start`, `process.kill`, `computer.click`, `computer.{ax,uia,atspi}_*` | 작업 실행에 앞서 원장에 등록하고 최종 결과나 오류를 담은 처리 기록을 보관합니다. 다이제스트가 같으면 저장한 기록을 다시 반환하고, 다르면 작업을 다시 실행하지 않고 `conflict`를 반환합니다. |

명령의 stdout과 stderr는 개별 네트워크 소켓과 독립적으로, 데몬이 관리하는 크기 제한 디스크 버퍼에 쌓입니다. `EIPOutputReader`는 `output.read`로 바이트를 페이지 단위로 읽습니다. 오프셋이 연속적인지, 바이트 카운터가 감소하지 않는지, 미리보기의 시작 부분이 바뀌지 않았는지 확인하고, 실행 증거가 손상된 경우 `EIPProtocolError`로 세션을 차단합니다.

## 플랫폼별 OS 샌드박스와 microVM 격리

`session.open`은 데몬 시작 시 정해진 권한 상한 안에서 불변의 `ExecutionBoundary`를 구성합니다. 이 경계는 결정론적으로 계산한 SHA-256 `policy_digest`와 함께 보고됩니다.

| 백엔드 (`boundary.backend`) | OS / 모드                     | 격리 적용 방식과 권한 보장                                                                                                                                                                                 |
| --------------------------- | ----------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `linux_bubblewrap`          | Linux `sandbox: restricted`   | 마운트, PID, IPC 네임스페이스를 사용해 정규화된 `grants`와 최소한의 읽기 전용 `/usr` 런타임만 노출합니다. 커널 권한(capabilities)을 제거하고 `no_new_privs`를 설정합니다 (`privilege_gain_blocked: true`). |
| `linux_managed`             | Linux `egress: controlled`    | 보호 경로를 미리 가린 시스템 트리에서 워커를 복제하여 전용 마운트, PID, IPC, 네트워크 네임스페이스에 배치합니다. 네이티브 `sudo`를 거쳐도 `seccomp` 및 커널 권한 제한은 유지됩니다.                        |
| `macos_seatbelt`            | macOS `sandbox: restricted`   | `sandbox-exec`로 정규화된 경로 규칙을 적용합니다 (`privilege_gain_blocked: false`; 접근을 허용한 경로의 상위 경로가 바뀌지 않아야 합니다).                                                                 |
| `windows_mxc`               | Windows `sandbox: restricted` | 네이티브 Microsoft eXecution Container(MXC)의 Process Security Environments와, 닫힐 때 프로세스를 종료하는 Job 객체로 허용 경로의 핸들을 안정적으로 유지합니다.                                            |
| `boxlite` / `microsandbox`  | Linux `isolation: {mode: vm}` | 세션마다 전용 Linux microVM 하나를 부팅합니다(게스트 root는 `0:0`). 일회용 루프백 RPC 토큰으로 호스트 데몬과 통신합니다.                                                                                   |

Linux에서 명령이 root에서 비root UID로 전환하면 Envd 감독 프로세스는 하위 프로세스가 `sudo`를 호출하더라도 전체 POSIX 프로세스 그룹을 종료하고 회수하는 데 필요한 만큼만 시그널 전송 권한을 유지합니다. Windows에서 세션을 닫을 때는 닫힘 시 프로세스를 종료하도록 설정된 Job이 비워질 때까지 기다린 후 워커 상태를 삭제합니다.

## 워커 외부에서 동작하는 이그레스 제어 브로커

Linux에서 `egress_mode: "controlled"`가 활성화되어 있으면 실제 API 자격 증명은 높은 권한으로 동작하는 워커 외부 브로커에만 보관됩니다. Linux 6.1.2 이상과 `unshare`, `ip`, `nft`, `seccomp`, `pidfds`가 필요합니다.

```mermaid
sequenceDiagram
    participant Host as 신뢰할 수 있는 호출자
    participant Broker as Envd root 브로커 (메모리 내 비밀 값 및 CA)
    participant Worker as 세션 워커 (전용 netns 및 경로를 가린 파일 시스템)
    participant Upstream as 허용된 HTTPS 호스트 (443)

    Host->>Broker: session.open (GH_TOKEN="<real-secret>", inject_hosts=["api.github.com"])
    Broker->>Broker: .a13n/config/broker 경로를 가리고 센티널 a13n_7d4e9c2a_GH_TOKEN 생성
    Broker->>Worker: GH_TOKEN=a13n_7d4e9c2a_GH_TOKEN 및 세션 CA 번들로 워커 시작
    Worker->>Broker: curl https://api.github.com (커널/nftables가 투명하게 라우팅)
    Broker->>Broker: DNS 조회 결과의 사설/루프백/메타데이터 IP 거부, 허용 목록과 inject_hosts 확인
    Broker->>Upstream: Authorization 헤더에 실제 값을 넣어 TLS 443으로 요청
    Upstream-->>Broker: HTTP/1.1 응답 헤더와 본문 청크
    Broker->>Broker: 청크 경계에 걸쳐 있더라도 정확히 일치하는 비밀 값의 바이트를 가림
    Broker-->>Worker: 비밀 값을 가린 응답 스트림
```

1. **복제 전 경로 가리기와 불변 런타임:** Envd는 세션을 받기 전에 브로커 바이너리와 CA 자료의 스냅샷을 전용 마운트에 저장합니다. 템플릿 트리에서 데몬 구성, 전송 토큰, `.a13n` 디렉터리를 가립니다. 따라서 `sandbox: disabled`에서도 root 워크로드가 상위 경로의 이름을 바꿔 해당 경로를 드러낼 수 없습니다. `seccomp`는 `raw`, `packet`, `VSOCK`, `io_uring`을 사용한 소켓 우회를 차단합니다.
2. **HTTPS 헤더에 한정된 치환과 스트리밍 마스킹:** 커널 라우팅이 `HTTP_PROXY` 환경 변수에 의존하지 않고 워커의 IPv4 트래픽을 브로커로 보냅니다. DNS 조회 시 사설, 루프백, 링크 로컬, 클라우드 메타데이터 IP를 거부하고 검증된 공인 IP에 연결을 고정합니다. 목적지가 `inject_hosts`와 일치하는 HTTPS(`443`) 요청의 **헤더 값**에서만 센티널을 실제 비밀 값으로 치환합니다(`port 80`에서는 센티널을 포함한 헤더를 바로 거부합니다). 응답 헤더, 본문, 트레일러를 청크 경계에 걸쳐 검사해 비밀 값이 원문 그대로 반환되면 가립니다.
3. **CAS를 통한 무중단 교체(`egress.update`):** `expected_revision`으로 비밀 값을 교체하면 브로커의 메모리 내 매핑을 갱신하면서 **센티널 문자열은 그대로 유지합니다**. 이미 실행 중인 세션 프로세스도 바로 다음 HTTPS 호출부터 새 토큰으로 인증합니다. 비밀 값을 제거하면 해당 센티널을 폐기하고 이후 이 값을 포함하는 헤더는 거부합니다.
