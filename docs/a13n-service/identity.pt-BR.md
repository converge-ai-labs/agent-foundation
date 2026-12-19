---
title: Identidade e acesso
description: Gerencie organizações multilocatário, workspaces, convites de membros, contas de serviço, OIDC SSO, papéis RBAC (runner, builder, admin) e chaves de API.
---

O Service autentica **principals** (contas de usuários humanos e contas de serviço automatizadas) por meio de sessões de login no navegador ou chaves de API com escopo de workspace, e autoriza cada requisição com base nas **concessões (grants)** atuais do principal na organização e no workspace.

## Organizações e workspaces

- **Organização:** Limite de locatário de nível superior criado no [bootstrap](get-started.md#register-your-administrator-account), agrupando membros e workspaces.
- **Workspace:** Detém agentes, threads, ambientes, provedores, conexões e chaves de API. Crie workspaces em **Configurações da organização → Workspaces** (`POST /api/v1/organizations/{organization_id}/workspaces`) e arquive os desativados via `POST /api/v1/workspaces/{workspace_id}/archive`. Sessões de login selecionam um workspace com `X-Workspace-ID`; chaves de API já são vinculadas a um único workspace.

## Papéis

| Papel     | Verbos efetivos                 | Atribuição típica                                    |
| --------- | ------------------------------- | ---------------------------------------------------- |
| `viewer`  | `read`                          | Inspecionar agentes, conversas e resultados          |
| `runner`  | `read`, `run`                   | Executar agentes, gerenciar threads e usar ambientes |
| `builder` | `read`, `run`, `write`          | Criar e editar agentes, templates e provedores       |
| `admin`   | `read`, `run`, `write`, `admin` | Gerenciar membros, chaves, configurações e auditoria |

Concessões de organização aplicam-se a todos os workspaces da organização e combinam-se aditivamente com as concessões de workspace.

Conceda `run` apenas a pessoas ou aplicações em que você confia para aprovar chamadas de ferramentas pendentes nas execuções de outros usuários do mesmo workspace. Um `runner` sem `write` pode aprovar uma solicitação de criação de agente. Confira a ferramenta e os argumentos antes de aprovar. A aprovação vale apenas para aquela chamada. A execução retomada registra quem aprovou em `resumed_by_id` e mantém a identidade original (`principal_id`). Cada ação precisa ser permitida tanto pelas permissões registradas no aceite da execução quanto pelas permissões atuais dessa identidade.

## Convites, membros e concessões

### Convites

Convide novos usuários em **Convites** (`POST /api/v1/workspaces/{workspace_id}/invitations` ou o equivalente na organização com `{email, role}`, requer sessão de login). O Service envia o link por e-mail quando o [SMTP está configurado](configuration.md#identity-and-mail) ou retorna uma `invitation_url` de uso único.

### Membros e concessões

Gerencie o acesso de principals existentes via `GET /api/v1/organizations/{organization_id}/members` e `POST` / `PATCH` / `DELETE` em `/api/v1/workspaces/{workspace_id}/grants` (ou `/api/v1/organizations/{organization_id}/grants`) com `{principal_id, role}`.

## Chaves de API

Emita chaves pessoais em **Chaves de API** (`POST /api/v1/users/me/keys` com `{name, workspace_id, expires_at?}`, requer sessão de login). Copie o `secret` retornado uma única vez e envie-o como `Authorization: Bearer $A13N_API_KEY`:

```sh
curl "${A13N_SERVICE_URL%/}/api/v1/workspaces/$WORKSPACE_ID" -H "Authorization: Bearer $A13N_API_KEY"
```

Revogue chaves via `DELETE /api/v1/users/me/keys/{key_id}` (ou `/api/v1/workspaces/{workspace_id}/keys` como administrador do workspace) com `If-Match`.

## Contas de serviço

Crie contas de serviço dedicadas por workspace para aplicações em **Configurações do workspace → Contas de serviço** (`POST /api/v1/workspaces/{workspace_id}/service-accounts` com `{"name": "Support app", "role": "runner"}`) e emita chaves em `POST …/service-accounts/{account_id}/keys`. Pause com `PATCH {"status": "disabled"}` ou encerre definitivamente com `DELETE` (usando `If-Match`).

## Login, sessões e OIDC SSO

- **Sessões de login:** Requisições de navegador autenticadas por cookie (`/api/v1/auth/login`, `/session`, `/logout`) exigem `X-CSRF-Token` em chamadas que alteram estado. Usuários gerenciam sessões ativas, senhas, e-mail e autodesativação (`POST /api/v1/users/me/disable`) em **Configurações pessoais**, e administradores da organização podem emitir links de redefinição de senha em **Membros**.
- **OIDC SSO (`[auth.oidc]` / `A13N_AUTH__OIDC`):** Registre o callback `{server.public_url}/api/v1/auth/oidc/{provider_id}/callback` no seu IdP (Discovery, PKCE S256, `RS256`/`ES256`, `openid profile email`) e configure `defaults` além de `role_rules` opcionais baseadas em claims (`A13N_AUTH__OIDC` substitui toda a tabela `[auth.oidc]`):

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

- **Logout no IdP:** Para provedores que publicam `end_session_endpoint`, o Console redireciona o navegador para esse endereço após encerrar a sessão do Service. Registre `{server.public_url}/login` como URI de redirecionamento pós-logout permitida. O Service envia o client ID sem ID token hint; confirme que o seu IdP suporta esse fluxo.
- **Logout iniciado pelo IdP:** Se o seu IdP suporta Back-Channel Logout, registre `{server.public_url}/api/v1/auth/oidc/{provider_id}/backchannel-logout` para o mesmo cliente OIDC. Ative IDs de sessão no IdP caso ele ofereça essa opção e você queira logout por dispositivo. Sessões criadas sem ID de sessão ainda podem ser revogadas por notificações de subject. Chaves de API e agendamentos (Schedules) mantêm sua própria validade.
- **Ícones de login integrados (`brand`):** O Console reconhece automaticamente URLs de emissor comuns (Google, Microsoft Entra, Authentik, Keycloak) ou tokens inteiros de marca no ID/rótulo do provedor. Sobrescreva explicitamente com `brand` (`google`, `microsoft`, `okta`, `auth0`, `github`, `gitlab`, `cloudflare`, `authentik`, `keycloak`, `authelia`, `zitadel` ou `generic` para o escudo padrão).
- **E-mail de exibição (`require_email_verified`):** O Service armazena o `email` do ID token estritamente como metadado de exibição (`oidc_email`) quando `email_verified` é booleano `true` (`require_email_verified = true` por padrão; o e-mail de exibição nunca vincula contas nem concede acesso). Para provedores que omitem `email_verified` (locatários corporativos do Microsoft Entra ID) ou o definem como `False` por padrão (Authentik), defina `require_email_verified = false` em `[auth.oidc.providers.<id>]` **apenas** quando os usuários não puderem definir endereços arbitrários não verificados.
- **Login exclusivo via OIDC:** Após promover uma conta OIDC para `admin` manual da organização e verificar o login, defina `A13N_AUTH__PASSWORD_ENABLED=false` nas réplicas da API. Mantenha o administrador de senha do bootstrap para recuperação de emergência (ou desative-o com `a13n-service user disable --email <bootstrap-email>` — nunca exclua linhas diretamente de `principals` no PostgreSQL). Sessões OIDC expiram após `auth.oidc.session_seconds` (padrão de 12 horas).

## Controle de contas por operadores

Operadores podem suspender ou restaurar qualquer conta de usuário pela CLI (use `--principal-id usr_...` para contas OIDC) ou redefinir diretamente a senha de um usuário ativo com senha local quando a recuperação por e-mail não estiver disponível:

```sh
a13n-service --config service.toml user disable --email person@example.com
a13n-service --config service.toml user enable --email person@example.com
a13n-service --config service.toml user reset-password --email person@example.com
```

`user reset-password` solicita a nova senha de forma interativa (ou lê de stdin com `--password-stdin`), revoga as sessões de login existentes e links de recuperação pendentes do usuário e recusa contas desativadas ou exclusivas de OIDC.

## Auditoria

Inspecione eventos imutáveis de acesso e segurança (`actor_id`, `action`, `outcome`) em **Configurações da organização → Auditoria** (`/api/v1/organizations/{organization_id}/audit-events`), **Configurações do workspace → Auditoria** (`/api/v1/workspaces/{workspace_id}/audit-events`) ou `GET /api/v1/users/me/audit-events`.
