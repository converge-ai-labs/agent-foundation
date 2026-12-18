---
title: Referência de ferramentas internas de plataforma
description: Referência de como agentes do Service executam ferramentas de gerenciamento de plataforma sob autoridade delegada do chamador e deltas de configuração versionados.
---

Use esta referência ao configurar o [Agent Composer](agent-composer.md) ou suas próprias ferramentas de plataforma. Para conectar um cliente externo, use o [MCP de gerenciamento](mcp.md).

## Ferramentas internas de agentes

Agentes gerenciados pelo Service usam um catálogo separado de ferramentas internas de plataforma. O Host fornece sua credencial de Run para `/api/v1/platform-tools/`; chaves externas de workspace usam a conexão de gerenciamento descrita abaixo. As ferramentas internas aceitam campos diretos de tarefa e deltas versionados, retornam resultados de negócio e nunca recorrem a ferramentas de API brutas. Por exemplo, alterar o modelo de um agente envia `agent_id`, a `expected_version` observada e `model`; o Service preserva o restante da configuração. Ferramentas de agendamento montam a invocação a partir das instruções da tarefa e das escolhas de execução. Segredos de conexão permanecem em configurações confiáveis ou em fluxos de autorização. Credenciais internas de Run não podem usar o MCP de gerenciamento externo nem chamadas HTTP brutas do produto como atalho.

