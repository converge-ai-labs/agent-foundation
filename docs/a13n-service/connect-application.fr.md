---
title: Connecter votre application
description: Intégrez des agents managés de Service à votre backend avec des clés API d’espace de travail, les SDK officiels ou l’API HTTP, et gérez l’idempotence et la reprise après approbation humaine.
---

Connectez votre backend à un agent Service déjà testé avec l’**URL de Service**, l’**identifiant de l’agent** et une **clé API** d’espace de travail disposant au moins du rôle `runner`. En production, utilisez un [compte de service](identity.md#service-accounts) et gardez les clés côté serveur.

## Configurer les identifiants

Ouvrez le menu de l’agent dans Console et cliquez sur **Connect to app**. Renseignez `A13N_SERVICE_URL` avec l’URL de base du déploiement et `A13N_AGENT` avec l’identifiant de l’agent. Créez ou sélectionnez une clé API d’espace de travail et transmettez-la à votre backend dans `A13N_API_KEY`.

Pour la voix en temps réel, utilisez [l’API Realtime (alpha)](realtime.md). Votre backend échange sa clé API d’espace de travail contre un ticket à usage unique, puis transmet ce ticket au client.

## Démarrer avec un SDK

Enregistrez l’exemple dans `call_agent.py`, puis exécutez `uv run --python 3.13 --with 'a13n==1.0.0' call_agent.py`. Pour TypeScript, Go et Rust, consultez les [guides de démarrage rapide des SDK](sdks.md#choose-a-client).

```python title="call_agent.py"
import asyncio
import os
from a13n import Client

async def main():
    async with Client() as client:
        run = await client.agents(os.environ["A13N_AGENT"]).run("Name two colors.")
        print(run.output if run.status == "completed" else run.status)

asyncio.run(main())
```

Conservez `run.thread_id` pour retrouver la conversation dans **Sessions** dans Console. Pour poursuivre la même conversation, transmettez `thread=run.thread_id` à un prochain appel à `agent.run(...)`.

## Traiter un résultat en attente

Quand `run.status == "waiting"`, inspectez `run.pending_approvals` et `run.pending_calls` en Python. Récupérez les décisions de l’utilisateur ou les résultats des outils clients. Transmettez le dictionnaire complet des réponses, indexé par `tool_call_id`, à `await client.runs(run.id).resume(answers)`, puis appelez `await successor.result()` sur l’objet renvoyé.

Avec des appels HTTP directs, envoyez les dictionnaires `approvals` et `calls` à [l’endpoint de reprise](agents-and-runs.md#resume-a-waiting-run) avec une nouvelle valeur de `Idempotency-Key`.

## Intégrer directement via HTTP

Après avoir défini les variables d’environnement ci-dessus, envoyez un message avec `curl`, `jq` et `uuidgen`. Si vous n’avez pas reçu la réponse et devez réessayer, réutilisez exactement la même clé `Idempotency-Key` et le même corps de requête.

```sh
MESSAGE_KEY=$(uuidgen)

curl --fail-with-body -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/threads" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -H "Idempotency-Key: $MESSAGE_KEY" \
  -d "{\"agent_id\":\"$A13N_AGENT\",\"input\":{\"content\":[{\"type\":\"text\",\"text\":\"Name two colors.\"}]}}" \
  > submitted.json

THREAD_ID=$(jq -r '.thread.id' submitted.json)
SESSION_ID=$(jq -r '.thread.session_id' submitted.json)
ENTRY_ID=$(jq -r '.entry.id' submitted.json)
```

Interrogez l’entrée de la boîte de réception jusqu’à ce que son état passe à `consumed`. Si elle passe à `failed` ou `withdrawn`, arrêtez les interrogations et examinez l’entrée.

```sh
curl --fail-with-body -sS "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD_ID/inbox/$ENTRY_ID" \
  -H "Authorization: Bearer $A13N_API_KEY" | jq '{status, assigned_run_id}'
```

Une fois l’entrée à l’état `consumed`, affectez la valeur de son champ `assigned_run_id` à `RUN_ID`. Interrogez régulièrement l’exécution tant que son état est `accepted` ou `running` :

```sh
curl --fail-with-body -sS "${A13N_SERVICE_URL%/}/api/v1/runs/$RUN_ID" \
  -H "Authorization: Bearer $A13N_API_KEY" | jq '{status, output, pending, failure}'
```

Envoyez les messages suivants à `POST /api/v1/threads/$THREAD_ID/inbox` avec une nouvelle clé `Idempotency-Key`. Pour suivre l’avancement en direct, abonnez-vous aux [flux SSE de session](stream-and-read-results.md#follow-a-session-stream) (`$SESSION_ID`) ou aux [webhooks](webhooks.md).

Utilisez les [événements des connecteurs](connector-events.md) intégrés pour recevoir les événements des comptes Composio et lancer directement des conversations avec un agent.
