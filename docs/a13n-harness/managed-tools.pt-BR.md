---
title: Ferramentas gerenciadas
description: Atribua IDs estáveis, limites de saída e permissões configuráveis a ferramentas Pydantic AI no Harness.
---

Use `HarnessTool` quando uma ferramenta precisar de um identificador estável para as permissões e de um limite de saída próprio. Configure o acesso com `ToolPermissionsCapability`, que também se aplica a ferramentas nativas comuns e a ferramentas MCP locais.

## Crie e autorize uma `HarnessTool`

Atribua um `tool_id` estável a cada ferramenta. Use esse ID nas regras de permissão para que a política continue valendo se o agrupamento alterar o nome visível da ferramenta.

```python
from a13n_harness.tools import (
    HarnessTool,
    HarnessToolMetadata,
    ToolOutputPolicy,
    ToolPermissions,
    ToolPermissionsCapability,
)
from pydantic_ai.capabilities import Capability


def read_record(record_id: int) -> dict[str, int]:
    return {"record_id": record_id}


tool = HarnessTool(
    read_record,
    harness_metadata=HarnessToolMetadata(
        tool_id="records.read",
        output_policy=ToolOutputPolicy(max_inline_bytes=4096, max_output_bytes=16384),
    ),
)
permissions = ToolPermissionsCapability(ToolPermissions(rules={"records.read": "allow"}))
capabilities = (Capability(tools=[tool], id="records"), permissions)
```

Passe `capabilities` a `HarnessBuilder.build()`. O esquema nativo de parâmetros da ferramenta continua responsável pela validação. O Harness verifica se os argumentos gerenciados cabem em 64 KiB de JSON com valores finitos e então despacha os valores tipados. Se uma chamada gerenciada atingir o timeout, o desfecho fica indeterminado. Consulte o destino ou o comprovante do provedor antes de tentar novamente.

## Escolha as permissões das ferramentas

Adicione `ToolPermissionsCapability` no construtor e faça a correspondência por IDs estáveis (`HarnessToolMetadata.tool_id`, `tool/<toolset-id>/<name>` ou `mcp/<source-id>/<name>`):

```python
from a13n_harness.capabilities import ToolReviewConfig, ToolReviewRule, ToolRiskLevel
from a13n_harness.tools import ToolPermissions, ToolPermissionsCapability

permissions = ToolPermissionsCapability(
    ToolPermissions(
        default="inherit",
        rules={
            "environment.shell_exec": "review",
            "filesystem.remove": "ask",
            "tool/reporting/*": "review",
            "mcp/untrusted-source/*": "deny",
        },
    ),
    review=ToolReviewConfig(
        model="review-model",
        instruction="Treat private customer data exports as high risk.",
        shell_instruction="Treat irreversible shell operations as extra-high risk.",
        risk_threshold=ToolRiskLevel.EXTRA_HIGH,
        on_flagged="deny",
        rules={
            "tool/reporting/*": ToolReviewRule(
                risk_threshold=ToolRiskLevel.HIGH, on_flagged="approval_required"
            ),
        },
    ),
)
```

| Modo      | Resultado                                                                                  |
| --------- | ------------------------------------------------------------------------------------------ |
| `inherit` | Mantém o padrão declarado pela ferramenta e a configuração nativa `requires_approval`      |
| `allow`   | Executa sem pedir permissão nem revisar o risco                                            |
| `deny`    | Rejeita antes do despacho (`ToolFailed` com `error.code` no JSON)                          |
| `ask`     | Suspende a execução com uma solicitação de aprovação adiada (`deferred.approvals`)         |
| `review`  | Classifica o risco (`low`..`extra_high`) com um modelo revisor ou `review()` personalizado |

## Trate aprovações e limite a saída

- **Aprovações:** ferramentas também podem consultar `ctx.deps.tool_approval` ou lançar `ApprovalRequired`. Peça aprovação antes de escrever dados, enviar requisições com efeitos colaterais ou iniciar trabalho pago. A aprovação pode executar a função novamente. Retome um lote suspenso com `DeferredToolResume(first.deferred, first.deferred.build_results(approvals={call_id: True}))` (veja [Participação humana](human-in-the-loop.md)).
- **Limites de saída (`ToolOutputPolicy`):** escolha `overflow="spill"` (padrão: grava toda a saída com dados sensíveis ocultados em `.a13n/tmp/tool-results/` se houver uma montagem gravável), `"truncate"` ou `"fail"`.

### Execuções sem supervisão

Passe `RunBindings(unattended=True)` ou `RunBindings.embedded(unattended=True)` para executar sem intervenção humana. Antes de expor ferramentas ao modelo, ao Tool Search ou ao CodeAct, a execução oculta as que pedem entrada externa e as que têm permissão efetiva `ask` ou `deny`. As execuções filhas inline herdam esse modo. Outras ferramentas, incluindo as MCP configuradas e as nativas do provedor, seguem disponíveis sob as políticas normais. Não é necessário habilitar o modo nos metadados de cada ferramenta.

As verificações que dependem dos argumentos continuam ativas. Se uma revisão de shell ou outra verificação precisar de aprovação, a chamada falha. Solicitações inesperadas de entrada externa também falham. A execução segue sem conceder aprovação automática nem pausar à espera de resposta.
