---
title: Zustand und Fortsetzung
description: Speichere Gesprächs-Checkpoints, serialisiere HarnessState als JSON, zweige Threads ab und setze pausierte Agent-Runs nach menschlicher Freigabe fort.
---

`HarnessState` ist ein portabler Pydantic-Checkpoint mit der `thread_id` eines Threads, seinem Nachrichtenverlauf und dem Zustand jeder Capability, etwa Arbeitsnotizen, über CodeAct `store` gespeicherte Werte und die Herkunft von Sub-Agent-Runs. Zugangsdaten, aktive Sockets und Host-Richtlinien bleiben in `RunBindings`.

## Thread fortsetzen, serialisieren und abzweigen

```python title="continue_thread.py"
import os
from a13n_harness import AgentSpec, HarnessBuilder, HarnessState

executable = HarnessBuilder().build(
    AgentSpec(model=os.environ["HARNESS_MODEL"]),
    output_type=str,
)

# Turn 1 -> serialize to JSON for PostgreSQL / SQLite / disk
first = await executable.run("Remember code 8492.")
saved_json = first.state.model_dump_json()

# Turn 2 -> restore and continue the same thread_id in a new run_id
restored = HarnessState.model_validate_json(saved_json)
second = await executable.run("What code did I give you?", previous_state=restored)

# Or fork into an independent branch with a fresh thread_id
branch = restored.fork()
forked_result = await executable.run("Try an alternate approach.", previous_state=branch)
```

Rufe beim Streaming (`async with executable.stream(...) as stream:`) `await stream.export_state()` auf, um einen sicheren Zwischen-Checkpoint zu erhalten. Alternativ lies nach Abschluss der Run-Bereinigung `HarnessRunResultEvent.result.state`.

## Strukturierte Pausierung

Wenn ein Tool eine Freigabe (`ask`) oder externe bzw. menschliche Eingabe (`ask_user_question` oder Client-Tools) anfordert, schließt der Run sauber mit `result.status == "suspended"`, `result.state` und `result.deferred` (`deferred.approvals` und `deferred.calls`).

### Unterbrochene Fortsetzung eines zurückgestellten Aufrufs wiederherstellen

Speichere `result.state` und `result.deferred` zusammen. Sobald Antworten oder Freigaben vorliegen, setze die Arbeit mit `DeferredToolResume` in einem neuen Run fort. Wird eine gestreamte Fortsetzung unterbrochen, bevor der erste Modellschritt übernommen wurde, speichere den exportierten Checkpoint zusammen mit `stream.pending_deferred_input`:

```python
from a13n_harness import DeferredToolResume

answers = first.deferred.build_results(
    approvals={approval_call_id: True},
    calls={question_call_id: {"answers": {"Which scope?": "Focused"}}},
)
resumed = await executable.run(
    previous_state=first.state,
    deferred_resume=DeferredToolResume(first.deferred, answers),
)
```

## Unbeantwortete Tool-Aufrufe fortsetzen

Stürzt ein Prozess mitten in einem Tool-Batch ab und setzt du am unterbrochenen Checkpoint fort, gleicht Harness unbeantwortete Tool-Aufrufe anhand ihrer expliziten `recovery_retryable()`-Deklaration und deiner Fortsetzungsrichtlinie ab. Harness wiederholt nur als sicher deklarierte Aufrufe mit frischen Berechtigungen. Nicht idempotente Aufrufe markiert es als unterbrochen, damit das Modell zuerst den externen Zustand prüft.

## Checkpoints im Host

Für Produktions-Hosts mit mehreren Workern:

1. Sichere Checkpoint-Schreibvorgänge pro Thread mit Lease und Fencing ab, damit ein alter Worker keinen neueren Fortschritt überschreibt.
2. Speichere `result.state` atomar zusammen mit dem Zustand der Ausführungsumgebung, `MemoryCursors` und einem gegebenenfalls ausstehenden `deferred`-Umschlag. Bestätige den Abschluss erst danach gegenüber dem Client.
3. Prüfe bei einem Fehler (`result.status == "failed"`) `result.failure`. Entscheide dann, ob du `result.state` behältst oder auf den Checkpoint des vorherigen Turns zurückgehst.
