---
title: Identitäten und Zugriffsrechte
description: Verwalte Organisationen und Workspaces in einer mandantenfähigen Instanz, Einladungen, Dienstkonten, OIDC-SSO, RBAC-Rollen (runner, builder, admin) und API-Schlüssel.
---

Service authentifiziert **Identitäten** (Benutzerkonten und automatisierte Dienstkonten) über Anmeldesitzungen im Browser oder über an einen Workspace gebundene API-Schlüssel. Für jede Anfrage prüft Service die aktuellen **Rollenzuweisungen** dieser Identität in der Organisation und im Workspace.

## Organisationen und Workspaces

- **Organisation:** Die oberste Mandantengrenze entsteht bei der [Ersteinrichtung](get-started.md#register-your-administrator-account) und fasst Mitglieder und Workspaces zusammen.
- **Workspace:** Enthält Agenten, Threads, Ausführungsumgebungen, Anbieter, Verbindungen und API-Schlüssel. Lege Workspaces unter **Organization settings → Workspaces** (`POST /api/v1/organizations/{organization_id}/workspaces`) an. Nicht mehr benötigte Workspaces archivierst du mit `POST /api/v1/workspaces/{workspace_id}/archive`. Bei Anmeldesitzungen wählst du den Workspace über `X-Workspace-ID` aus. API-Schlüssel sind bereits an einen Workspace gebunden.

## Rollen

| Rolle     | Berechtigungen                  | Typische Aufgaben                                                                       |
| --------- | ------------------------------- | --------------------------------------------------------------------------------------- |
| `viewer`  | `read`                          | Agenten, Unterhaltungen und Ergebnisse ansehen                                          |
| `runner`  | `read`, `run`                   | Agenten ausführen, Threads verwalten und Ausführungsumgebungen nutzen                   |
| `builder` | `read`, `run`, `write`          | Agenten, Vorlagen und Anbieter erstellen und bearbeiten                                 |
| `admin`   | `read`, `run`, `write`, `admin` | Mitglieder, Schlüssel und Workspace-Einstellungen verwalten und Audit-Ereignisse prüfen |

Rollenzuweisungen auf Organisationsebene gelten in allen Workspaces der Organisation. Die Berechtigungen aus beiden Ebenen ergänzen sich.

Vergeben Sie `run` nur an Personen oder Anwendungen, denen Sie die Freigabe ausstehender Tool-Aufrufe in den Läufen anderer Nutzer im selben Workspace anvertrauen. Ein `runner` kann auch ohne `write` die Erstellung eines Agenten freigeben. Prüfen Sie vor der Freigabe das Tool und seine Argumente. Die Freigabe gilt nur für diesen Aufruf. Der fortgesetzte Lauf erfasst die freigebende Identität in `resumed_by_id` und läuft unter der ursprünglichen Identität (`principal_id`). Jede Aktion muss sowohl bei der Annahme des Laufs als auch aktuell für diese Identität erlaubt sein.

## Einladungen, Mitglieder und Rollenzuweisungen

### Einladungen

Lade neue Nutzer unter **Invitations** ein (`POST /api/v1/workspaces/{workspace_id}/invitations` oder der entsprechende Organisationsendpunkt mit `{email, role}`; eine Anmeldesitzung ist erforderlich). Wenn [SMTP eingerichtet ist](configuration.md#identity-and-mail), verschickt Service den Link per E-Mail. Andernfalls gibt Service eine einmalig nutzbare `invitation_url` zurück.

### Mitglieder und Rollenzuweisungen

Rufe die Mitglieder mit `GET /api/v1/organizations/{organization_id}/members` ab. Verwalte die Zugriffsrechte bestehender Identitäten mit `POST` / `PATCH` / `DELETE` an `/api/v1/workspaces/{workspace_id}/grants` (oder `/api/v1/organizations/{organization_id}/grants`) mit `{principal_id, role}`.

## API-Schlüssel

Erstelle persönliche Schlüssel unter **API keys** (`POST /api/v1/users/me/keys` mit `{name, workspace_id, expires_at?}`; eine Anmeldesitzung ist erforderlich). Kopiere das zurückgegebene `secret` bei der Erstellung und sende es als `Authorization: Bearer $A13N_API_KEY`:

```sh
curl "${A13N_SERVICE_URL%/}/api/v1/workspaces/$WORKSPACE_ID" -H "Authorization: Bearer $A13N_API_KEY"
```

Widerrufe Schlüssel mit `DELETE /api/v1/users/me/keys/{key_id}` (oder als Workspace-Admin über `/api/v1/workspaces/{workspace_id}/keys`) und `If-Match`.

## Dienstkonten

Lege für Anwendungen unter **Workspace settings → Service accounts** separate Dienstkonten pro Workspace an (`POST /api/v1/workspaces/{workspace_id}/service-accounts` mit `{"name": "Support app", "role": "runner"}`). Erstelle anschließend die Schlüssel mit `POST …/service-accounts/{account_id}/keys`. Deaktiviere ein Konto mit `PATCH {"status": "disabled"}` oder lege es mit `DELETE` (und `If-Match`) still.

## Anmeldung, Sitzungen und OIDC-SSO

- **Anmeldesitzungen:** Bei Browseranfragen mit Cookie-Authentifizierung (`/api/v1/auth/login`, `/session`, `/logout`) muss `X-CSRF-Token` bei zustandsändernden Aufrufen mitgesendet werden. Unter **Personal settings** verwalten Nutzer ihre aktiven Sitzungen, ihr Passwort und ihre E-Mail-Adresse und können das eigene Konto deaktivieren (`POST /api/v1/users/me/disable`). Organisationsadministratoren können unter **Members** Links zum Zurücksetzen von Passwörtern erstellen.
- **OIDC-SSO (`[auth.oidc]` / `A13N_AUTH__OIDC`):** Registriere die Callback-URL `{server.public_url}/api/v1/auth/oidc/{provider_id}/callback` bei deinem Identitätsanbieter (IdP). Der Ablauf nutzt Discovery, PKCE S256, `RS256`/`ES256` und `openid profile email`. Konfiguriere `defaults` und bei Bedarf Claim-basierte `role_rules`. `A13N_AUTH__OIDC` ersetzt die gesamte Tabelle `[auth.oidc]`:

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

- **Abmeldung beim IdP:** Gibt der Anbieter einen `end_session_endpoint` an, leitet Console den Browser nach dem Beenden der Service-Sitzung dorthin weiter. Registriere `{server.public_url}/login` als zulässige Weiterleitungs-URI nach der Abmeldung. Service sendet die Client-ID ohne ID-Token-Hinweis. Prüfe, ob dein IdP diesen Ablauf unterstützt.
- **Vom IdP ausgelöste Abmeldung:** Wenn dein IdP Back-Channel Logout unterstützt, registriere `{server.public_url}/api/v1/auth/oidc/{provider_id}/backchannel-logout` für denselben OIDC-Client. Aktiviere Sitzungs-IDs beim IdP, wenn er das anbietet und du Geräte einzeln abmelden willst. Sitzungen ohne Sitzungs-ID lassen sich weiterhin über Benachrichtigungen für das jeweilige Subject widerrufen. API-Schlüssel und Zeitpläne behalten ihre eigene Gültigkeit.
- **Mitgelieferte Anmeldesymbole (`brand`):** Console erkennt gängige Issuer-URLs (Google, Microsoft Entra, Authentik, Keycloak) oder vollständige Markennamen als einzelne Bestandteile der Anbieter-ID oder des Anzeigenamens. Mit `brand` legst du das Symbol explizit fest (`google`, `microsoft`, `okta`, `auth0`, `github`, `gitlab`, `cloudflare`, `authentik`, `keycloak`, `authelia`, `zitadel` oder `generic` für das Standardschild).
- **Angezeigte E-Mail-Adresse (`require_email_verified`):** Wenn `email_verified` den booleschen Wert `true` hat, speichert Service `email` aus dem ID-Token ausschließlich als Metadatum für die Anzeige (`oidc_email`). Standardmäßig gilt `require_email_verified = true`. Die angezeigte E-Mail-Adresse wird weder zum Verknüpfen von Konten noch zum Gewähren von Zugriff verwendet. Bei Anbietern, die `email_verified` weglassen (Workforce-Mandanten von Microsoft Entra ID) oder standardmäßig auf `False` setzen (Authentik), setze `require_email_verified = false` in `[auth.oidc.providers.<id>]` **nur**, wenn Nutzer keine beliebigen unverifizierten Adressen hinterlegen können.
- **Anmeldung nur über OIDC:** Weise einem OIDC-Konto manuell die Organisationsrolle `admin` zu und prüfe die Anmeldung. Setze dann `A13N_AUTH__PASSWORD_ENABLED=false` auf den API-Replikaten. Behalte das bei der Ersteinrichtung angelegte Administratorkonto mit Passwort für die Wiederherstellung im Notfall. Alternativ kannst du es mit `a13n-service user disable --email <bootstrap-email>` deaktivieren. Lösche keine Zeilen direkt aus `principals` in PostgreSQL. OIDC-Sitzungen laufen nach `auth.oidc.session_seconds` ab (Standard: 12 Stunden).

## Benutzerkonten im Betrieb verwalten

Im Betrieb kannst du über die CLI jedes Benutzerkonto sperren oder wieder freigeben (verwende `--principal-id usr_...` für OIDC-Konten). Ist die Wiederherstellung per E-Mail nicht verfügbar, kannst du das Passwort eines aktiven Kontos mit lokalem Passwort direkt zurücksetzen:

```sh
a13n-service --config service.toml user disable --email person@example.com
a13n-service --config service.toml user enable --email person@example.com
a13n-service --config service.toml user reset-password --email person@example.com
```

`user reset-password` fragt das neue Passwort interaktiv ab oder liest es mit `--password-stdin` von der Standardeingabe. Der Befehl widerruft bestehende Anmeldesitzungen und noch gültige Wiederherstellungslinks. Er funktioniert nur für aktive Konten mit lokalem Passwort.

## Audit-Protokoll

Unveränderliche Zugriffs- und Sicherheitsereignisse (`actor_id`, `action`, `outcome`) findest du unter **Organization settings → Audit** (`/api/v1/organizations/{organization_id}/audit-events`), **Workspace settings → Audit** (`/api/v1/workspaces/{workspace_id}/audit-events`) oder über `GET /api/v1/users/me/audit-events`.
