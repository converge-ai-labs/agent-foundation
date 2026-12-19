---
title: Estado e retomada
description: Salve checkpoints de conversa, serialize HarnessState em JSON, ramifique threads e retome execuções pausadas após aprovações humanas.
---

`HarnessState` é um checkpoint Pydantic portável que armazena o `thread_id`, o histórico de mensagens e o estado de cada capacidade, como notas de trabalho, valores de `store` do CodeAct e linhagens de subagentes. Mantenha credenciais, sockets ativos e políticas do Host somente em `RunBindings`.

## Continue, serialize e ramifique uma thread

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

Durante a transmissão com `async with executable.stream(...) as stream:`, chame `await stream.export_state()` para obter um checkpoint intermediário seguro. Depois da liberação dos recursos da execução, leia o `HarnessRunResultEvent.result.state` final.

## Suspensão estruturada

Quando uma ferramenta pede aprovação (`ask`) ou entrada externa ou humana (`ask_user_question` ou ferramentas do cliente), a execução encerra de forma controlada com `result.status == "suspended"`, `result.state` e `result.deferred` (`deferred.approvals` e `deferred.calls`).

### Recupere uma retomada interrompida de chamadas adiadas

Persista `result.state` e `result.deferred` juntos. Depois de reunir respostas e aprovações, retome em uma nova execução com `DeferredToolResume`. Se a retomada de um fluxo for interrompida antes de registrar a primeira etapa do modelo, associe o checkpoint exportado a `stream.pending_deferred_input`:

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

## Retome chamadas de ferramenta sem resposta

Se o processo falhar no meio de um lote de ferramentas e você retomar de um checkpoint interrompido, o Harness concilia as chamadas sem resposta com a declaração explícita `recovery_retryable()` de cada uma e com sua política de retomada. Ele repete apenas chamadas declaradas seguras, sob permissões renovadas, e marca chamadas não idempotentes como interrompidas para que o modelo verifique primeiro o estado externo.

## Checkpoints do Host

Em Hosts de produção com vários workers:

1. Proteja a gravação de checkpoints com uma concessão por thread e um token de exclusividade, para impedir que um worker desatualizado sobrescreva progresso mais recente.
2. Grave atomicamente `result.state`, o estado do ambiente, `MemoryCursors` e qualquer envelope `deferred` pendente antes de confirmar a conclusão ao cliente.
3. Em caso de falha (`result.status == "failed"`), examine `result.failure` e decida entre manter `result.state` ou usar o checkpoint do turno anterior.
