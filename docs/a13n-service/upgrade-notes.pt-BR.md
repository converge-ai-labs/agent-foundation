---
title: Notas de atualização do Service
description: Instruções específicas por versão para migrar dados e adotar mudanças incompatíveis ao atualizar uma implantação existente do Service.
---

Use esta página ao atualizar uma implantação existente do Service. Novas instalações já começam com o esquema e os contratos mais recentes. Selecione as transições aplicáveis às versões de origem e destino, siga o [procedimento de backup e migração](operations.md) e mantenha a admissão fechada até que os dados, os workers e os clientes sejam compatíveis. Preserve os registros de operações externas com resultado desconhecido para conciliação posterior.

## Atualização para a versão 1.0

Ao atualizar da versão `0.x`, verifique as duas imagens antes da implantação:

- **Service:** Use uma imagem da versão `1.0.1` ou posterior. A partir da `1.0.1`, a compilação da imagem fixa as dependências Python de terceiros nas versões registradas no `uv.lock` da respectiva versão do Service.
- **Sandbox do Docker:** Novas instâncias sem imagem explícita usam a [imagem de sandbox do Envd `1.0.0`](environments.md#docker-image-versions). Revise as tags ou os digests que você fixou. As instâncias existentes mantêm a imagem original até que você as recrie.

Consulte as seções abaixo sobre os recursos que você usa. Por exemplo, confira os [preços dos modelos](#model-pricing-cutover) antes de agendar a parada e as [assinaturas de webhooks](#webhook-signatures) antes de trocar os receptores.

## Transição para os modos de precificação de modelos

Ao atualizar para uma versão com modos de precificação de modelos (revisão de banco de dados `b684f589e53b`), reserve uma janela de manutenção. Feche a admissão, aguarde as execuções ativas terminarem e pare todos os processos antigos `all`, `control` e `worker`. Execute a migração da nova versão uma vez e inicie apenas réplicas dessa versão. Processos antigos não conseguem criar modelos no novo esquema, e algumas atualizações de preço falham.

As tarifas personalizadas existentes são preservadas. Modelos sem tarifa salva passam a seguir por padrão o catálogo do provedor, quando disponível. Revise a lista de modelos e selecione **None** onde as estimativas de custo devem permanecer desativadas. Os custos históricos permanecem inalterados.

## Implantação do tempo real

Em implantações com papéis separados, execute o job de migração da versão de destino, atualize **todas** as réplicas de `worker` e, depois, as réplicas de `control`. Antes de iniciar as novas réplicas de controle, confirme que nenhum worker antigo consegue assumir execuções. Ao atualizar de uma versão sem suporte a tempo real, o job de migração cria as tabelas de tíquetes e chamadas em tempo real. Atualizações posteriores de transporte e controle de chamadas em tempo real usam o mesmo esquema. Consulte o [procedimento de implantação](operations.md#roll-out-realtime-in-split-deployments) para ver as verificações de prontidão e os testes básicos de funcionamento.

## Implantação de orientações de memória modulares

Nas orientações sobre arquivos que seguem o padrão ou um preset, a configuração armazenada omite a chave opcional `modules`, e as montagens de memória congeladas mantêm o formato anterior. As execuções existentes com memória montada continuam legíveis durante a atualização gradual. Atualize todas as réplicas de controle e de worker antes de salvar uma seleção explícita de módulos ou iniciar os novos fluxos de organização. Processos antigos não interpretam a configuração explícita de módulos nem executam as novas ferramentas.

Antes de voltar a uma versão sem orientações modulares, redefina as seleções explícitas para `modules: null` pela API atual e aguarde a conclusão das novas tarefas de organização. Mantenha leitores compatíveis com as execuções já aceitas; reverter o esquema não converte o histórico dessas execuções. A organização automática exige que o titular da política tenha as permissões `read`, `write` e `run` tanto no estado atual quanto no estado capturado. Uma concessão revogada gera um registro de falha de admissão e segue o intervalo configurado antes de uma nova tentativa.

## Implantação de políticas automáticas de memória

A migração adiciona tabelas para políticas autônomas e para os registros de consumo bem-sucedido do histórico. Ela preserva as linhas existentes do agendador de Memory Spaces, os IDs de memórias e Spaces, os arquivos, as revisões, os vínculos de sessão e as execuções aceitas. A migração não preenche dados retroativamente, não varre o histórico nem executa modelos. As novas chaves estrangeiras exigem bloqueios breves nas tabelas referenciadas. Os timeouts da migração limitam o tempo para obter esses bloqueios, e é possível tentar novamente após uma reversão.

Atualize todos os processos de controle e workers antes de configurar `instructions` ou `history` nas políticas ou usar a automação autônoma. Campos novos não definidos são omitidos no armazenamento, de modo que as políticas padrão mantêm o formato anterior. Processos antigos rejeitam os novos campos quando configurados explicitamente. Antes de reverter, desabilite as políticas autônomas, limpe `instructions` e `history` nos Spaces e aguarde a conclusão das execuções de organização aceitas. Preserve as tabelas adicionadas e os leitores compatíveis com o histórico aceito. Excluir as tabelas descarta as políticas autônomas e o progresso do consumo.

A automação do histórico exige uma lista explícita de sessões permitidas e um horário de corte inicial para o encerramento das sessões. As políticas existentes que trabalham apenas com arquivos continuam reagindo às alterações salvas até que `history` seja configurado explicitamente.

## Implantação da busca de execuções

Nas atualizações que introduzem a busca de execuções, a migração adiciona uma coluna de busca com valor padrão vazio e cria seu índice GIN de forma concorrente. Ela não preenche o conteúdo histórico retroativamente. Alterações na coluna e nos gatilhos ainda exigem bloqueios breves de tabela; os timeouts configurados limitam o tempo da migração. Se a criação do índice falhar, execute-a novamente: a migração remove índices inválidos e preserva os índices válidos já concluídos.

Atualize todos os processos de controle e leitores antes de habilitar os novos workers. Os workers atuais gravam checkpoints no formato 4 e leem os formatos 1 a 4. Workers antigos ignoram formatos que não conseguem retomar. Depois que houver gravações no novo formato, mantenha leitores, Console e workers compatíveis durante uma reversão. Reverter a versão do banco de dados remove os dados derivados de busca, mas não converte os objetos salvos.

## Converta objetos de execução legados

Use este procedimento somente se estiver atualizando uma implantação que ainda usa a visualização original sem paginação e o comando de migração informar a existência de ponteiros legados. A migração do esquema renomeia o campo no banco de dados. A conversão, feita em separado, acrescenta posições sequenciais às mensagens e compacta os objetos.

1. Aguarde o término do trabalho aceito ou em andamento e pare **todas** as réplicas de controle e de worker.
2. Conclua a migração do esquema. Se, em seguida, ocorrer um erro de objetos legados, ele indicará a etapa de conversão que falta.
3. Use os privilégios do proprietário do banco de dados e um diretório privado e persistente de backup fora do repositório. Os backups contêm dados de conversas.
4. Inspecione um lote e aplique a conversão:

```sh
a13n-service --config service.toml migrate-run-objects
a13n-service --config service.toml migrate-run-objects --apply --backup-dir /private/backups/a13n-run-objects
```

Por padrão, o comando processa 100 execuções; `--limit` aceita de 1 a 1000. Antes de substituir os ponteiros de cada execução, o comando verifica os objetos e os ponteiros originais do banco de dados e faz o backup deles. A conversão preserva os IDs, a ordem e o conteúdo das mensagens, a cobertura do stream e o payload do checkpoint. O comando pula as execuções já convertidas, de modo que um lote interrompido pode ser retomado.

5. Repita o comando com `--apply` até que ele informe `"converted": 0`. Investigue qualquer recusa: resolva pendências na limpeza de checkpoints, páginas de exibição preexistentes, objetos ausentes ou corrompidos e histórico já truncado antes de prosseguir.
6. Verifique a migração concluída da implantação:

```sh
a13n-service --config service.toml migrate --check
```

7. Reinicie as réplicas, abra uma execução histórica e sua lista de mensagens e continue a conversa.

Para voltar ao leitor antigo sem paginação, pare as réplicas e restaure juntos os ponteiros do banco de dados e os objetos do backup. Como limpezas posteriores podem remover os objetos originais, mantenha o backup privado em um local separado.

## Ferramentas internas da plataforma

Esta transição se aplica às implantações que usavam as antigas ferramentas internas da plataforma expostas pela API. Configurações de agentes que já foram normalizadas podem precisar ser reescritas por completo, mesmo se as ferramentas removidas estavam desativadas. Esta transição não prevê uma camada de compatibilidade, a operação de controle e workers em versões diferentes nem a recuperação de execuções antigas. Antes da implantação, interrompa novas admissões e disparos manuais ou agendados, aguarde as execuções ativas e resolva aprovações pendentes, execuções em espera e operações externas com resultado incerto. Desligue a implantação antiga, atualize o controle e os workers juntos, migre ou recrie os dados e reabra a admissão.

## Seletores de descoberta de ferramentas

**Mudança incompatível no Service:** substitua cada entrada `environment` em `capabilities` de um grupo de descoberta por `files`, `shell` e `computer` (ou pelo subconjunto necessário). Operadores devem corrigir manualmente as revisões armazenadas de agentes e as configurações congeladas de execuções, caixas de entrada e agendamentos afetadas. O Service não migra nem traduz essas configurações. A leitura individual e a reutilização de registros incompatíveis retornam `409 conflict` com `reason: configuration_unavailable` e o ID do recurso afetado. As listas de revisões de agentes, caixas de entrada e agendamentos preservam os itens válidos e identificam os registros incompatíveis em `unavailable`; siga `next_cursor` mesmo quando `items` estiver vazio. Os quadros de threads da sessão indicam execuções incompatíveis e entradas abertas da mesma forma, para que as demais threads continuem a ser atualizadas. A mudança de seletores não altera a configuração do Harness ou do Harness UI em uso independente.

## Assinaturas de webhooks

Nas assinaturas criadas antes da adoção de Standard Webhooks, substitua o segredo por um valor `whsec_…` válido com um `PATCH` administrativo ou recrie a assinatura. Entregas antigas na fila mantêm o segredo antigo e falham com `signing_secret_unavailable`; tentar reenviá-las não corrige o problema. Novas entregas usam o segredo substituto. Os destinatários usam os [cabeçalhos `webhook-*`](webhooks.md#payload-and-signature). O formato de assinatura antigo `X-A13n-*` deixou de ser enviado.

## Transição do controle de desktop

Esta mudança substitui as APIs de assistência e de pausa e retomada por execução pelo controle de desktop por ambiente. Faça uma transição coordenada:

1. Interrompa a admissão de novas tarefas e tomadas de controle na versão antiga. Aguarde a conclusão do trabalho dos workers ativos e das execuções de ferramentas retidas.
2. Na versão antiga, revogue e concilie todas as concessões e reservas de desktop legadas. Conclua as esperas de desktop legadas e retome suas execuções ou cancele a execução atual no topo da thread. Mantenha as execuções históricas concluídas intactas. Esclareça o resultado de limpezas pendentes cujo estado seja desconhecido antes de prosseguir.
3. Pare todas as réplicas antigas de controle e de worker. Faça backup do banco de dados e execute a migração do esquema uma vez pelo processo de migração compatível. A migração recusa reservas ainda ativas, assistências não resolvidas ou esperas de desktop que ainda possam ser retomadas.
4. Atualize juntos o controle, os workers e os clientes. Prepare os ambientes convidados de desktop com a versão 2 do protocolo antes de habilitar o acesso humano. Ambientes convidados na versão 1 exigem substituição explícita por uma opção compatível ou atualização pelo operador; conectá-los não os atualiza.
5. Verifique a visualização, a tomada e a devolução de controle em um ambiente já preparado antes de reabrir a admissão.

Esta transição exige que todas as réplicas usem a mesma versão. Reverter a versão do banco de dados falha se houver um novo histórico de controle ou de devolução que a versão antiga não consiga representar. Nesse caso, corrija o problema em uma versão posterior.
