---
title: Opções avançadas de execução
description: Inicialize novas threads do Service com histórico de mensagens importado, envie cabeçalhos de chamador MCP por conexão e personalize o handoff de ferramentas e o direcionamento (steering).
---

Use estas opções quando sua aplicação precisar importar histórico, enviar cabeçalhos de contexto de negócio ou controlar o handoff de ferramentas e o direcionamento (steering). Comece com uma [integração de aplicação](connect-application.md) funcional; preserve a política aceita e inspecione resultados incertos de ferramentas antes de tentar novamente.

## Escolher como uma Run pode terminar

Para um heartbeat que deve responder apenas quando houver algo a relatar, inclua isto na requisição da Run:

```json
{
  "options": {
    "overrides": {
      "output_spec": {
        "alternatives": ["text", "builtin.finish_silently"]
      }
    }
  }
}
```

Isso substitui o contrato de saída do agente apenas nesta Run. Se o modelo selecionar `finish_silently`, a Run conclui (`status: "completed"`) com `output: null` e sem resposta final no chat; sempre inspecione `status` para diferenciar uma conclusão silenciosa de `waiting` ou `failed`. Indique na entrada ou nas instruções do agente quando o modelo deve usar essa ferramenta.

Para permitir que sua aplicação forneça o valor final, adicione uma alternativa `client_tool` com `name`, `description` opcional e um parâmetro de objeto `schema`. Quando `pending.calls` exibir `terminal: true`, devolva o recibo por meio de `POST /runs/{run}/resume`, usando exatamente o `tool_call_id` como chave em `calls` e `"approvals": {}`. Um recibo `returned` conclui a execução sucessora com o respectivo `value`; um recibo `failed` marca a execução como falha. Nenhuma segunda requisição ao modelo é feita. Se o valor retornado exceder o limite configurado de saída da Run, a retomada retorna `413 payload_too_large`; tente novamente na mesma Run em espera com um valor menor. Envie qualquer texto de acompanhamento como uma mensagem separada.

## Acesso à rede privada

