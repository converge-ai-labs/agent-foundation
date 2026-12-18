---
title: Conversations en mode Live
description: Lancez des conversations audio et texte bidirectionnelles en temps réel dans Harness, exécutez et approuvez des outils en direct, puis reprenez à partir d’un état portable.
---

En mode Live, une session bidirectionnelle reste ouverte pendant que l’utilisateur parle, que le modèle répond et que les outils s’exécutent. Votre application gère la capture et la lecture audio sur l’appareil. Harness fournit les outils, permissions, éléments de contexte, plugins et l’état portable de l’Agent.

| Intégration                                                           | API                        | Rôle de l’application                                          |
| --------------------------------------------------------------------- | -------------------------- | -------------------------------------------------------------- |
| Permettre à un modèle temps réel natif d’appeler les outils Harness   | `ExecutableAgent.live()`   | Fournir le modèle, l’entrée audio ou texte et le lecteur audio |
| Relier la voix sur abonnement aux tâches de l’Agent gérées par l’hôte | `CodexLiveModel.connect()` | Fournir le pair WebRTC et autoriser les tâches déléguées       |

Pour utiliser une interface de capture micro déjà intégrée au navigateur, consultez le [mode Live de Harness UI](../a13n-harness-ui/live-mode.md).

## Ouvrir une exécution Live

Commencez par un échange textuel pour vérifier le cycle de vie de la connexion et l’export de l’état avant de brancher les périphériques audio. Définissez `OPENAI_API_KEY` et `OPENAI_REALTIME_MODEL`, enregistrez `live_demo.py`, puis lancez `uv run --locked python live_demo.py` :

```python
import asyncio
import os

from a13n_harness import (
    AgentDefinition, AgentSpec, HarnessBuilder, HarnessEvent,
    HarnessRunResultEvent, HarnessState,
)
from pydantic_ai.messages import PartEndEvent, RealtimeTurnCompleteEvent, SpeechPart
from pydantic_ai.realtime.openai import OpenAIRealtimeModel


async def exchange(agent, model, prompt, previous_state=None):
    async with asyncio.timeout(60), agent.live(
        model=model, previous_state=previous_state,
    ) as live:
        await live.send(prompt, respond=True)
        async for item in live:
            if isinstance(item, HarnessEvent):
                event = item.event
                if isinstance(event, PartEndEvent) and isinstance(event.part, SpeechPart):
                    print(event.part.transcript or "")
                if isinstance(event, RealtimeTurnCompleteEvent):
                    await live.close()
            elif isinstance(item, HarnessRunResultEvent):
                assert item.result.status == "completed", item.result.failure
                assert item.result.output is None
        return await live.export_state()


async def main():
    agent = HarnessBuilder().build(
        AgentDefinition(output_type=str, agent=AgentSpec(instructions="Answer briefly."))
    )
    model = OpenAIRealtimeModel(os.environ["OPENAI_REALTIME_MODEL"])
    state = await exchange(agent, model, "Say hello.")
    restored = HarnessState.model_validate_json(state.model_dump_json())
    print(restored.thread_id)


if __name__ == "__main__":
    asyncio.run(main())
```

Passez explicitement un `RealtimeModel` natif à `live()`. Chaque exécution Live reçoit de nouveaux accès au contexte et à l’environnement. Vous pouvez aussi vérifier les appels d’outils et la lecture intégrale du flux audio avec `uv run --locked python dev/harness/live_smoke.py --model YOUR_REALTIME_MODEL`.

## Envoyer l’audio et gérer les interruptions

Lancez trois tâches concurrentes pour gérer la voix dans les deux sens :

1. Fournissez à `live.send_audio(bytes_or_async_iterable)` des blocs PCM conformes au profil audio du modèle.
2. Récupérez les transcriptions, les événements d’outils et le `HarnessRunResultEvent` terminal avec `async for item in live`.
3. Alimentez votre lecteur audio avec `live.stream_audio()`. Les événements sémantiques excluent les octets audio bruts. Pour l’historique exporté, `audio_retention` vaut `"transcript_only"` par défaut et accepte aussi `"input_audio"`, `"output_audio"` et `"all"`.

Pour délimiter les tours manuellement lorsque le modèle le permet, appelez `commit_audio()`, `clear_audio()` et `create_response()`. Si l’utilisateur reprend la parole, arrêtez la lecture locale et appelez l’une des variantes suivantes :

| Appel                         | Effet                                                                                     |
| ----------------------------- | ----------------------------------------------------------------------------------------- |
| `interrupt(played_ms=...)`    | Tronque à la position réellement lue, en millisecondes                                    |
| `interrupt(played_bytes=...)` | Tronque au nombre cumulé d’octets PCM lus (un seul consommateur de `stream_audio` requis) |
| `interrupt()`                 | Annule la génération en cours sans la tronquer à une position de lecture                  |

## Outils, approbations en direct, reprise et utilisation

Les schémas des outils natifs sont annoncés à l’ouverture de la connexion. Pour faire approuver un appel sensible ou fournir un résultat d’outil externe sans fermer la connexion vocale, enregistrez `HandleDeferredToolCalls` dans les fonctionnalités de l’Agent ou dans `RunBindings`. Les appels différés se résolvent alors sur la connexion active. Harness intègre le contexte initial aux consignes de session et ajoute le contexte actualisé après les appels d’outils.

Sur les modèles qui autorisent la mise à jour des outils en direct, `load_capability` ajoute des outils différés en cours de session et son résultat contient le contexte actualisé. Les modèles dont le jeu d’outils est fixe rejettent toute fonctionnalité différée qui ajoute des outils et n’a pas été chargée à l’ouverture de la connexion.

Appelez `close()` pour terminer normalement ou `cancel()` pour abandonner. Consommez les événements jusqu’à `HarnessRunResultEvent` inclus (`result.output` vaut toujours `None`, car la parole est enregistrée dans les messages), puis sauvegardez `await live.export_state()`. Passez `previous_state=restored` à `agent.live(...)` pour poursuivre le fil sur une nouvelle connexion.

Pour lire l’utilisation attribuée à l’exécution, consultez `live.usage` ou le `UsageSnapshot` terminal. `model_usage_coverage="responses_only"` exclut les frais de transcription ou de durée propres à la session. Réservez `live.native_usage` au diagnostic brut. Le mode Live refuse `RunBindings.model_call_check` (`live_model_check_unsupported`).

## Connecter la voix Codex

Utilisez `CodexLiveModel` (`a13n_harness.models.codex_live`) quand la voix sur abonnement délègue les tâches au workflow d’agent déjà en place dans l’hôte :

1. Construisez `CodexLiveModel` avec un `OpenAICodexCredentialSource` ([Authentification des modèles](model-authentication.md)) et, facultativement, `CodexLiveVoice` (`"cove"` par défaut).
2. Créez une offre WebRTC dans votre pair média et ouvrez `async with model.connect(offer_sdp, instructions=..., on_answer=..., initial_items=...) as session:`. Appliquez `answer_sdp` dans `on_answer`, puis attendez que le pair soit connecté avant de quitter le callback.
3. Consommez `session.events()` et acheminez `SessionReady`, `Transcript(role, text, final)` et `Delegation(item_id, text, context)`.
4. Renvoyez les résultats destinés à l’utilisateur avec `await session.append_speech(text, delegation_id=...)` et les mises à jour de progression avec `await session.append_status(...)`. Gardez le raisonnement privé.
