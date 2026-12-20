---
title: 계정 및 접근 권한 관리
description: 멀티테넌트 환경에서 조직, 워크스페이스, 구성원 초대, 서비스 계정, OIDC SSO, RBAC 역할(runner, builder, admin), API 키를 관리합니다.
---

Service는 브라우저 로그인 세션이나 워크스페이스 단위의 API 키로 **인증 주체**(개인 사용자 계정과 자동화용 서비스 계정)를 인증합니다. 요청을 받을 때마다 해당 주체에 현재 부여된 **조직 및 워크스페이스 권한**을 기준으로 요청 허용 여부를 결정합니다.

## 조직과 워크스페이스

- **조직:** [초기 설정](get-started.md#register-your-administrator-account) 시 생성되는 최상위 테넌트 경계로, 구성원과 워크스페이스를 하나로 묶습니다.
- **워크스페이스:** 에이전트, 스레드, 환경, 공급자, 연결, API 키가 속하는 단위입니다. **Organization settings → Workspaces**에서 워크스페이스를 만들고(`POST /api/v1/organizations/{organization_id}/workspaces`), 더 이상 사용하지 않는 워크스페이스는 `POST /api/v1/workspaces/{workspace_id}/archive`로 보관 처리합니다. 로그인 세션에서는 `X-Workspace-ID`로 워크스페이스를 선택합니다. API 키는 발급 시 하나의 워크스페이스에 연결됩니다.

## 역할

| 역할      | 허용되는 작업                   | 주요 용도                                |
| --------- | ------------------------------- | ---------------------------------------- |
| `viewer`  | `read`                          | 에이전트, 대화, 결과 조회                |
| `runner`  | `read`, `run`                   | 에이전트 실행, 스레드 관리, 환경 사용    |
| `builder` | `read`, `run`, `write`          | 에이전트, 템플릿, 공급자 생성 및 편집    |
| `admin`   | `read`, `run`, `write`, `admin` | 구성원, 키, 워크스페이스 설정, 감사 관리 |

조직에서 부여한 권한은 조직 내 모든 워크스페이스에 적용되며 각 워크스페이스에서 부여한 권한과 합산됩니다.

같은 워크스페이스에서 다른 사용자가 시작한 실행의 도구 호출까지 승인하도록 맡길 수 있는 사용자나 애플리케이션에만 `run`을 부여하세요. `runner`는 `write` 없이도 에이전트 생성 요청을 승인할 수 있습니다. 승인 전에 도구와 인수를 확인하세요. 승인은 해당 호출에만 적용됩니다. 실행을 재개하면 승인자는 `resumed_by_id`에 기록되고, 원래 실행 주체(`principal_id`)의 신원으로 작업이 계속됩니다. 각 작업은 실행 접수 시 기록된 권한과 해당 주체의 현재 권한이 모두 허용해야 합니다.

## 초대, 구성원 및 권한 부여

### 초대

**Invitations**에서 새 사용자를 초대합니다. API를 사용할 때는 로그인 세션으로 `POST /api/v1/workspaces/{workspace_id}/invitations` 또는 이에 해당하는 조직 엔드포인트에 `{email, role}`을 보냅니다. [SMTP를 설정](configuration.md#identity-and-mail)한 경우 Service가 초대 링크를 이메일로 발송합니다. 그 외에는 일회용 `invitation_url`을 반환합니다.

### 구성원 및 권한 부여

`GET /api/v1/organizations/{organization_id}/members`로 구성원을 조회합니다. 기존 인증 주체의 접근 권한을 관리하려면 `/api/v1/workspaces/{workspace_id}/grants` 또는 `/api/v1/organizations/{organization_id}/grants`에 `{principal_id, role}`을 지정해 `POST`, `PATCH`, `DELETE` 요청을 보냅니다.

## API 키

**API keys**에서 개인 키를 발급합니다. API를 사용할 때는 로그인 세션으로 `POST /api/v1/users/me/keys`에 `{name, workspace_id, expires_at?}`를 보냅니다. 발급 시 한 번만 표시되는 `secret`을 복사하고 `Authorization: Bearer $A13N_API_KEY` 헤더로 전송합니다.

```sh
curl "${A13N_SERVICE_URL%/}/api/v1/workspaces/$WORKSPACE_ID" -H "Authorization: Bearer $A13N_API_KEY"
```

키를 폐기하려면 `If-Match` 헤더를 포함해 `DELETE /api/v1/users/me/keys/{key_id}`를 호출합니다. 워크스페이스 관리자는 `/api/v1/workspaces/{workspace_id}/keys`를 사용합니다.

## 서비스 계정

**Workspace settings → Service accounts**에서 워크스페이스별로 애플리케이션 전용 서비스 계정을 만듭니다(`POST /api/v1/workspaces/{workspace_id}/service-accounts`에 `{"name": "Support app", "role": "runner"}` 전송). 그런 다음 `POST …/service-accounts/{account_id}/keys`로 키를 발급합니다. `If-Match`를 포함해 `PATCH {"status": "disabled"}`로 계정 사용을 일시 중지하거나 `DELETE`로 계정을 삭제합니다.

## 로그인, 세션 및 OIDC SSO

- **로그인 세션:** 쿠키로 인증하는 브라우저 요청(`/api/v1/auth/login`, `/session`, `/logout`) 중 상태를 변경하는 호출에는 `X-CSRF-Token`이 필요합니다. 사용자는 **Personal settings**에서 활성 세션, 비밀번호, 이메일을 관리하고 자신의 계정을 비활성화할 수 있습니다(`POST /api/v1/users/me/disable`). 조직 관리자는 **Members**에서 비밀번호 재설정 링크를 발급할 수 있습니다.
- **OIDC SSO(`[auth.oidc]` / `A13N_AUTH__OIDC`):** ID 공급자(IdP)에 콜백 `{server.public_url}/api/v1/auth/oidc/{provider_id}/callback`을 등록합니다(Discovery, PKCE S256, `RS256`/`ES256`, `openid profile email`). `defaults`를 설정하고 필요하면 클레임 기반 `role_rules`를 추가합니다. `A13N_AUTH__OIDC`를 지정하면 `[auth.oidc]` 테이블 전체를 대체합니다.

```json
{
  "defaults": [{"workspace_id": "ws_example", "role": "runner"}],
  "providers": {
    "team": {
      "label": "Team Identity",
      "issuer": "https://identity.example.com/realms/team",
      "client_id": "a13n-console",
      "client_secret": "replace-at-deploy-time",
      "extra_scopes": ["groups"],
      "role_rules": [
        {"match": {"groups": "console-admins"}, "organization_id": "org_example", "role": "admin"}
      ]
    }
  }
}
```

- **Console에서 IdP까지 로그아웃:** 공급자가 `end_session_endpoint`를 공개하면 Console은 Service 세션을 종료한 뒤 브라우저를 해당 엔드포인트로 보냅니다. `{server.public_url}/login`을 로그아웃 후 허용할 리디렉션 URI로 등록합니다. Service는 ID 토큰 힌트 없이 클라이언트 ID를 전송하므로 IdP에서 이 방식을 지원하는지 확인합니다.
- **IdP에서 시작하는 로그아웃:** IdP가 Back-Channel Logout을 지원하면 같은 OIDC 클라이언트에 `{server.public_url}/api/v1/auth/oidc/{provider_id}/backchannel-logout`을 등록합니다. 기기별 로그아웃이 필요하고 IdP에서 세션 ID 설정을 제공하는 경우 해당 설정을 활성화합니다. 세션 ID 없이 만든 세션도 사용자 식별자(subject) 기반 알림을 통해 무효화할 수 있습니다. API 키와 일정의 유효성은 별도로 관리됩니다.
- **기본 제공 로그인 아이콘(`brand`):** Console은 널리 쓰이는 발급자 URL(Google, Microsoft Entra, Authentik, Keycloak)이나 공급자 ID 또는 레이블에서 독립된 단어로 쓰인 브랜드명을 인식해 아이콘을 자동으로 선택합니다. `brand`로 직접 지정할 수도 있습니다(`google`, `microsoft`, `okta`, `auth0`, `github`, `gitlab`, `cloudflare`, `authentik`, `keycloak`, `authelia`, `zitadel`, 기본 방패 아이콘은 `generic`).
- **표시용 이메일(`require_email_verified`):** 기본값인 `require_email_verified = true`를 사용하면 `email_verified`가 불리언 `true`일 때만 Service가 ID 토큰의 `email`을 표시용 메타데이터(`oidc_email`)로 저장합니다. 표시용 이메일은 계정 연결이나 접근 권한 부여에 사용하지 않습니다. 공급자가 `email_verified`를 생략하거나(Microsoft Entra ID 직원 테넌트) 기본값으로 `False`를 사용하는 경우(Authentik), 사용자가 검증되지 않은 주소를 임의로 지정할 수 **없을 때만** `[auth.oidc.providers.<id>]`에 `require_email_verified = false`를 설정합니다.
- **OIDC 로그인만 허용:** OIDC 계정에 조직 `admin` 역할을 수동으로 부여하고 로그인을 확인한 뒤 API 복제본에 `A13N_AUTH__PASSWORD_ENABLED=false`를 설정합니다. 비상 복구용으로 초기 비밀번호 관리자 계정을 유지하거나 `a13n-service user disable --email <bootstrap-email>`로 비활성화합니다. PostgreSQL의 `principals`에서 행을 직접 삭제하지 않습니다. OIDC 세션은 `auth.oidc.session_seconds`에 지정한 시간(기본값 12시간)이 지나면 만료됩니다.

## 운영자의 계정 관리

운영자는 CLI에서 모든 사용자 계정을 일시 중지하거나 다시 활성화할 수 있습니다. OIDC 계정은 `--principal-id usr_...`로 지정합니다. 이메일로 복구할 수 없는 경우 활성 상태인 로컬 비밀번호 계정의 비밀번호를 직접 재설정할 수 있습니다.

```sh
a13n-service --config service.toml user disable --email person@example.com
a13n-service --config service.toml user enable --email person@example.com
a13n-service --config service.toml user reset-password --email person@example.com
```

`user reset-password`는 대화형으로 새 비밀번호를 입력받거나 `--password-stdin`을 지정하면 표준 입력에서 읽습니다. 사용자의 기존 로그인 세션과 아직 유효한 복구 링크를 무효화합니다. 비활성화된 계정과 OIDC 전용 계정의 비밀번호는 재설정할 수 없습니다.

## 감사

**Organization settings → Audit**(`/api/v1/organizations/{organization_id}/audit-events`), **Workspace settings → Audit**(`/api/v1/workspaces/{workspace_id}/audit-events`) 또는 `GET /api/v1/users/me/audit-events`에서 변경할 수 없는 접근 및 보안 이벤트 기록(`actor_id`, `action`, `outcome`)을 확인합니다.
