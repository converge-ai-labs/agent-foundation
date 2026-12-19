---
title: Identidad y acceso
description: Gestiona organizaciones y espacios de trabajo multiinquilino, invitaciones, cuentas de servicio, inicio de sesión único con OIDC, roles de RBAC y claves de API.
---

Service autentica las **identidades** (cuentas de usuario y cuentas de servicio automatizadas) mediante sesiones de inicio de sesión en el navegador o claves de API vinculadas a un espacio de trabajo. Autoriza cada solicitud según los **permisos** vigentes de la identidad en la organización y el espacio de trabajo.

## Organizaciones y espacios de trabajo

- **Organización:** es el límite superior de aislamiento entre inquilinos. Se crea durante la [configuración inicial](get-started.md#register-your-administrator-account) y agrupa a los miembros y sus espacios de trabajo.
- **Espacio de trabajo:** contiene los agentes, hilos, entornos, proveedores, conexiones y claves de API. Crea espacios en **Organization settings → Workspaces** (`POST /api/v1/organizations/{organization_id}/workspaces`) y archiva los que ya no uses con `POST /api/v1/workspaces/{workspace_id}/archive`. En una sesión iniciada, selecciona el espacio con `X-Workspace-ID`. Las claves de API ya están asociadas a un espacio concreto.

## Roles

| Rol       | Permisos efectivos              | Uso habitual                                                                             |
| --------- | ------------------------------- | ---------------------------------------------------------------------------------------- |
| `viewer`  | `read`                          | Consultar agentes, conversaciones y resultados                                           |
| `runner`  | `read`, `run`                   | Ejecutar agentes, gestionar hilos y usar entornos                                        |
| `builder` | `read`, `run`, `write`          | Crear y editar agentes, plantillas y proveedores                                         |
| `admin`   | `read`, `run`, `write`, `admin` | Gestionar miembros, claves y configuración del espacio de trabajo y consultar auditorías |

Los permisos de la organización se aplican a todos sus espacios de trabajo y se suman a los concedidos en cada espacio.

Concede `run` solo a personas o aplicaciones en las que confíes para aprobar llamadas a herramientas pendientes en ejecuciones de otros usuarios del mismo espacio de trabajo. Un `runner` sin `write` puede aprobar una solicitud para crear un agente. Revisa la herramienta y sus argumentos antes de aprobarla. La aprobación solo vale para esa llamada. La ejecución reanudada registra quién la aprobó en `resumed_by_id` y conserva la identidad original (`principal_id`). Cada acción debe estar permitida tanto por los permisos registrados al aceptar la ejecución como por los permisos actuales de esa identidad.

## Invitaciones, miembros y permisos

### Invitaciones

Invita a nuevos usuarios desde **Invitations** (`POST /api/v1/workspaces/{workspace_id}/invitations` o el endpoint equivalente de la organización, con `{email, role}`). Debes iniciar sesión. Si [SMTP está configurado](configuration.md#identity-and-mail), Service envía por correo el enlace de invitación; si no, devuelve una `invitation_url` de un solo uso.

### Miembros y permisos

Consulta los miembros con `GET /api/v1/organizations/{organization_id}/members`. Para gestionar el acceso de las identidades existentes, usa `POST`, `PATCH` o `DELETE` en `/api/v1/workspaces/{workspace_id}/grants` (o `/api/v1/organizations/{organization_id}/grants`) con `{principal_id, role}`.

## Claves de API

Con una sesión iniciada, crea claves personales en **API keys** (`POST /api/v1/users/me/keys` con `{name, workspace_id, expires_at?}`). Copia el `secret` que se muestra una sola vez y envíalo como `Authorization: Bearer $A13N_API_KEY`:

```sh
curl "${A13N_SERVICE_URL%/}/api/v1/workspaces/$WORKSPACE_ID" -H "Authorization: Bearer $A13N_API_KEY"
```

Para revocar una clave, usa `DELETE /api/v1/users/me/keys/{key_id}` con `If-Match`. Si administras el espacio de trabajo, puedes usar `/api/v1/workspaces/{workspace_id}/keys`.

## Cuentas de servicio

Crea una cuenta de servicio por aplicación y espacio de trabajo en **Workspace settings → Service accounts** (`POST /api/v1/workspaces/{workspace_id}/service-accounts` con `{"name": "Support app", "role": "runner"}`). Luego emite claves con `POST …/service-accounts/{account_id}/keys`. Para suspender el acceso, envía `PATCH {"status": "disabled"}`. Para retirar la cuenta, usa `DELETE` con `If-Match`.

## Inicio de sesión, sesiones e inicio de sesión único con OIDC

- **Sesiones de inicio de sesión:** las solicitudes del navegador autenticadas por cookie (`/api/v1/auth/login`, `/session`, `/logout`) requieren `X-CSRF-Token` cuando modifican el estado. En **Personal settings**, los usuarios pueden gestionar sus sesiones activas, la contraseña y el correo electrónico, o desactivar su cuenta (`POST /api/v1/users/me/disable`). Los administradores de la organización pueden generar enlaces de restablecimiento de contraseña desde **Members**.
- **Inicio de sesión único con OIDC (`[auth.oidc]` / `A13N_AUTH__OIDC`):** registra la URL de retorno `{server.public_url}/api/v1/auth/oidc/{provider_id}/callback` en tu proveedor de identidad (IdP), con Discovery, PKCE S256, `RS256`/`ES256` y `openid profile email`. Configura `defaults` y, si hace falta, reglas de roles basadas en atributos (`role_rules`). `A13N_AUTH__OIDC` reemplaza toda la tabla `[auth.oidc]`:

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

- **Cerrar sesión en el IdP:** si el proveedor publica un `end_session_endpoint`, Console dirige el navegador a ese endpoint después de cerrar la sesión en Service. Registra `{server.public_url}/login` como URI de redirección permitida tras el cierre de sesión. Service envía el ID del cliente sin adjuntar un token de ID como pista. Comprueba que el IdP admita ese flujo.
- **Cerrar sesión desde el IdP:** si el proveedor admite Back-Channel Logout, registra `{server.public_url}/api/v1/auth/oidc/{provider_id}/backchannel-logout` para el mismo cliente OIDC. Para cerrar sesión por dispositivo, habilita los ID de sesión en el IdP si ofrece esa opción. Las notificaciones de cierre de sesión por sujeto también permiten revocar sesiones creadas sin ID de sesión. Las claves de API y las programaciones conservan su propia vigencia.
- **Iconos integrados de inicio de sesión (`brand`):** Console reconoce automáticamente las URL de emisores habituales (Google, Microsoft Entra, Authentik y Keycloak) o el nombre completo de la marca en el ID o la etiqueta del proveedor. Para elegir uno explícitamente, configura `brand` con `google`, `microsoft`, `okta`, `auth0`, `github`, `gitlab`, `cloudflare`, `authentik`, `keycloak`, `authelia`, `zitadel` o `generic` para mostrar el escudo predeterminado.
- **Correo mostrado (`require_email_verified`):** de forma predeterminada (`require_email_verified = true`), Service conserva el `email` del token de ID como metadato de presentación (`oidc_email`) solo cuando `email_verified` es el booleano `true`. Esta dirección no vincula cuentas ni concede acceso. Si el proveedor omite `email_verified` (inquilinos de personal de Microsoft Entra ID) o usa `False` de forma predeterminada (Authentik), configura `require_email_verified = false` en `[auth.oidc.providers.<id>]` **solo** cuando los usuarios no puedan elegir direcciones sin verificar.
- **Inicio de sesión solo con OIDC:** asigna manualmente el rol `admin` de la organización a una cuenta OIDC y verifica que pueda iniciar sesión. Luego configura `A13N_AUTH__PASSWORD_ENABLED=false` en las réplicas de la API. Conserva la cuenta administrativa inicial con contraseña para emergencias. Si necesitas desactivarla, usa `a13n-service user disable --email <bootstrap-email>` sin borrar filas de `principals` directamente en PostgreSQL. Las sesiones OIDC caducan tras `auth.oidc.session_seconds` (12 horas de forma predeterminada).

## Gestiona cuentas desde la CLI de operación

Desde la CLI, los operadores pueden suspender o reactivar cualquier cuenta de usuario (usa `--principal-id usr_...` para cuentas OIDC). Si la recuperación por correo no está disponible, también pueden restablecer directamente la contraseña de una cuenta activa con contraseña local:

```sh
a13n-service --config service.toml user disable --email person@example.com
a13n-service --config service.toml user enable --email person@example.com
a13n-service --config service.toml user reset-password --email person@example.com
```

`user reset-password` pide la nueva contraseña de forma interactiva. Con `--password-stdin`, la lee de la entrada estándar. El comando revoca las sesiones de inicio de sesión activas y los enlaces de recuperación pendientes, y rechaza las cuentas deshabilitadas o que solo admiten OIDC.

## Auditoría

Consulta los eventos inmutables de acceso y seguridad (`actor_id`, `action`, `outcome`) en **Organization settings → Audit** (`/api/v1/organizations/{organization_id}/audit-events`), **Workspace settings → Audit** (`/api/v1/workspaces/{workspace_id}/audit-events`) o con `GET /api/v1/users/me/audit-events`.
