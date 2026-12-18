---
title: Ciclo de vida e estado
description: Separe o provisionamento de destinos com EnvironmentProvider, os conectores inertes EnvironmentConnector e os escopos EnvironmentExecution de cada execução.
---

Para reutilizar um workspace entre execuções, gerencie o destino independentemente de cada execução. O Host cria ou inicia o destino e guarda sua referência. O Harness abre uma execução no destino e fecha seu escopo quando a execução termina.

## Três objetos

| Objeto                 | Finalidade                                                                                                          |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------- |
| `EnvironmentProvider`  | Gerencia destinos com um cliente Service no escopo da conta: cria, inicia, inspeciona, para, renova ou destrói      |
| `EnvironmentConnector` | Descreve um destino fixo para uso repetido, sem adquirir um cliente ativo na construção                             |
| `EnvironmentExecution` | Acessa as operações aceitas após `await connector.open()`, com seus próprios clientes, referências e `execution_id` |

Reutilize o conector entre execuções, mas abra uma execução separada para cada responsável. Ao abrir uma execução, o conector acessa diretamente o destino já preparado. Se o destino salvo não estiver mais disponível, volte ao gerenciamento do ciclo de vida no Host para reconciliar o estado ou provisionar um substituto.

Fechar uma execução libera os recursos de acordo com o backend. Docker nativo e E2B desconectam as observações; Direct Local encerra os processos sob sua responsabilidade; Envd libera os recursos da sessão. Fechar um cliente de gerenciamento libera apenas esse cliente. Fechar a execução ou o runtime libera as referências locais de conexão e mantém o destino subjacente para uso futuro.

## Gerencie e publique o estado antes da execução

Para um destino gerenciado, siga esta sequência:

1. Obtenha exclusividade para a operação de ciclo de vida conforme a política de concorrência do Host e carregue o estado atual.
2. Crie um destino se nenhum estiver selecionado ou inicie o destino já retido.
3. Publique o estado resultante, inclusive qualquer estado observado antes de uma falha.
4. Construa um conector de destino fixo a partir do estado publicado e forneça-o à execução.

