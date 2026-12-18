---
title: Live-Unterhaltungen
description: Führe bidirektionale Audio- und Textunterhaltungen in Echtzeit mit Live-Tool-Ausführung, Freigaben und portablem Fortsetzungszustand in Harness.
---

Ein Live-Run hält eine bidirektionale Session offen, während der Nutzer spricht, das Model antwortet und Tools laufen. Deine Anwendung erfasst und spielt Audio auf dem Gerät ab. Harness stellt Tools, Berechtigungen, Kontext, Plugins und portablen Zustand des Agents bereit.

| Integration                                                            | API                        | Aufgabe der Anwendung                                      |
| ---------------------------------------------------------------------- | -------------------------- | ---------------------------------------------------------- |
| Ein natives Echtzeit-Model ruft Harness-Tools auf.                     | `ExecutableAgent.live()`   | Model, Audio-/Texteingaben und Wiedergabe bereitstellen    |
| Der Sprachmodus eines Abonnements delegiert an Host-verwaltete Agents. | `CodexLiveModel.connect()` | WebRTC-Peer bereitstellen und delegierte Aufgaben annehmen |

Für eine vorhandene Browser-UI mit Mikrofon nutze den [Live-Modus in Harness UI](../a13n-harness-ui/live-mode.md).

## Live-Run öffnen

Beginne mit einem einzelnen Textaustausch. Damit prüfst du Verbindungslebenszyklus und Zustandsexport, bevor du Audiogeräte anschließt. Setze `OPENAI_API_KEY` und `OPENAI_REALTIME_MODEL`, speichere `live_demo.py` und führe `uv run --locked python live_demo.py` aus:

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

Übergib ausdrücklich ein natives `RealtimeModel` an `live()`. Jeder Live-Run bindet frische Kontext- und Environment-Handles. Mit `uv run --locked python dev/harness/live_smoke.py --model YOUR_REALTIME_MODEL` kannst du zusätzlich Tool-Aufrufe und das vollständige Auslesen der Audioausgabe prüfen.

## Audio senden und Unterbrechungen behandeln

Führe für Vollduplex-Sprache drei Aufgaben gleichzeitig aus:

1. Übergib PCM-Chunks, die zum Audioprofil des Models passen, an `live.send_audio(bytes_or_async_iterable)`.
2. Lies mit `async for item in live` die Transkripte, Tool-Ereignisse und das abschließende `HarnessRunResultEvent`.
3. Leite `live.stream_audio()` vollständig an deine Audio-Wiedergabe weiter. Rohe Sprachbytes werden aus semantischen Ereignissen entfernt. Für den exportierten Verlauf verwendet `audio_retention` standardmäßig `"transcript_only"` und unterstützt außerdem `"input_audio"`, `"output_audio"` und `"all"`.

Für manuelle Turn-Grenzen rufe, sofern unterstützt, `commit_audio()`, `clear_audio()` und `create_response()` auf. Wenn der Nutzer dazwischen spricht, stoppe die lokale Wiedergabe und rufe eine der folgenden Unterbrechungsvarianten auf:

| Aufruf                        | Bedeutung                                                                                             |
| ----------------------------- | ----------------------------------------------------------------------------------------------------- |
| `interrupt(played_ms=...)`    | An der tatsächlichen Wiedergabeposition in Millisekunden kürzen                                       |
| `interrupt(played_bytes=...)` | Anhand der bisher abgespielten PCM-Bytes kürzen (setzt einen einzigen `stream_audio`-Consumer voraus) |
| `interrupt()`                 | Aktuelle Generierung abbrechen, ohne an einer Wiedergabeposition zu kürzen                            |

## Tools, Inline-Freigaben, Fortsetzung und Nutzung

Beim Öffnen der Verbindung werden native Tool-Schemata gemeldet. Registriere `HandleDeferredToolCalls` in den Capabilities des Agents oder in `RunBindings`, wenn du sensible Aufrufe freigeben oder externe Tool-Ergebnisse liefern willst, ohne die Sprachverbindung zu schließen. Zurückgestellte Aufrufe werden so inline auf der aktiven Verbindung aufgelöst. Harness projiziert den anfänglichen Kontext in die Session-Anweisungen und hängt nach Abschluss der Tool-Aufrufe aktualisierten Kontext an.

Bei Models mit Live-Tool-Updates ergänzt `load_capability` zurückgestellte Tools mitten in der Session. Sein Ergebnis enthält weiterhin aktualisierten Kontext. Models mit festem Tool-Satz lehnen zurückgestellte Capabilities mit zusätzlichen Tools ab, wenn diese beim Öffnen der Verbindung noch nicht geladen wurden.

Rufe beim normalen Abschluss `close()` auf, oder `cancel()` zum Abbrechen. Iteriere bis einschließlich `HarnessRunResultEvent` (`result.output` ist immer `None`, da Sprache in Nachrichten vorliegt), und speichere `await live.export_state()`. Mit `previous_state=restored` in `agent.live(...)` setzt du den Thread über eine neue Verbindung fort.

Lies `live.usage` oder den abschließenden `UsageSnapshot` für die zugeordnete Abrechnung (`model_usage_coverage="responses_only"`, ohne reine Session-Gebühren für Transkription oder Dauer). Nutze `live.native_usage` nur für Rohdiagnosen. Live lehnt `RunBindings.model_call_check` mit `live_model_check_unsupported` ab.

## Codex-Sprachmodus anbinden

Verwende `CodexLiveModel` (`a13n_harness.models.codex_live`), wenn der Sprachmodus eines Abonnements Aufgaben an einen vorhandenen Agent-Workflow deines Hosts delegieren soll:

1. Erstelle `CodexLiveModel` mit einer `OpenAICodexCredentialSource` ([Model-Authentifizierung](model-authentication.md)) und optional einer `CodexLiveVoice` (Standard `"cove"`).
2. Erstelle im Medien-Peer ein WebRTC-Angebot und öffne `async with model.connect(offer_sdp, instructions=..., on_answer=..., initial_items=...) as session:`. Übernimm `answer_sdp` in `on_answer` und warte vor der Rückkehr auf die Peer-Verbindung.
3. Verarbeite `session.events()` und leite `SessionReady`, `Transcript(role, text, final)` und `Delegation(item_id, text, context)` an ihre Ziele weiter.
4. Sende sichtbare Ergebnisse mit `await session.append_speech(text, delegation_id=...)` und Fortschrittsmeldungen mit `await session.append_status(...)` zurück. Sende keine internen Reasoning-Inhalte.
