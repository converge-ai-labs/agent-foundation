---
title: Agents, fils et exécutions
description: Épinglez une révision d’agent, envoyez des messages idempotents, soumettez les approbations en lot et guidez les exécutions actives via l’API de Service.
---

Tous les endpoints d’exécution se trouvent sous `/api/v1` et utilisent une [clé API d’espace de travail](http.md#authentication) : `read` pour consulter, `run` pour lancer, guider ou arrêter une exécution, `write` pour modifier les agents. Pour un script shell prêt à l’emploi, commencez par [Connecter votre application](connect-application.md#direct-http-integration).

- **Révision d’agent :** configuration immuable et versionnée (`ap_...` + numéro de révision).
- **Session et fil :** un fil contient l’historique d’une conversation ; une session regroupe les fils liés, notamment les bifurcations et les fils enfants asynchrones.
- **Exécution :** une étape de traitement de la boîte de réception d’un fil que Service a acceptée.

## Agents

Créez un agent dans Console (**Agents → Create manually**) ou appelez `POST /api/v1/agents` en utilisant la clé d’un modèle enregistré, obtenue avec `GET /api/v1/models` :

```json
{
  "name": "Support",
  "config": {
    "model": "your-model-key",
    "instructions": "Answer product questions precisely."
  }
}
```

Les modifications (`POST /api/v1/agents/{agent_id}/revisions` avec `{config, note?, make_default?}` et `If-Match`) publient une nouvelle révision numérotée. Si vous n’épinglez pas de révision, l’exécution utilise celle qui est définie par défaut au moment du lancement ; les exécutions déjà actives conservent la révision qui leur a été attribuée. Validez les brouillons avec `POST /api/v1/agents/validate`.

<span id="set-approvals-and-automatic-review"></span> <span id="configuration-fields"></span> <span id="context-compaction"></span> <span id="tool-permissions"></span> <span id="client-tools-and-questions"></span> <span id="subagents"></span>

- [Configurer un agent](agent-configuration.md)

## Démarrer une conversation

Appelez `POST /api/v1/threads` avec un en-tête `Idempotency-Key` unique pour créer un fil, sa première entrée de boîte de réception et, si vous omettez `session_id`, une session. Conservez `{thread.id, thread.session_id, entry.id}` de l’accusé de réception et suivez `entry.assigned_run_id` ([lire ou recevoir les résultats en flux](stream-and-read-results.md#results)).

Pour rechercher des conversations passées, utilisez `?text_query=...` sur `/sessions`, `/threads` ou `/runs`.

## Démarrer une conversation en temps réel depuis une application

Utilisez [l’API Realtime (alpha)](realtime.md) sur une réplique `control` ou `all`. Sélectionnez un modèle principal temps réel, demandez un ticket à usage unique depuis votre backend, puis remettez-le au client pour qu’il se connecte. Après `ready`, le client peut envoyer du texte, de l’audio ou des images selon le transport et les types d’entrée pris en charge par le modèle sélectionné. Lorsque le fil est inactif, un nouvel appel peut reprendre la conversation à partir de l’historique enregistré.

## Envoyer un message

Envoyez les messages suivants à `POST /api/v1/threads/{thread_id}/inbox` avec `agent_id`, `input`, éventuellement `delivery` et une nouvelle valeur de `Idempotency-Key` :

- **`delivery: "steer"` (par défaut) :** le message rejoint une exécution active compatible. Si l’agent, la révision ou les options sont incompatibles, l’API renvoie HTTP 409 avec `reason: "steer_incompatible"`. Utilisez `next_run` pour lancer une exécution distincte. Si le fil est inactif, un message de guidage peut démarrer une exécution.
- **`delivery: "next_run"` :** le message reste dans la boîte de réception jusqu’à la fin de l’exécution en cours, puis lance une exécution distincte.

Sur une entrée en attente, `blocked_by_run_id` identifie l’exécution qui attend une réponse ou qui a mis le fil en pause. Pour modifier les entrées `pending` mises en file d’attente, utilisez l’`If-Match` du fil avec `PATCH` / `DELETE /api/v1/threads/{thread_id}/inbox/{entry_id}` et `PUT .../inbox/order`. Pour fixer un plafond de requêtes ou remplacer un paramètre le temps d’une exécution, utilisez `options` :

```json
{
  "options": {
    "max_usage": { "requests": 40 },
    "overrides": { "instructions": "Answer in German." }
  }
}
```

<span id="caller-headers"></span> <span id="command-environment-variables"></span> <span id="retained-tool-executions"></span>

Consultez les [options d’exécution avancées](execution-options.md) pour importer un historique, configurer les en-têtes de l’appelant et définir la politique d’exécution.

### Pièces jointes

Ajoutez de 1 à 32 éléments : `text`, [fichier enregistré dans l’espace de travail (`asset`)](files-and-webhooks.md#assets), URL HTTP(S) ou JSON :

```json
{"content": [{"type": "text", "text": "Summarize this report."}, {"type": "asset", "asset_id": "ast_..."}]}
```

Service transmet les médias au format natif si le modèle déclare les prendre en charge, insère directement le texte jusqu’à 64 Kio ou écrit les fichiers dans `/workspace/.a13n/attachments/` lorsqu’un environnement `workspace` est monté.

## Mises en attente, approbations et questions

Une exécution qui nécessite une approbation humaine (`pending.approvals`), un résultat d’outil côté client ou une réponse à `ask_user_question` (`pending.calls`) se termine à l’état `waiting`.

```mermaid
sequenceDiagram
    participant App as Votre application
    participant Service
    App->>Service: POST /threads ou /inbox
    Service-->>App: Exécution 1 à l’état waiting (pending.approvals et pending.calls)
    App->>Service: POST /runs/{run_1}/resume (lot complet)
    Service-->>App: Résultat de l’exécution suivante (2)
```

### Reprendre une exécution en attente

Envoyez à `POST /api/v1/runs/{run_id}/resume` **les deux champs** `approvals` et `calls` en couvrant tous les identifiants en attente, avec une nouvelle valeur de `Idempotency-Key` et, si nécessaire, une entrée supplémentaire `input`. Service crée l’exécution suivante ; l’exécution d’origine reste à l’état final `waiting` :

```json
{
  "approvals": {"call_delete": {"action": "deny", "reason": "Keep the file"}},
  "calls": {
    "call_question": {
      "status": "returned",
      "value": {"answers": {"Which color?": "blue"}}
    }
  }
}
```

Une décision d’approbation prend la forme `{"action": "approve"}` ou `{"action": "deny", "reason": "..."}`. Un résultat d’appel prend la forme `{"status": "returned", "value": ...}` ou `{"status": "failed", "message": "..."}`.

<span id="interrupt-fork-and-archive"></span>

## Annuler une exécution, bifurquer ou archiver un fil

| Objectif                                               | Endpoint                                                            |
| ------------------------------------------------------ | ------------------------------------------------------------------- |
| Arrêter une exécution active ou en file d’attente      | `POST /api/v1/runs/{run_id}/cancel`                                 |
| Créer un nouveau fil à partir d’une exécution terminée | `POST /api/v1/runs/{run_id}/fork` (`fresh_environments` facultatif) |
| Fermer définitivement un fil                           | `POST /api/v1/threads/{thread_id}/archive` (`If-Match` obligatoire) |

<span id="follow-a-session-stream"></span> <span id="traces"></span> <span id="find-and-improve-execution-issues"></span> <span id="configure-plugins-in-console"></span>

- [Recevoir et lire les résultats](stream-and-read-results.md)
- [Inspecter les exécutions et améliorer les agents](inspect-runs.md)
