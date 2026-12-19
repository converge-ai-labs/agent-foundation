---
title: Identité et accès
description: Gérez les organisations, les espaces de travail, les invitations, les comptes de service, le SSO OIDC, les rôles RBAC (runner, builder, admin) et les clés API dans un déploiement multilocataire.
---

Service authentifie les **identités** (comptes utilisateur et comptes de service utilisés par des systèmes automatisés) via des sessions de connexion dans le navigateur ou des clés API propres à un espace de travail. Pour chaque requête, Service vérifie les **habilitations** dont l’identité dispose à ce moment dans l’organisation et l’espace de travail.

## Organisations et espaces de travail

- **Organisation :** périmètre d’isolation de premier niveau, créé à [l’initialisation](get-started.md#register-your-administrator-account). Il regroupe les membres et les espaces de travail.
- **Espace de travail :** contient les agents, les fils, les environnements, les fournisseurs, les connexions et les clés API. Créez des espaces dans **Organization settings → Workspaces** (`POST /api/v1/organizations/{organization_id}/workspaces`) et archivez ceux qui ne servent plus via `POST /api/v1/workspaces/{workspace_id}/archive`. Dans une session de connexion, sélectionnez l’espace de travail via `X-Workspace-ID`. Les clés API sont déjà associées à un espace de travail.

## Rôles

| Rôle      | Actions autorisées              | Usage courant                                                                 |
| --------- | ------------------------------- | ----------------------------------------------------------------------------- |
| `viewer`  | `read`                          | Consulter les agents, les conversations et les résultats                      |
| `runner`  | `read`, `run`                   | Exécuter des agents, gérer les fils et utiliser les environnements            |
| `builder` | `read`, `run`, `write`          | Créer et modifier des agents, des modèles d’environnement et des fournisseurs |
| `admin`   | `read`, `run`, `write`, `admin` | Gérer les membres, les clés, les paramètres de l’espace de travail et l’audit |

Les habilitations attribuées au niveau de l’organisation s’appliquent à tous ses espaces de travail et se cumulent avec les habilitations propres à chaque espace.

Réservez `run` aux personnes et applications auxquelles vous faites confiance pour approuver les appels d’outils en attente dans les exécutions d’autres utilisateurs du même espace de travail. Un `runner` sans `write` peut approuver une demande de création d’agent. Vérifiez l’outil et ses arguments avant de donner votre accord. L’approbation vaut uniquement pour cet appel. À la reprise, l’exécution enregistre l’identité qui a donné son accord dans `resumed_by_id` et conserve l’identité d’origine (`principal_id`). Chaque action doit être autorisée à la fois par les droits enregistrés lors de l’acceptation de l’exécution et par les droits actuels de cette identité.

## Invitations, membres et habilitations

### Invitations

Invitez de nouveaux utilisateurs dans **Invitations** (`POST /api/v1/workspaces/{workspace_id}/invitations` ou l’équivalent pour l’organisation, avec `{email, role}` ; une session de connexion est requise). Si [SMTP est configuré](configuration.md#identity-and-mail), Service envoie le lien par e-mail ; sinon, il renvoie une URL à usage unique dans `invitation_url`.

### Membres et habilitations

Pour gérer l’accès des identités existantes, consultez `GET /api/v1/organizations/{organization_id}/members` et utilisez `POST` / `PATCH` / `DELETE` sur `/api/v1/workspaces/{workspace_id}/grants` (ou `/api/v1/organizations/{organization_id}/grants`) avec `{principal_id, role}`.

## Clés API

Créez des clés personnelles dans **API keys** (`POST /api/v1/users/me/keys` avec `{name, workspace_id, expires_at?}` ; une session de connexion est requise). Copiez la valeur de `secret` à sa création, car elle ne s’affiche qu’une fois, puis envoyez-la dans `Authorization: Bearer $A13N_API_KEY` :

```sh
curl "${A13N_SERVICE_URL%/}/api/v1/workspaces/$WORKSPACE_ID" -H "Authorization: Bearer $A13N_API_KEY"
```

Révoquez une clé via `DELETE /api/v1/users/me/keys/{key_id}` (ou `/api/v1/workspaces/{workspace_id}/keys` en tant qu’administrateur de l’espace) avec `If-Match`.

## Comptes de service

Créez un compte de service dédié à chaque application dans son espace de travail, sous **Workspace settings → Service accounts** (`POST /api/v1/workspaces/{workspace_id}/service-accounts` avec `{"name": "Support app", "role": "runner"}`). Créez ensuite ses clés via `POST …/service-accounts/{account_id}/keys`. Pour suspendre le compte, utilisez `PATCH {"status": "disabled"}` ; pour le retirer, utilisez `DELETE` avec `If-Match`.

## Connexion, sessions et SSO OIDC

- **Sessions de connexion :** les requêtes du navigateur authentifiées par cookie (`/api/v1/auth/login`, `/session`, `/logout`) exigent `X-CSRF-Token` si elles modifient l’état. Dans **Personal settings**, les utilisateurs peuvent gérer leurs sessions actives, leur mot de passe et leur adresse e-mail, ou désactiver leur compte (`POST /api/v1/users/me/disable`). Les administrateurs de l’organisation peuvent créer des liens de réinitialisation de mot de passe depuis **Members**.
- **SSO OIDC (`[auth.oidc]` / `A13N_AUTH__OIDC`) :** enregistrez l’URL de rappel `{server.public_url}/api/v1/auth/oidc/{provider_id}/callback` auprès de votre fournisseur d’identité (IdP : Discovery, PKCE S256, `RS256`/`ES256`, `openid profile email`). Configurez `defaults` et, si nécessaire, des règles d’attribution de rôles `role_rules` fondées sur les claims (`A13N_AUTH__OIDC` remplace toute la table `[auth.oidc]`) :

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

- **Déconnexion auprès de l’IdP :** si le fournisseur publie `end_session_endpoint`, Console y redirige le navigateur après avoir fermé la session Service. Enregistrez `{server.public_url}/login` parmi les URI de redirection autorisées après déconnexion. Service envoie l’ID client sans indication du jeton d’identité ; vérifiez que votre IdP prend en charge ce flux.
- **Déconnexion à l’initiative de l’IdP :** si votre IdP prend en charge Back-Channel Logout, enregistrez `{server.public_url}/api/v1/auth/oidc/{provider_id}/backchannel-logout` pour le même client OIDC. Pour déconnecter les appareils séparément, activez les identifiants de session côté IdP si l’option existe. Les notifications ciblant le sujet peuvent aussi révoquer les sessions créées sans identifiant de session. Les clés API et les planifications conservent leur propre validité.
- **Icônes de connexion intégrées (`brand`) :** Console reconnaît automatiquement les URL d’émetteurs courants (Google, Microsoft Entra, Authentik, Keycloak) et les noms de marque qui figurent sous forme de mots entiers dans l’identifiant ou le libellé du fournisseur. Pour choisir explicitement une icône, renseignez `brand` (`google`, `microsoft`, `okta`, `auth0`, `github`, `gitlab`, `cloudflare`, `authentik`, `keycloak`, `authelia`, `zitadel` ou `generic` pour le bouclier par défaut).
- **Adresse e-mail affichée (`require_email_verified`) :** lorsque `email_verified` vaut le booléen `true`, Service enregistre l’adresse `email` du jeton d’identité comme métadonnée d’affichage (`oidc_email`). Par défaut, `require_email_verified = true`. L’adresse affichée ne sert ni à lier des comptes ni à accorder des droits. Si le fournisseur omet `email_verified` (organisations Microsoft Entra ID pour les collaborateurs) ou lui donne par défaut la valeur `False` (Authentik), ne définissez `require_email_verified = false` dans `[auth.oidc.providers.<id>]` **que** si les utilisateurs ne peuvent pas saisir d’adresse arbitraire non vérifiée.
- **Connexion OIDC uniquement :** après avoir attribué manuellement le rôle d’organisation `admin` à un compte OIDC et vérifié sa connexion, définissez `A13N_AUTH__PASSWORD_ENABLED=false` sur les répliques de l’API. Conservez le compte administrateur initial à mot de passe pour la récupération d’urgence, ou désactivez-le avec `a13n-service user disable --email <bootstrap-email>`. Ne supprimez jamais directement de lignes dans la table PostgreSQL `principals`. Les sessions OIDC expirent après la durée `auth.oidc.session_seconds` (12 heures par défaut).

## Gestion des comptes par les opérateurs

Depuis la CLI, vous pouvez suspendre ou réactiver n’importe quel compte utilisateur (avec `--principal-id usr_...` pour les comptes OIDC). Si la récupération par e-mail est indisponible, vous pouvez réinitialiser directement le mot de passe local d’un compte actif :

```sh
a13n-service --config service.toml user disable --email person@example.com
a13n-service --config service.toml user enable --email person@example.com
a13n-service --config service.toml user reset-password --email person@example.com
```

`user reset-password` demande le nouveau mot de passe en mode interactif (ou le lit depuis l’entrée standard avec `--password-stdin`), révoque les sessions de connexion existantes et les liens de récupération encore valides, et refuse les comptes désactivés ou accessibles uniquement via OIDC.

## Audit

Consultez les événements immuables d’accès et de sécurité (`actor_id`, `action`, `outcome`) dans **Organization settings → Audit** (`/api/v1/organizations/{organization_id}/audit-events`), dans **Workspace settings → Audit** (`/api/v1/workspaces/{workspace_id}/audit-events`) ou via `GET /api/v1/users/me/audit-events`.
