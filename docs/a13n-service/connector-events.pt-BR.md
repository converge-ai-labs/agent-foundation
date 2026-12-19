---
title: Eventos de conectores
description: Receba eventos assinados do Composio no a13n, mantenha um histórico e inicie conversas com agentes a cada evento usando uma conta de serviço.
---

Com eventos de conectores, atividades de uma conta externa, como abrir uma issue ou receber um e-mail, podem acionar um agente. O a13n recebe e salva o evento, depois inicia uma thread ou envia uma mensagem para uma thread existente com o agente e a conta de serviço que você selecionou. Se quiser apenas manter o histórico, configure a assinatura para salvar os eventos sem executar o agente.

## Crie uma assinatura

1. Adicione um provedor Composio e autorize a conta em **Connections**. Peça à equipe de operações que configure a URL pública de callback descrita abaixo.
2. Abra a aba **Events** da conexão. Um administrador do workspace deve clicar em **Configure callback** uma vez para o projeto Composio desse provedor.
3. Clique em **Add subscription**, escolha um tipo de evento, preencha os parâmetros e siga as instruções de configuração. Os eventos e formulários disponíveis vêm do Composio.
4. Escolha **Save event**, **New thread each time** com um **Session ID** existente ou **Reuse one thread** com um **Thread ID** existente. Para executar o agente, um administrador deve selecionar o agente e uma [conta de serviço](identity.md#service-accounts) com permissão para executá-lo. Ao salvar, a assinatura fica vinculada à revisão selecionada do agente.
5. Aguarde o fim de **Updating subscription…**, gere um evento correspondente no serviço externo e abra **Recent events** na assinatura. Após o envio, clique em **Open conversation** para inspecionar a execução.

O projeto Composio usa um único callback para todas as suas assinaturas. Se outra aplicação já usa o callback do projeto, use outro projeto e outro provedor. O a13n informa o conflito e preserva o callback existente.

## Escolha o destino dos eventos

- `new_thread` exige `session_id`: cada evento inicia uma thread separada nessa sessão. Cada thread tem seu próprio histórico e segue a configuração de recursos compartilhados e memória da sessão.
- `thread` exige `thread_id`: cada evento enfileira uma mensagem para uma execução posterior nessa thread, dando continuidade ao histórico. As mensagens não interferem na execução em andamento. Se uma execução estiver esperando respostas, retome-a explicitamente.
- `store_only` salva os eventos sem iniciar uma execução.

Os dois modos de execução mantêm `principal_id`, `agent_id`, `agent_revision_id` opcional e `instruction`. O destino deve existir no workspace atual. Informe apenas um dos dois IDs de destino. Alterar o destino afeta apenas os eventos futuros. Se a caixa de entrada estiver sem capacidade, o Service volta a tentar a entrega até o limite configurado. Uma thread ocupada, por si só, não leva ao descarte do evento. O status **Submitted** indica que a caixa de entrada recebeu a mensagem; consulte a conversa para saber como a execução terminou.

Destinos antigos salvos sem sessão continuam criando uma sessão por evento. Ao editar um desses destinos, informe uma sessão. Atualize todas as instâncias do Control antes de salvar destinos nos novos formatos, pois as versões antigas não os reconhecem. A atualização dispensa migração do banco ou regravação dos eventos já aceitos.

## Configure o callback público

Na configuração do Service, defina uma URL base HTTPS acessível publicamente:

```toml
[connector_events]
public_url = "https://events.example.com"
```

Encaminhe `POST /api/v1/connector-webhooks/*` dessa origem para o serviço Control da implantação. A aba **Events** mostra a URL exata do callback do provedor. Mantenha a autenticação da API de gerenciamento habilitada. O callback valida diretamente as assinaturas do Composio. Atualize todas as instâncias do Control que recebem requisições antes de configurar o callback.

**Rotate signing key** atualiza a chave de assinatura do projeto. Para trocar a chave de API, use o editor do provedor e mantenha o mesmo projeto Composio. Se uma rotação for interrompida, a recuperação verifica a chave atual no Composio. **Retry callback setup** aparece quando as tentativas automáticas se esgotam.

## Gerencie assinaturas e histórico

**Pause** impede que a assinatura aceite novos eventos para execução. **Enable** revalida a conta e as permissões de execução. **Retire** encerra a assinatura em definitivo. Eventos já aceitos continuam usando o destino salvo, mesmo após essas mudanças.

**Edit** altera o nome da assinatura ou o destino de execução dos próximos eventos. Para mudar a conta de origem, o tipo de evento ou seus parâmetros, encerre a assinatura e crie outra. Se uma conexão for revogada ou alterada, suas assinaturas são pausadas automaticamente.

| Status do evento | Significado e próxima ação                                                           |
| ---------------- | ------------------------------------------------------------------------------------ |
| Stored           | Salvo sem iniciar um agente.                                                         |
| Pending          | Aceito e aguardando envio.                                                           |
| Submitted        | Enviado à caixa de entrada. Abra a conversa para ver o status da execução.           |
| Ignored          | Recebido enquanto a assinatura estava pausada ou encerrada.                          |
| Failed           | Consulte o motivo. Um administrador pode repetir entregas em caso de falha elegível. |

Em caso de falha temporária de envio, como limite de requisições ou timeout, o Service repete a tentativa com backoff exponencial limitado e respeita `Retry-After`. Recusas por permissão, destino ou dados de entrada, assim como erros internos inesperados, interrompem as tentativas automáticas daquele evento e mantêm a assinatura ativa. Consulte o código e o motivo da falha antes de tentar novamente. Se a execução falhar após o envio, o evento não será entregue de novo por causa dessa falha.

**Retry subscription setup** retoma uma operação de assinatura que falhou no provedor. **Retry delivery** reenvia o evento salvo depois que a causa da falha for corrigida. A nova tentativa usa o destino original, com o mesmo agente. Um payload incompatível não pode ser usado para iniciar uma execução por meio de uma nova tentativa.

Por padrão, os payloads dos eventos ficam armazenados por sete dias, e os identificadores e comprovantes de recebimento, por trinta dias. As conversas mantêm seu próprio histórico. A equipe de operações pode ajustar esses prazos e os limites do callback e da fila na [referência de configuração](configuration-reference.md).

## Use a API HTTP

Use uma chave de API do workspace e selecione o workspace como de costume. Os caminhos abaixo começam com `/api/v1`; os endpoints de listagem usam paginação por cursor.

| Tarefa                                           | Método e caminho                                                |
| ------------------------------------------------ | --------------------------------------------------------------- |
| Descobrir tipos de evento                        | `GET /connector-providers/{provider_id}/apps/{app}/event-types` |
| Consultar ou configurar o callback compartilhado | `GET` / `POST /connector-providers/{provider_id}/event-webhook` |
| Listar ou criar assinaturas                      | `GET` / `POST /connector-triggers`                              |
| Consultar ou editar o destino                    | `GET` / `PATCH /connector-triggers/{trigger_id}`                |
| Habilitar a assinatura                           | `POST /connector-triggers/{trigger_id}/enable`                  |
| Pausar a assinatura                              | `POST /connector-triggers/{trigger_id}/pause`                   |
| Encerrar a assinatura                            | `POST /connector-triggers/{trigger_id}/retire`                  |
| Reconciliar a assinatura                         | `POST /connector-triggers/{trigger_id}/reconcile`               |
| Consultar eventos                                | `GET /connector-events?trigger_id={trigger_id}`                 |
| Tentar a entrega novamente                       | `POST /connector-events/{event_id}/retry`                       |

A criação exige `Idempotency-Key`. Atualizações e comandos exigem o ETag atual em `If-Match`. A configuração do callback usa o ETag do provedor. Depois que todas as assinaturas tiverem sido encerradas, um administrador pode limpar o callback compartilhado com `DELETE /connector-providers/{provider_id}/event-webhook`, enviando o ETag atual do provedor em `If-Match`. Consulte a [referência da API](api-reference/index.md) para ver os esquemas de requisição. No callback assinado, HTTP 204 confirma que o recebimento foi registrado. Para consultar o resultado da execução, use as referências do evento à caixa de entrada ou à thread.

Pausar ou encerrar uma assinatura durante a criação tem efeito assim que o estado é atualizado no banco de dados local, sem esperar a operação remota. Os eventos anteriores seguem normalmente. Os posteriores são marcados como `ignored` assim que são associados à assinatura.

Se a requisição de criação foi enviada, mas a resposta se perdeu, o código `subscription_creation_unconfirmed` indica que é necessária uma intervenção da equipe de operações. A correspondência de parâmetros não é suficiente para que o Service passe a gerenciar uma assinatura remota. Resolva a situação no provedor, encerre o registro local e crie uma assinatura substituta. Outras operações que admitem uma nova tentativa com segurança podem ser retomadas após a expiração da última tentativa interrompida. Tentativas ativas não podem ser substituídas.