Para uma execução, defina `options.configuration.private_network_access` como `deny` ou `allow_local`. Se o campo for omitido ou for `null`, o Service usa a configuração da sessão, a configuração efetiva do agente e o [padrão da implantação](configuration.md#outbound-requests), nessa ordem. `providers.private_network_access` é o limite do operador: `deny` impede que novas execuções habilitem o acesso.

Este trecho limita a execução a `vllm.internal` e mantém a política de rede herdada. Acrescente `"private_network_access": "deny"` em `configuration` para exigir destinos públicos. Se uma mensagem de direcionamento incluir configuração, as regras de host e as extensões devem corresponder às da execução ativa. Se a política de rede for omitida, permanece o valor da execução ativa.

```json
{"options": {"configuration": {"allowed_hosts": ["vllm.internal"]}}}
```

## Importar contexto de conversa

Para continuar uma conversa externa, envie o histórico concluído junto com a nova mensagem em `POST /threads`. Substitua o placeholder do agente:

```json
{
  "agent_id": "ap_...",
  "message_history": [
    {"kind": "request", "parts": [{"part_kind": "user-prompt", "content": "We are planning a trip to Kyoto."}]},
    {"kind": "response", "parts": [{"part_kind": "text", "content": "How many days will you stay?"}]}
  ],
  "input": {"content": [{"type": "text", "text": "Three days. Suggest an itinerary."}]}
}
```

`message_history` usa o formato JSON de mensagens do Pydantic AI, limitado a 256 mensagens e 256 KiB de JSON normalizado. Aceita texto do usuário, texto do modelo e pares fechados de chamada/resultado de ferramenta. Toda chamada histórica precisa de um retorno correspondente por nome e ID antes da próxima resposta, da próxima mensagem do usuário ou do fim da importação. Ferramentas históricas servem apenas como contexto e não são executadas.

Coloque as instruções de sistema na configuração do agente e os anexos de mídia atuais em `input`; `message_history` aceita apenas turnos anteriores já concluídos. Metadados de aplicações externas e IDs de run/conversa permanecem legíveis no JSON enviado e são limpos antes da execução, enquanto o uso importado fica fora da contabilização do Service.

A importação inicializa apenas esta nova thread. Mensagens de acompanhamento e forks continuam a partir do checkpoint confirmado. Ela não cria Runs históricas nem itens de exibição no Service, e o histórico de uma thread existente não pode ser substituído. Aplicações Python que já usam Pydantic AI podem serializar com `ModelMessagesTypeAdapter.dump_json`; outros clientes podem enviar o JSON diretamente.

## Cabeçalhos de contexto de requisição

Envie metadados de negócio compartilhados entre requisições de modelo e MCP no corpo da mensagem:

```json
{"options": {"context": {"headers": {"x-trace-id": "trace-123", "x-tenant-id": "acme"}}}}
```

O encaminhamento vem ativado por padrão. Inclua apenas valores destinados a esses provedores e servidores MCP. Os valores ficam legíveis como opções da execução; armazene segredos nas credenciais do provedor ou da conexão. Cabeçalhos HTTP de entrada não são copiados automaticamente. O mapa permite 32 nomes únicos sem diferenciação entre maiúsculas e minúsculas, valores ASCII imprimíveis de até 4096 caracteres e 8 KiB no total; nomes de autenticação e transporte são reservados.

O contexto persiste por padrão dentro de uma thread. Mensagens posteriores que o omitam mantêm o último valor aceito; um objeto explícito substitui todo o contexto, e `{"options": {"context": {"headers": {}}}}` limpa o valor. Novas execuções despertadas por resultados atrasados de ferramentas ou filhos leem o valor mais recente da thread, enquanto uma execução ativa e suas tentativas de recuperação mantêm o snapshot admitido. Um direcionamento (steer) pode omitir ou repetir o contexto; um valor diferente entra na fila para uma execução posterior. Threads de snapshot seguem o mesmo ciclo de vida de contexto mantendo sua configuração de execução congelada.

Filhos assíncronos herdam inicialmente o snapshot da execução pai e, depois, mantêm seu próprio contexto local da thread. Um fork comum começa vazio quando o contexto é omitido; um fork com snapshot retido herda o contexto de origem. Leituras HTTP expõem o contexto, enquanto projeções de consulta MCP o removem. Prompts, histórico e ambientes de comando não recebem cópia automática.

Cabeçalhos de requisição do modelo e `mcp_headers` por conexão sobrescrevem nomes compartilhados; credenciais e cabeçalhos protegidos de protocolo permanecem autoritativos. O encaminhamento exige tanto a chave da categoria na implantação quanto `config.forward_context_headers` no destino. Configurações omitidas no destino usam `A13N_HARNESS_FORWARD_CONTEXT_HEADERS` (padrão `true`); ao salvar conexões MCP, o valor resolvido é armazenado. Desative uma categoria com `A13N_PROVIDERS__FORWARD_MODEL_CONTEXT_HEADERS=false` ou `A13N_PROVIDERS__FORWARD_MCP_CONTEXT_HEADERS=false`. Operações de fetch, navegador e shell não encaminham esses cabeçalhos automaticamente.

## Cabeçalhos do chamador

Use `mcp_headers` no nível da thread quando apenas uma conexão MCP específica precisar de contexto não secreto. Defina-o na criação da thread ou via PATCH na thread com `If-Match`:

```json
{"mcp_headers": {"conn_...": {"x-tenant-id": "acme"}}}
```

Substitua o placeholder por um ID de conexão MCP habilitada no workspace. O mapa permite 32 conexões e 16 KiB no total. Nomes de autenticação e protocolo, incluindo nomes usados pelas credenciais da própria conexão, são recusados. Cada execução congela esses cabeçalhos no momento da aceitação; forks e filhos assíncronos os herdam. As visualizações de execução omitem seus valores.

## Política de execução

Configure o handoff de ferramentas e o direcionamento (steering) de forma independente:

- `tools.mode: inline` aguarda a conclusão da ferramenta; `auto` pode retornar um recibo de execução retida após a espera em primeiro plano.
- `steering: boundary` aplica orientações em um limite de modelo; `immediate` pode interromper antecipadamente uma espera em primeiro plano.

O Service usa como padrão `auto`, espera em primeiro plano de cinco segundos e `immediate`. Este fragmento de configuração de agente torna essas escolhas explícitas:

```json
{"execution": {"tools": {"mode": "auto", "foreground_wait_seconds": 5}, "steering": "immediate"}}
```

Cada campo folha é resolvido na ordem **sobrescrita da execução → sobrescrita da thread → revisão selecionada do agente → padrão da implantação**. Use `config.execution` no agente, `execution` na criação ou PATCH da thread e `options.execution` em uma mensagem. O PATCH da thread exige `If-Match`: campos omitidos permanecem inalterados, folhas nulas herdam o valor inferior e `{"execution":null}` limpa toda a sobrescrita.

Uma execução congela a política efetiva no momento da aceitação, inclusive em aceitações enfileiradas. Recuperação, handoff, retomada e continuação automática mantêm essa política. Direcionamentos (steers) podem omitir ou repetir folhas idênticas; qualquer alteração retorna `execution_policy_immutable`. Envie com `delivery: next_run` para aplicar uma política diferente. Chamadas retidas anteriores continuam acessíveis mesmo que a nova execução use modo `inline`.

O Console expõe **Política de execução** na configuração do agente e **Ações da sessão** para os padrões da thread. Os controles de **Opções** da nova sessão e do compositor ocioso aplicam-se a uma única execução; **Detalhes → Política de execução** exibe os valores congelados. A espera em primeiro plano aceita de 0 a 300 segundos e limita quanto tempo uma chamada de ferramenta aguarda inline antes de se desvincular para observação em segundo plano.

### Variáveis de ambiente de comando

Use `execution.environment` nas mesmas três camadas para padrões não secretos de comando:

```json
{"execution": {"environment": {"APP_MODE": "staging", "EMPTY": ""}}}
```

Cada chave é resolvida na ordem **comando → execução → thread → agente → receita de ambiente congelada**. O PATCH da thread substitui o mapa fornecido; `null` ou `{}` limpa aquela camada. Strings vazias definem valores vazios, e remover uma chave faz recair nos padrões das camadas inferiores; remoções explícitas no comando seguem o suporte do provedor. Use grafia consistente de nomes no Windows.

A execução congela sua sobreposição de agente/thread/execução. Comandos shell, processos em segundo plano e seus filhos comuns a recebem sem alterar variáveis globais do sandbox. Filhos inline a compartilham; filhos assíncronos herdam a política congelada e forks com snapshot retido a mantêm. Forks comuns resolvem o agente selecionado e suas opções. Mantenha credenciais no cofre de segredos apropriado.

## Execuções de ferramentas retidas

Com handoff automático, uma chamada suportada continua em segundo plano após o modelo receber um recibo `exec-*`; leia o resultado dessa referência para coletar a conclusão. Uma invocação retida de CodeAct inclui suas chamadas aninhadas.

Execuções de shell respaldadas por Envd sobrevivem à substituição de um worker enquanto a geração original do daemon e a Envd Session continuarem disponíveis. O worker substituto observa o mesmo processo sob o ID de execução original, inclusive quando a resposta inicial tiver sido perdida. Ele usa a montagem capturada pela execução de origem e a autorização atual sem iniciar outro comando ou execução. Perdas temporárias de conexão mantêm a recuperação pendente. A perda da geração do daemon, uma Envd Session expirada ou a ausência de evidências nativas encerra a execução como `lost` com efeitos incertos. Outras chamadas em processo, incluindo continuações suspensas de CodeAct, tornam-se `lost` quando seu worker desaparece.

Uma thread reutiliza Envd Sessions compatíveis entre execuções e pausas de entrada humana. Trabalho ativo mantém o keepalive; a liberação final inicia a janela de ociosidade da Session, de uma hora por padrão. Vínculos ou políticas de execução alterados usam Sessions separadas. As execuções permanecem no worker que detém o contexto de execução ativo da thread até que a propriedade seja liberada ou assumida por outro.

Abra **Execuções de ferramentas** no menu de sessão do Console ou nos detalhes da execução. Use **Inspecionar** para metadados e **Ler resultado** para um fragmento limitado do resultado. As operações da API ficam sob `/threads/{thread_id}`:

| Endpoint                                       | Ação                                                                      |
| ---------------------------------------------- | ------------------------------------------------------------------------- |
| `GET /tool-executions`                         | Lista chamadas, opcionalmente filtradas por `run_id`, `active` ou `kind`. |
| `GET /tool-executions/{execution_id}`          | Inspeciona o status.                                                      |
| `GET /tool-executions/{execution_id}/result`   | Lê o resultado com `offset`, `limit` e `version`.                         |
| `POST /tool-executions/{execution_id}/cancel`  | Solicita o cancelamento.                                                  |
| `POST /tool-executions/{execution_id}/respond` | Envia o resultado de uma requisição assíncrona.                           |

No Console, responda ou descarte perguntas assíncronas acima do compositor. Na sua própria aplicação, encontre requisições abertas com `?active=true&kind=external` e envie `{"status":"succeeded","value":…}` ou `{"status":"failed","error":"…"}`. Responda com permissão de execução no workspace; perguntas exigem uma conta humana. Em novas tentativas, reenvie a mesma resposta; respostas alteradas e requisições canceladas retornam `409`. Descartar uma requisição não inicia uma nova Run.

As referências pertencem exatamente a uma thread. A recuperação do resultado pelo agente ou a primeira entrega na caixa de entrada inicia a janela de retenção do resultado entregue: uma hora por padrão, limitada a 24 horas após a conclusão. Inspeções pelo Console e via HTTP, incluindo leituras de resultado, mantêm a entrega e a retenção inalteradas. Leituras repetidas não estendem a retenção; registros expirados retornam `404`.

A aceitação do cancelamento é separada da limpeza concluída. Interromper a execução de origem solicita o cancelamento de suas chamadas retidas e suprime despertares por resultados tardios; interromper uma execução subsequente cancela apenas as chamadas pertencentes a essa execução subsequente. As montagens permanecem em uso até que o trabalho retido e a limpeza sejam concluídos.
