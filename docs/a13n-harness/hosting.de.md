---
title: In einen Host einbetten
description: Baue einen mandantenfähigen Python-Host um Harness mit dauerhaft veröffentlichten Checkpoints, fortlaufenden Tool-Ausführungen, frischen Berechtigungen und Ereignisstreams.
---

Ein **Host** ist die Anwendung um Harness. Er rekonstruiert vertrauenswürdige Agent-Definitionen, stellt Zugangsdaten und Environment-Quellen pro Run über `RunBindings` bereit, streamt Ereignisse und speichert akzeptierte `HarnessState`-Checkpoints dauerhaft. [`examples/agent-app`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app) zeigt eine vollständige ausführbare Referenz.

```mermaid
sequenceDiagram
    participant Client
    participant Host
    participant Harness
    Client->>Host: Eingabe übergeben
    Host->>Harness: stream(input, previous_state, frische RunBindings)
    Harness-->>Host: HarnessEvent ..., dann HarnessRunResultEvent
    Host->>Host: Status prüfen und Zustand atomar speichern
    Host-->>Client: Gespeichertes Ergebnis bestätigen
```

## Vertrauenswürdige Definitionen rekonstruieren

Speichere deine eigene serialisierbare Konfiguration und Revision in der Datenbank. Löse Models, Capabilities, Plugins und Sub-Agents über vertrauenswürdige Python-Factories auf. Halte das resultierende Executable aus `HarnessBuilder().build(...)` im Cache, solange seine Revision unverändert bleibt. Fasse für große Tool-Kataloge Quellen mit [ToolSearch](tool-search.md#host-integration) zusammen.

## Tool-Ausführungen über mehrere Turns hinweg behalten

Halte einen `ToolExecutionRuntime` für die Lebensdauer des Host-Prozesses bereit. Wenn du CodeAct-Zustand verwendest, halte zusätzlich einen `CodeActStateOwner` pro Thread. So können unterstützte Shell- und Runner-Aufrufe über mehrere Turns hinweg im Hintergrund weiterlaufen:

```python
from a13n_harness import (
    AgentSpec,
    CodeActStateOwner,
    HarnessBuilder,
    RunBindings,
    ToolExecutionConfig,
    ToolExecutionRuntime,
)
from a13n_harness.capabilities import ToolExecutionCapability


async def run_host(model) -> None:
    runtime = ToolExecutionRuntime()
    thread_values = CodeActStateOwner()
    try:
        executable = HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=model,
            capabilities=(
                ToolExecutionCapability(
                    ToolExecutionConfig(mode="auto", foreground_wait_seconds=5.0)
                ),
            ),
        )
        result = await executable.run(
            "Start the task",
            bindings=RunBindings.embedded(tool_execution=runtime, codeact_state=thread_values),
        )
        print(result.output_or_raise())
    finally:
        await runtime.close(timeout_seconds=5.0)
        await runtime.join()
```

Gebundene Agents erhalten `tool_execution_info`, `tool_execution_result`, `tool_execution_wait` und `tool_execution_cancel`. Steuere aktive Streams mit `await stream.steer(msg)` (über die Warteschlange), `immediate=True` (strikt sofortige Übergabe) oder `immediate=True, best_effort=True`.

## Berechtigungen pro Run und Prüfungen vor dem Auslösen

Rekonstruiere für jeden Run Identität, Zugangsdaten, `RequestContext(headers={...})` und `EnvironmentSource`-Mounts in frischen `RunBindings`. `HarnessState` speichert nur den Gesprächsverlauf und serialisierbaren Capability-Zustand.

### Modellaufrufe vor dem Auslösen prüfen

Setze `RunBindings(model_call_check=...)` (`check(ModelCall)`), wenn der Host jede ausgehende Modellanfrage vor dem Auslösen zulassen oder drosseln muss. Ordne Kosten über [Nutzungsdaten](usage-and-limits.md#usage) zu.

## Ereignisse und Streaming

Verarbeite alle `HarnessEvent`-Elemente innerhalb von `async with executable.stream(...) as stream:`. Warte auf das abschließende `HarnessRunResultEvent`, das nach der Bereinigung der Run-Ressourcen eintrifft. Prüfe `result.status` und speichere den akzeptierten `HarnessState` atomar zusammen mit Environment-Zustand, ausstehenden zurückgestellten Aufrufen und Worker-Lease bzw. -Fence ([Host-Checkpointing](state-and-resume.md#host-checkpointing)).