Para agentes salvos mais antigos, siga a [migração de ferramentas de plataforma](upgrade-notes.md#internal-platform-tools) antes de atualizar.

Em deltas de configuração de agentes, informar `base_revision_id` também exige um `make_default` explícito; omitir esse campo retorna `invalid_argument`. Versões obrigatórias ausentes falham na validação e versões desatualizadas retornam `precondition_failed`. Em caso de conflito de versão, releia a configuração atual e envie um delta recém-revisado.

Clientes externos usam o [MCP de gerenciamento](mcp.md), com envelopes HTTP e argumentos `request_body`.

## Uso, Webhooks e credenciais de ambiente

O conjunto de ferramentas `usage` expõe nove operações de consulta existentes, com acesso de leitura ao workspace e verificações de administrador para atribuição por membro. O conjunto `subscriptions` expõe três leituras e três escritas revisadas sem segredos; todas exigem permissão de administrador dentro da autoridade aceita da Run. O conjunto `egress_credentials` expõe apenas quatro leituras de metadados e aplicação. Esses conjuntos são opcionais para agentes comuns e vêm habilitados na definição atual do Composer.

As ferramentas nativas de cliente `configure_webhook` e `configure_egress_credential` do Composer pausam a Run para abrir formulários privados no Console. O usuário atual executa as escritas pelas APIs HTTP existentes; chaves e tokens nunca entram nos argumentos nem nos resultados das ferramentas. Escritas de credenciais permanecem excluídas tanto do MCP interno quanto do externo. Consulte o [Composer](agent-composer.md#configure-webhooks-and-credentials) para detalhes sobre o fluxo do usuário, conflitos de versão e semântica de aplicação assíncrona.

## Gerenciar conversas independentes

Habilite `execution_control` para liberar `create_thread`, `send_thread_message` e `interrupt_run`. Esse grupo vem desabilitado por padrão, inclusive no Composer, e suas escritas exigem revisão por padrão. Habilite `execution` para consultar progresso e resultados, e selecione a skill integrada `platform-operations` para obter orientação de fluxo de trabalho. As chamadas exigem a permissão `run` atual no workspace dentro da autoridade capturada pela Run chamadora.

```json
{
  "toolsets": {
    "execution": { "enabled": true },
    "execution_control": { "enabled": true }
  },
  "builtin_skills": ["platform-operations"]
}
```

Crie trabalho com `create_thread(agent_id="agent_...", message="Investigate the failed deployment", idempotency_key="investigation-1")`. O campo opcional `agent_revision_id` seleciona uma revisão exata. Omita `session_id` para criar uma nova sessão com `title` e `labels` opcionais; informe `session_id` para adicionar uma thread a uma sessão existente. Metadados de nova sessão não podem acompanhar um ID de sessão já existente. O campo opcional `environments` aceita as montagens iniciais padrão; caso omitido, aplicam-se os padrões de ambiente do agente selecionado.

O recibo retorna `session_id`, `thread_id`, `entry_id`, `entry_status`, `run_id` e `run_status`, confirmando o envio. Um ID de Run nulo indica que a entrada permanece na fila. Acompanhe a entrada com `get_inbox_entry`, inspecione os IDs da Run atual e da mais recente com `get_thread` e, em seguida, use `get_run` e `list_run_items` para acompanhar a execução. Leia saídas selecionadas por meio de referências de `read_content`.

| Ferramenta            | Comportamento                                                                                                                                                                      |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `create_thread`       | Cria uma thread independente e envia sua primeira mensagem de texto.                                                                                                               |
| `send_thread_message` | Recebe `thread_id`, agente/revisão, texto e uma chave de idempotência. `delivery="steer"` pode se juntar a uma Run ativa compatível; `next_run` enfileira para execução posterior. |
| `interrupt_run`       | Recebe `run_id`. Cancela trabalho aceito imediatamente ou solicita que trabalho em execução pare em um ponto seguro. Consulte a Run para confirmar o cancelamento.                 |

Preserve a chave de idempotência original e todos os argumentos ao tentar novamente uma criação ou envio de mensagem após um resultado desconhecido. Uma requisição alterada com a mesma chave retorna `idempotency_key_reused`. Uma repetição exata retorna a mesma entrada com sua atribuição e estado atuais, sujeita às permissões vigentes. A interrupção pode ser repetida; resultados concluídos, com falha ou em espera geram conflito.

Threads independentes não têm subagente pai nem entrega automática de resultados. Elas não copiam o histórico do chamador, os cabeçalhos MCP nem a identidade de bot. Use subagentes configurados para delegação pai-filho. Enviar uma mensagem não resolve uma Run em espera, e o cancelamento interrompe o avanço automático da fila até que uma ação explícita dê continuidade à thread. A interrupção não arquiva a thread nem estabelece uma pausa persistente específica de bot; o mapeamento de sessão e os controles de pausa específicos de bot continuam sob responsabilidade do bot.

## Conectar um ambiente existente

Habilite o conjunto de ferramentas `environments` para oferecer `list_connectable_environments` e `connect_environment`. Essas ferramentas usam a autoridade delegada da Run atual e não expõem credenciais. A descoberta retorna instâncias utilizáveis existentes e operações configuradas, sem iniciá-las nem verificar prontidão.

Conecte informando um ID de ambiente e um novo alias, por exemplo `connect_environment(environment_id="env_...", alias="dev")`. Isso adiciona uma montagem nomeada à Run atual. Para salvá-la também para Runs comuns posteriores, defina `persist_to_thread=true` e forneça a `expected_version` observada da Thread obtida via `get_thread`. Uma versão desatualizada ou um conflito de alias rejeita ambas as escritas. Montagens existentes e o ambiente padrão são preservados.

O novo alias fica disponível apenas na próxima requisição raiz ao modelo, após o término do lote atual de ferramentas. Não o utilize no mesmo lote, incluindo em orquestração sequencial. No turno seguinte do modelo, verifique o contexto de ambiente atual antes de chamar ferramentas de Shell, Files ou Computer com esse alias. Nenhuma mensagem adicional do usuário é necessária. A aceitação não garante prontidão remota: o primeiro uso ainda pode preparar o ambiente ou reportar um destino indisponível. As configurações de ferramentas do agente e as permissões do ambiente continuam valendo.

Leia os padrões da thread em `get_thread.environment_mounts`, retornado de forma consistente com o campo `version` da thread. Leia as montagens aceitas de uma Run por meio de `get_run` e `read_content` em `content.environment_mounts`; adições válidas apenas para a Run não aparecem nos padrões da thread. Nenhuma das duas consultas verifica a conexão ao vivo. A recuperação preserva as adições aceitas, enquanto operações em segundo plano já iniciadas mantêm seu escopo de ambiente original.

Atualize todos os Controls e Workers e aplique a migração de proteção do banco de dados antes de habilitar este conjunto de ferramentas. Workers mais antigos conseguem ler os registros de montagem, mas não conseguem aplicar adições em tempo de execução.
