---
title: ID とアクセス管理
description: マルチテナント構成の組織とワークスペース、メンバーの招待、サービスアカウント、OIDC SSO、RBAC ロール（runner、builder、admin）、API キーを管理します。
---

Service は、ブラウザーのログインセッションまたはワークスペース単位の API キーで**プリンシパル**（ユーザーアカウントや自動処理用のサービスアカウント）を認証します。リクエストごとに、そのプリンシパルに組織とワークスペースで現在**付与されている権限**に基づいて、操作を許可するか判断します。

## 組織とワークスペース

- **組織:** [初期セットアップ](get-started.md#register-your-administrator-account)で作成される最上位のテナント境界です。メンバーとワークスペースをまとめます。
- **ワークスペース:** エージェント、スレッド、環境、プロバイダー、接続、API キーの所有単位です。**Organization settings → Workspaces** で作成し（`POST /api/v1/organizations/{organization_id}/workspaces`）、使わなくなったワークスペースは `POST /api/v1/workspaces/{workspace_id}/archive` でアーカイブします。ログインセッションでは `X-Workspace-ID` でワークスペースを選択します。API キーは発行時に 1 つのワークスペースに紐づきます。

## ロール

| ロール    | 許可される操作                  | 主な用途                                             |
| --------- | ------------------------------- | ---------------------------------------------------- |
| `viewer`  | `read`                          | エージェント、会話、結果の確認                       |
| `runner`  | `read`、`run`                   | エージェントの実行、スレッドの管理、環境の利用       |
| `builder` | `read`、`run`、`write`          | エージェント、テンプレート、プロバイダーの作成と編集 |
| `admin`   | `read`、`run`、`write`、`admin` | メンバー、キー、ワークスペース設定、監査の管理       |

組織で付与された権限は所属するすべてのワークスペースに適用され、個々のワークスペースで付与された権限と合算されます。

`run` は、同じワークスペース内で他のユーザーが開始した実行についても、保留中のツール呼び出しの承認を任せられるユーザーやアプリケーションにだけ付与してください。`runner` は `write` がなくてもエージェントの作成要求を承認できます。承認前にツールと引数を確認してください。承認はその呼び出しにだけ有効です。再開後の実行では、承認者を `resumed_by_id` に記録し、元の実行主体（`principal_id`）を引き継ぎます。各操作には、受付時に記録した権限と、その主体の現在の権限の両方が必要です。

## 招待、メンバー、権限付与

### 招待

**Invitations** で新しいユーザーを招待します（`POST /api/v1/workspaces/{workspace_id}/invitations` または対応する組織のエンドポイントに `{email, role}` を送信します。ログインセッションが必要です）。[SMTP を設定済み](configuration.md#identity-and-mail)の場合は Service が招待リンクをメールで送信し、未設定の場合は使い捨ての `invitation_url` を返します。

### メンバーと権限付与

`GET /api/v1/organizations/{organization_id}/members` でメンバーを確認し、`/api/v1/workspaces/{workspace_id}/grants`（または `/api/v1/organizations/{organization_id}/grants`）に対する `POST`、`PATCH`、`DELETE` で、`{principal_id, role}` を使って既存のプリンシパルのアクセス権限を管理します。

## API キー

**API keys** で個人用のキーを発行します（`POST /api/v1/users/me/keys` に `{name, workspace_id, expires_at?}` を送信します。ログインセッションが必要です）。返された `secret` はその場でコピーし、`Authorization: Bearer $A13N_API_KEY` として送信します。

```sh
curl "${A13N_SERVICE_URL%/}/api/v1/workspaces/$WORKSPACE_ID" -H "Authorization: Bearer $A13N_API_KEY"
```

キーを取り消すには、`If-Match` を付けて `DELETE /api/v1/users/me/keys/{key_id}` を呼び出します（ワークスペース管理者として取り消す場合は `/api/v1/workspaces/{workspace_id}/keys` を使います）。

## サービスアカウント

**Workspace settings → Service accounts** で、アプリケーション専用のサービスアカウントをワークスペースごとに作成し（`POST /api/v1/workspaces/{workspace_id}/service-accounts` に `{"name": "Support app", "role": "runner"}` を送信）、`POST …/service-accounts/{account_id}/keys` でキーを発行します。一時停止には `PATCH {"status": "disabled"}`、廃止には `DELETE` を使います（`If-Match` を指定）。

## サインイン、セッション、OIDC SSO

- **ログインセッション:** Cookie で認証するブラウザーのリクエスト（`/api/v1/auth/login`、`/session`、`/logout`）のうち、状態を変更するものには `X-CSRF-Token` が必要です。ユーザーは **Personal settings** で、有効なセッション、パスワード、メールアドレスを管理し、自分のアカウントを無効化（`POST /api/v1/users/me/disable`）できます。組織管理者は **Members** からパスワードリセット用のリンクを発行できます。
- **OIDC SSO（`[auth.oidc]` / `A13N_AUTH__OIDC`）:** IdP にコールバック `{server.public_url}/api/v1/auth/oidc/{provider_id}/callback` を登録します（Discovery、PKCE S256、`RS256`/`ES256`、`openid profile email`）。`defaults` と、必要に応じてクレームに基づく `role_rules` を設定します（`A13N_AUTH__OIDC` は `[auth.oidc]` テーブル全体を置き換えます）。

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

- **Console から IdP でもサインアウトする:** プロバイダーが `end_session_endpoint` を公開している場合、Console は Service セッションを終了してからブラウザーをそのエンドポイントにリダイレクトします。ログアウト後に許可するリダイレクト URI として `{server.public_url}/login` を登録します。Service は ID トークンヒントを付けずにクライアント ID を送信します。IdP がこのフローに対応していることを確認してください。
- **IdP から連動してサインアウトする:** IdP が Back-Channel Logout に対応している場合は、同じ OIDC クライアントに `{server.public_url}/api/v1/auth/oidc/{provider_id}/backchannel-logout` を登録します。IdP でセッション ID を設定でき、デバイス単位でログアウトさせたい場合は、その設定を有効にします。セッション ID なしで作成されたセッションも、サブジェクトを指定した通知で失効させられます。API キーとスケジュールは、それぞれ独立した有効性を維持します。
- **組み込みのサインインアイコン（`brand`）:** Console は、一般的な発行者 URL（Google、Microsoft Entra、Authentik、Keycloak）、またはプロバイダー ID やラベルに含まれるブランド名の完全な語に基づいて、アイコンを自動で選びます。変更するには `brand` に `google`、`microsoft`、`okta`、`auth0`、`github`、`gitlab`、`cloudflare`、`authentik`、`keycloak`、`authelia`、`zitadel`、または既定の盾アイコンを表す `generic` を指定します。
- **表示用メールアドレス（`require_email_verified`）:** Service は、`email_verified` が真偽値の `true` のときに、ID トークンの `email` を表示専用のメタデータ（`oidc_email`）として保存します。`require_email_verified = true` が既定です。表示用メールアドレスはアカウントの紐づけやアクセス権限の付与には使いません。`email_verified` を省略するプロバイダー（Microsoft Entra ID の従業員テナント）や既定値を `False` にするプロバイダー（Authentik）では、ユーザーが未確認のアドレスを任意に設定できない場合に**限り**、`[auth.oidc.providers.<id>]` で `require_email_verified = false` を設定してください。
- **OIDC のみのサインイン:** OIDC アカウントに組織の `admin` ロールを手動で付与し、サインインできることを確認した後、API レプリカで `A13N_AUTH__PASSWORD_ENABLED=false` を設定します。初期セットアップで作成したパスワード認証の管理者は緊急復旧用に残すか、`a13n-service user disable --email <bootstrap-email>` で無効化します。PostgreSQL の `principals` から行を直接削除しないでください。OIDC セッションは `auth.oidc.session_seconds`（既定は 12 時間）で期限切れになります。

## 運用担当者によるアカウント管理

運用担当者は、CLI から任意のユーザーアカウントを停止または復旧できます（OIDC アカウントには `--principal-id usr_...` を使います）。メールによる復旧が使えない場合は、ローカルパスワードで認証する有効なユーザーのパスワードを直接リセットできます。

```sh
a13n-service --config service.toml user disable --email person@example.com
a13n-service --config service.toml user enable --email person@example.com
a13n-service --config service.toml user reset-password --email person@example.com
```

`user reset-password` は新しいパスワードの対話入力を求めます（`--password-stdin` を指定すると標準入力から読み取ります）。リセット時に、そのユーザーの既存のログインセッションと未使用の復旧リンクが失効します。無効化されたアカウントや OIDC 専用のアカウントには実行できません。

## 監査

変更できないアクセス・セキュリティイベント（`actor_id`、`action`、`outcome`）は、**組織設定（Organization settings）→ 監査（Audit）**（`/api/v1/organizations/{organization_id}/audit-events`）、**ワークスペース設定（Workspace settings）→ 監査（Audit）**（`/api/v1/workspaces/{workspace_id}/audit-events`）、または `GET /api/v1/users/me/audit-events` で確認できます。
