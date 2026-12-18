---
title: Configure um agente
description: Gerencie revisões imutáveis de agentes, configure permissões de ferramentas e análise de risco por LLM, adicione subagentes, habilite a compactação de contexto e vincule plugins no Service.
---

Configure os recursos no rascunho de um agente pelo Console (ou pelo [Agent Composer](agent-composer.md)), valide e publique uma revisão numerada (`POST /api/v1/agents/{agent_id}/revisions`) e teste a revisão antes de torná-la padrão.

## Configuração do agente

<span id="configuration-fields"></span>

| Recurso                                               | Campos de `config` do agente                                                          | Guia                                                              |
| ----------------------------------------------------- | ------------------------------------------------------------------------------------- | ----------------------------------------------------------------- |
| Modelo e instruções                                   | `model`, `instructions`, `model_settings`, `model_characteristics`                    | [Modelos](models.md)                                              |
| Ferramentas e conexões                                | `toolsets`, `connection_tools`, `tool_search`                                         | [Ferramentas e conexões](tools.md)                                |
| Skills                                                | `skills: [{skill_id, revision_id}]`                                                   | [Skills](skills.md)                                               |
| Ferramentas do cliente e perguntas                    | `client_tools`, `user_questions`                                                      | [Ferramentas do cliente e perguntas](#client-tools-and-questions) |
| Delegação                                             | `subagents`                                                                           | [Subagentes](#subagents)                                          |
| Análise de risco e processamento alternativo de mídia | `reviewer`, `media_understanding`                                                     | [Compreensão de mídia](models.md#media-understanding)             |
| Contrato de saída e novas tentativas                  | `output_spec` (JSON Schema, `variants` ou `alternatives`), `retries: {tools, output}` | [Opções de execução](execution-options.md)                        |
| Ambiente padrão                                       | `default_environment_template_id` ou `default_environment_id`, `lazy_environment`     | [Ambientes](environments.md)                                      |
| Memória e compactação                                 | `memory`, `memory_mounts`, `background_compaction`                                    | [Memória](memory.md), [Compactação](#context-compaction)          |
| Plugins de runtime                                    | `plugins`                                                                             | [Configure plugins](#configure-plugins-in-console)                |

Use um [modelo em tempo real](realtime.md) como modelo principal de um agente de voz. Escolha modelos que não operam em tempo real para subagentes, `reviewer` e `media_understanding`. Para tarefas que podem prosseguir em segundo plano durante uma chamada, use subagentes `async` com modelos de texto. Se a criação dinâmica estiver habilitada, defina `subagents.dynamic.default_model` com uma chave de `allowed_models` que corresponda a um modelo que não opera em tempo real.

## Permissões de ferramentas

<span id="set-approvals-and-automatic-review"></span>

Defina `allow`, `ask`, `review`, `deny` ou `inherit` em `toolsets.<toolset>.tools.<tool>.permission` e `connection_tools[].permission`. Use `permissions` para sobrescrever a configuração de cada ferramenta:

- **`ask`:** Pausa a execução com o status `waiting` (`pending.approvals`).
- **`review`:** Avalia o risco (`low`..`extra_high`) com o modelo configurado em `reviewer` e aplica os limites da sua política para negar a chamada ou solicitar aprovação humana. Por padrão, nega `extra_high` e solicita aprovação se a análise falhar.

No JSON de configuração do agente, defina `respect_mcp_annotations: true` para usar as indicações do servidor MCP nas ferramentas com permissão `inherit`. Ferramentas marcadas com `readOnlyHint: true` executam sem aprovação. Entre as demais, as marcadas com `destructiveHint: true` solicitam aprovação. Sem nenhuma das duas indicações, a ferramenta mantém a permissão padrão da origem. O padrão da opção é `false`; permissões explícitas sempre têm prioridade.

## Ferramentas do cliente e perguntas

Declare em `client_tools` as ferramentas que a aplicação executa e defina `user_questions: true` para habilitar `ask_user_question`:

```json
{
  "user_questions": true,
  "client_tools": [{
    "name": "open_ticket",
    "description": "Open a support ticket in the customer's CRM.",
    "parameters_json_schema": {
      "type": "object",
      "properties": {"title": {"type": "string"}},
      "required": ["title"]
    }
  }]
}
```

Nos dois casos, a execução fica em espera com as chamadas em `pending.calls`. Execute a ferramenta ou responda à pergunta na sua aplicação e [retome a execução em espera](agents-and-runs.md#resume-a-waiting-run).

Defina `async_user_questions: true` para disponibilizar `ask_user_question_async`. No Console, as perguntas em aberto aparecem acima do campo de mensagem enquanto a execução prossegue. Para ferramentas da aplicação, defina `"mode": "async"` no item correspondente de `client_tools`. Envie os resultados pelo [endpoint de resposta à execução de ferramentas](execution-options.md#retained-tool-executions). Habilite cada recurso explicitamente: o modo padrão das ferramentas do cliente e a saída terminal `output.kind: "client_tool"` são bloqueantes.

## Subagentes

Vincule agentes do workspace como subagentes `async` (o padrão, que cria threads filhas na mesma sessão com as [ferramentas de delegação assíncrona](../a13n-harness/delegation-and-codeact.md#asynchronous-children)) ou `inline`. Para criar subagentes sob demanda, habilite `spawn_subagent`:

```json
{
  "subagents": {
    "mode": "async",
    "named": {
      "researcher": {
        "agent_id": "ap_...",
        "description": "Finds and summarizes sources.",
        "usage_limits": {"request_limit": 20},
        "environment": {"mode": "shared"}
      }
    },
    "dynamic": {"enabled": true}
  }
}
```

Nos vínculos assíncronos, defina `environment.mode` como `"shared"`, `"dedicated"` (com `template_id`) ou `"none"`.

## Compactação de contexto

A compactação síncrona vem habilitada por padrão, junto com a recuperação automática quando o contexto excede o limite. Em **Advanced → Context compaction**, habilite a sumarização em segundo plano sem bloquear a execução:

```json
{"background_compaction": {"enabled": true, "blocking_threshold": 0.95}}
```

## Configure plugins no Console

Em **Capabilities → Plugins → Add plugin**, selecione uma factory de plugin que o operador tenha habilitado em `plugins.keys` (`GET /api/v1/plugins`), dê um nome exclusivo à instância, ajuste as configurações e salve a revisão.

## Reutilize mídia entre ferramentas

Habilite a biblioteca privada de objetos da thread (`{"toolsets": {"object_store": {"enabled": true}}}`). Assim, capturas de tela e saídas binárias das ferramentas recebem referências `a13n-object://obj_...` (`asset_ref`, `asset_store`, `asset_list`, `asset_info`, `asset_delete`). Passe as referências diretamente às ferramentas MCP que aceitam base64 e têm o recurso habilitado (`config.object_ref_tools`) via [transporte de referências a objetos](../a13n-harness/capabilities.md#object-reference-transport). Os dados em base64 ficam fora dos tokens do modelo.
