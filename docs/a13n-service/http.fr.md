---
title: Conventions HTTP
description: En-têtes d’authentification, sélection de l’espace de travail, réexécution avec Idempotency-Key, mises à jour conditionnelles avec ETag, pagination par curseur et erreurs structurées dans l’API HTTP de Service.
---

Toutes les routes de l’API JSON de Service se trouvent sous `/api/v1` (schéma OpenAPI à `/api/v1/openapi.json`, explorateur interactif à `/api/v1/docs`). Les corps de requête rejettent les champs inconnus, les horodatages suivent la RFC 3339 et les identifiants de ressource portent un préfixe selon leur type (`ws_`, `ap_`, `sk_`, `sess_`, `thread_`, `run_` ; les modèles utilisent leur `key`).

## Authentification

Définissez `A13N_SERVICE_URL` sur l’URL de base du déploiement (par exemple `https://service.example.com`) et `A13N_API_KEY` sur une [clé API](identity.md#api-keys) d’espace de travail. Envoyez la clé comme jeton Bearer :

```sh
curl -i "${A13N_SERVICE_URL%/}/api/v1/agents" -H "Authorization: Bearer $A13N_API_KEY"
```

Les clients qui utilisent des cookies de connexion dans un navigateur (`/api/v1/auth/login`) doivent envoyer `X-CSRF-Token` pour toute requête autre que `GET`, `HEAD` ou `OPTIONS`. L’en-tête `Origin` doit correspondre à `server.public_url`. La gestion des comptes, l’émission des clés et les invitations nécessitent une session de connexion.

### Espace de travail

- **Clé API :** elle sélectionne implicitement l’espace de travail auquel elle est associée, sans en-tête supplémentaire.
- **Session de connexion :** envoyez `X-Workspace-ID: ws_...` sur les routes propres à un espace de travail (`/agents`, `/threads`, `/runs`, etc.).

## Contrôle de la concurrence

Utilisez `If-Match` lors des écritures conditionnelles pour éviter d’écraser les modifications d’un autre client :

1. Lisez la ressource avec `GET` et copiez l’en-tête de réponse `ETag`, guillemets compris.
2. Envoyez `If-Match: "<id>:<version>"` avec `PATCH`, `PUT` ou `DELETE`. Si l’en-tête est absent, l’API renvoie `428 precondition_required` ; si l’ETag est périmé, elle renvoie `412 precondition_failed`. Dans ce second cas, relisez la ressource avant de réessayer :

```sh
ETAG='"ap_example:1"'
curl -i -X PATCH "${A13N_SERVICE_URL%/}/api/v1/agents/ap_example" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "If-Match: $ETAG" \
  -d '{"description": "Answers billing questions"}'
```

Pour modifier la boîte de réception du fil ou les montages d’environnements et de mémoires, utilisez l’ETag **du fil**. L’ETag d’un modèle contient sa clé à la place de son identifiant.

Les vues des mémoires, des Memory Spaces et des politiques d’organisation des mémoires autonomes renvoient `Cache-Control: no-store`. Utilisez l’`ETag` de la réponse pour modifier la configuration. L’utilisation des fichiers et la progression du planificateur peuvent évoluer sans que l’ETag change. Relisez la vue lorsque vous avez besoin de ces valeurs.

## Requêtes idempotentes

Envoyez une clé `Idempotency-Key` unique (1 à 512 caractères ASCII visibles) pour chaque `POST` vers `/threads`, `/threads/{id}/inbox`, `/runs/{id}/fork`, `/runs/{id}/resume`, `/schedules`, `/schedules/{id}/dispatch`, `/finding-analyses` et `/uploads`. Conservez la clé et le corps exacts pour réessayer sans risque si la réponse est perdue. L’API renvoie `200` si la requête est rejouée, ou `409` `idempotency_key_reused` si la même clé est réutilisée avec un corps différent.

## Pagination, flux et erreurs

- **Pagination par curseur :** transmettez `limit` (`1` à `100`, `50` par défaut) et suivez `next_cursor` en conservant les mêmes filtres de requête jusqu’à ce que `next_cursor` vaille `null`.
- **Flux SSE :** abonnez-vous à `GET /api/v1/sessions/{session_id}/stream` ([suivre un flux](stream-and-read-results.md#follow-a-session-stream)) ou [lisez les résultats de l’API par fragments de taille limitée](reading-api.md).
- **Erreurs :** adaptez votre traitement à la valeur de `error.code` (`invalid_argument` 400, `unauthenticated` 401, `forbidden` 403, `not_found` 404, `already_exists` / `conflict` 409, `precondition_failed` 412, `payload_too_large` 413, `disabled` 422, `precondition_required` 428, `rate_limited` 429 avec `Retry-After`, `internal` 500, `unavailable` 503) et conservez `X-Request-Id` (`error.request_id`) pour le diagnostic.