Este trecho de integração assíncrona exige `a13n-service`, a configuração da conta do Docker, `state_store` e `executable`. `PreparedSource` é a classe do Host apresentada no [guia de ambientes do Harness](../a13n-harness/environments.md#supply-a-source). No Host, aplique controle de concorrência à sequência de carregar, gerenciar e publicar. Garanta que a publicação seja concluída em caso de cancelamento. Mantenha a E/S do provedor fora de transações de banco de dados. Os IDs abaixo são ilustrativos. Preserve o ID real da operação de ciclo de vida durante a reconciliação.

```python
from a13n_service.providers.environments.docker.definition import DOCKER
from a13n_service.providers.environment.errors import observed_environment_state

recipe = {"image": "ghcr.io/converge-ai-labs/a13n-sandbox:dev"}
state = await state_store.load(environment_key)
async with await DOCKER.open_provider(configuration=account_configuration) as provider:
    try:
        if state is None:
            state = await provider.create(recipe, environment_id="env-workspace", operation_id="op-create")
        else:
            state = await provider.start(recipe, environment_id="env-workspace", state=state, operation_id="op-start")
    except BaseException as error:
        observed = observed_environment_state(error, state)
        await state_store.publish(environment_key, observed)
        raise
    await state_store.publish(environment_key, state)
    connector = DOCKER.execution.execution_connector(
        DOCKER.execution_environment(recipe), configuration=account_configuration,
        environment_id="env-workspace", state=state
    )

result = await executable.run("Continue the task", environment=PreparedSource(connector))
```

Depois da publicação, o registro do Host identifica o destino a reutilizar. `EnvironmentState` guarda essa referência sem credenciais, clientes ativos, permissões de montagem ou autorização para destruir. O conector guarda uma cópia independente. A execução não gera estado de gerenciamento para salvar depois. `HarnessState.environment_states` resume as referências das montagens, e o registro do Host continua sendo a fonte de verdade.

A criação pode alocar um destino e depois falhar na verificação de prontidão. `EnvironmentManagementError` e `EnvironmentManagementCancelled` retêm todo estado observado. `observed_environment_state(error, previous)` percorre a cadeia de exceções e retorna a observação, recorrendo à referência anterior se não houver nenhuma. Um `None` confirmado significa que a referência foi apagada. Publique a observação sob a política de atualização condicional do Host antes de liberar a exclusividade da operação.

## Destruição explícita

Quando o Host decidir desativar um destino, use seu provedor de gerenciamento. Este trecho usa a mesma configuração de publicação e concorrência do Host:

```python
async with await definition.open_provider(
    configuration=account_configuration, credential=current_credential
) as provider:
    try:
        await provider.destroy(recipe, environment_id="env-workspace", state=state, operation_id="op-destroy")
    except BaseException as error:
        await state_store.publish(environment_key, observed_environment_state(error, state))
        raise
    await state_store.publish(environment_key, None)
```

Apague a referência salva após confirmar a destruição ou a ausência do destino. Se o desfecho for desconhecido, mantenha a referência para inspeção. A destruição afeta o recurso validado e os materiais do provedor. Diretórios do Host, origens de bind mounts e volumes não relacionados permanecem com seus proprietários.

## Métodos de gerenciamento e execução

Escolha a operação de acordo com a fase atual:

| Método                                                     | Resultado ou efeito                                                                |
| ---------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `definition.open_provider(...)`                            | Abre o cliente de gerenciamento da conta, sem selecionar ou alterar um destino     |
| `provider.create(recipe, ..., operation_id=...)`           | Cria um destino novo ou reconcilia a mesma alocação                                |
| `provider.start(recipe, ..., state=..., operation_id=...)` | Inicia o destino representado conforme seu contrato de retomada                    |
| `provider.inspect(recipe, ..., state=...)`                 | Consulta sem alterações o status (`running`, `stopped` ou `absent`) e a referência |
| `provider.stop(...)` / `destroy(...)`                      | Altera explicitamente o ciclo de vida quando houver suporte                        |
| `provider.keepalive(...)`                                  | Renova o prazo conforme agendado pelo Host                                         |
| `definition.execution.execution_connector(...)`            | Retorna um conector de destino fixo validado                                       |
| `connector.open()`                                         | Abre uma nova execução pronta                                                      |
| `execution.check_ready(families)`                          | Verifica a execução atual sem alterá-la                                            |
| `execution.close()`                                        | Libera os recursos dessa execução de forma idempotente                             |

Os conectores continuam utilizáveis depois do fechamento do cliente de gerenciamento. Um runtime compartilhado tem um proprietário separado no Host. Passe a configuração da conta se necessário, omita credenciais ao reutilizar o runtime e feche-o só depois que todas as execuções que o usam terminarem. Local Envd requer esse runtime do Host. Envd por HTTP ou WebSocket oferece apenas conexão.

## Trate falhas

Inspecione o erro antes de escolher a próxima ação. As interfaces de gerenciamento e do provedor usam `EnvironmentProviderError`. As operações usam `EnvironmentError`. Mostre `safe_projection()` ao usuário e guarde a exceção completa para diagnóstico local.

| Certeza do desfecho | Próxima ação                                                                         |
| ------------------- | ------------------------------------------------------------------------------------ |
| `not_dispatched`    | Corrija os parâmetros ou as condições de execução e decida se deve tentar de novo    |
| `known`             | Trate o desfecho confirmado e verifique separadamente se há suporte a nova tentativa |
| `unknown`           | Inspecione ou reconcilie a operação original e o destino antes de tentar de novo     |

Quando falhar uma verificação do plano de controle, trate o estado do destino como desconhecido até que o provedor volte a responder. Para reconectar, abra explicitamente uma nova execução ou substitua a montagem do Harness. Na nova execução, use novas referências de processo, saída e controle de desktop.

Envd pode se reconectar a uma sessão retida com uma [referência de recuperação do Host](remote-envd.md#state-concurrency-and-recovery), separada do estado portável do destino. A reconexão não repete operações nem restaura referências antigas de execução. Consulte a [comparação de provedores](cloud-providers.md#reconnection-and-lifecycle) para parada, retenção do sistema de arquivos e expiração.
