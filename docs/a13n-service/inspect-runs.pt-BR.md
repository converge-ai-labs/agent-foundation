---
title: Inspecionar execuções e aprimorar agentes
description: Analise consumo de tokens, latência e traces de execução no Console, e registre achados diagnósticos estruturados para aprimorar configurações de agentes de forma sistemática.
---

Abra a conversa no Console e alterne para **Debug** para inspecionar o status da execução, a configuração salva, as tentativas e o consumo. Esses registros funcionam sem um backend de traces. Para spans de modelos e ferramentas ou análise pelo Finding Agent, o operador deve configurar separadamente um [backend de traces](configuration.md#logs-metrics-and-traces). Use as evidências abaixo para diagnosticar a execução antes de propor alterações.

## Uso

Use `GET /usage?session_id=...` para totais completos por modelo e `GET /usage/runs?session_id=...&limit=50` para o detalhamento paginado por execução. Os totais cobrem todos os registros correspondentes, independentemente de quais execuções a interface carregou. Ambos os endpoints também filtram por execução, thread e horário de ingestão.

`/usage` retorna `{models:[...]}`. `/usage/runs` retorna `{items:[{run_id,thread_id,run_number,models}],next_cursor}`. Siga o cursor com os filtros inalterados até receber `null`. As execuções vêm da mais antiga para a mais recente, mantendo agrupados todos os grupos de modelos de cada execução. `run_number` conta todas as execuções daquela thread, incluindo aquelas sem consumo registrado.

Cada total de modelo registra requisições, contagem de tokens e custo com base na tabela de preços salva. A entrada em cache está incluída nos tokens de entrada. Chaves de modelo sem atribuição e custos totalmente sem preço ficam como `null`. `average_time_to_first_chunk_seconds` calcula a média das requisições em streaming concluídas elegíveis. `output_tokens_per_second` divide os tokens de saída inclusivos pela soma da duração completa das requisições concluídas com duração positiva, incluindo requisições sem streaming e o tempo antes do primeiro chunk. Cada métrica retorna `null` quando faltam observações elegíveis.

O campo `usage_at_seal` de uma execução captura o uso no momento do encerramento. Relatórios tardios ainda entram em `/usage`; os filtros de tempo selecionam o horário de ingestão.

## Traces

Configure um [backend de traces](configuration.md#logs-metrics-and-traces) e abra **Traces** no Console para investigar uma execução lenta, cara ou com falha. Cada tentativa exporta spans do Harness, incluindo filhos inline. Sem um backend configurado, consultas de traces retornam `503 unavailable`.

1. Selecione um intervalo de tempo.
2. Filtre por run/thread/sessão ou atributos da raiz. Abra **Agente e Skills** para restringir pelo ID de agente registrado e pelos nomes exatos de Skills disponíveis/acessadas; todas as condições também valem para buscas ordenadas e páginas seguintes. Em **Metadados**, digite o nome de um atributo do span raiz, como `run.label.order_id`, ou escolha uma sugestão da página atual. Você pode pesquisar por uma chave mesmo que ela não apareça nessa página.
3. Aplique limites de duração em segundos ou de custo em USD e ordene por **Duração**, **Custo** ou **Iniciado**.
4. Abra um trace e inspecione os spans e evidências relevantes.

Por exemplo, duração mínima `60` e custo mínimo `0.01`, ordenados por custo decrescente, localizam traces reportados com pelo menos um minuto de duração e custo mínimo de US$ 0,01. Os limites são inclusivos. O custo do trace soma os custos reportados nos spans; custos ausentes ficam como desconhecidos, e os totais de trace são separados da contabilização de execuções do Service.

Use `/traces/search` com `started_after`, `started_before`, `order_by` e `direction` explícitos. Mantenha os filtros inalterados ao avançar pelo cursor keyset. As buscas têm coleta limitada e prazo de 30 segundos; estreite o intervalo ou adicione um filtro de ID quando os limites forem atingidos. Os resultados dependem de amostragem, ingestão e retenção do backend, e a paginação não congela dados em alteração. A [referência da API](api-reference/index.md) lista os endpoints de trace, span e tentativa.

Tanto `/traces` quanto `/traces/search` aceitam um `agent_id` opcional pela API e pelas ferramentas MCP/de plataforma correspondentes. Ele corresponde ao agente registrado na execução proprietária do Service e combina-se com os demais filtros. Traces sem correlação de agente, incluindo registros mais antigos, são excluídos quando esse parâmetro é definido. Omita-o e use filtros de execução, thread ou sessão para investigar traces históricos. A análise de Findings mantém suas regras próprias de seleção descritas abaixo.

Para localizar atividade registrada de Skills, passe `skill_accessed=<name>` em `/traces` ou `/traces/search`. Use `skill_available=<name>` para disponibilidade; informar ambos exige que os dois correspondam. Por exemplo, `skill_accessed=review` seleciona raízes que registraram a leitura do nome exato `review`. As ferramentas HTTP MCP e nativas `list_traces` / `search_traces` aceitam os mesmos campos. Use o nome registrado, incluindo eventual namespace, em vez do ID gerenciado da Skill. A correspondência diferencia maiúsculas de minúsculas e os nomes podem ter até 256 bytes UTF-8.

Esses filtros inspecionam a telemetria do span raiz, que retém no máximo 16 nomes por lista. Uma leitura é evidência de acesso; inspecione a execução subsequente para avaliar como a Skill foi aplicada. Telemetria ausente, truncada ou antiga pode ocultar uma correspondência, e a atividade em spans filhos não seleciona uma raiz. O Langfuse também requer os aliases de metadados de Skill do Harness. Mantenha os filtros de Skill inalterados ao seguir cursores.

Para localizar traces por um identificador de negócio, defina `options.labels` ao enviar a primeira mensagem ou uma entrada posterior em uma thread. Por exemplo, envie `{"options":{"labels":{"order_id":"order:123"}}}` e filtre `/traces` ou `/traces/search` com `attribute=run.label.order_id:order:123`. O valor corresponde exatamente; o mesmo seletor funciona em Findings.

- Cada nova tentativa adiciona os rótulos elegíveis salvos na aceitação da execução ao span raiz como `run.label.<key>`. Rótulos de sessão e de thread são separados.
- Até 32 rótulos são exportados. Use chaves não vazias; o nome completo do atributo pode ter até 128 caracteres e não pode conter dois-pontos. Os valores podem ter até 256 bytes UTF-8. Caracteres de controle ASCII em chaves ou valores, UTF-8 inválido e entradas semelhantes a credenciais fazem o rótulo ser ignorado.
- Os rótulos são exportados mesmo com o conteúdo de trace desativado. Traces existentes mantêm os atributos que tinham quando foram exportados pela primeira vez.

## Encontrar e corrigir problemas de execução

Use **Insights → Findings** para investigar uma janela de tempo, revisar evidências de trace e acompanhar quando um problema volta a ocorrer. A análise requer um backend de consulta de traces.

1. Selecione **Analisar traces** e escolha um workspace, um agente ou um conjunto de sessões. Defina um intervalo de tempo e verificações; adicione atributos de trace, nomes exatos registrados de Skills disponíveis/acessadas ou instruções de investigação, se necessário. As condições de Skill combinam-se com os outros seletores e aparecem no histórico de análises. Em um trace encerrado, use **Analisar trace** para investigar aquele trace diretamente.
2. Em **Histórico de análises**, abra os detalhes da análise para ver o escopo, as leituras efetivas de traces e citações, novos achados e recorrências. Abra a execução para ver as conclusões do analista e os limites de cobertura.
3. Abra um achado e verifique os spans citados antes de editar sua avaliação. **Recorrências** lista evidências posteriores do mesmo problema sem alterar o diagnóstico original nem a nota de revisão.
4. Para investigar uma correção, escolha **Revisar com o Composer**, envie a mensagem proposta e revise qualquer alteração de configuração antes de aprová-la.

Para executar isso periodicamente, abra **Análise automática → Configurar**. Ative o recurso, escolha uma cadência e, opcionalmente, restrinja o escopo a um agente. **Executar agora** aplica as configurações salvas usando suas permissões de workspace. Ela pula janelas sem atividade sem iniciar uma execução. Abra o link da análise mais recente para ver o resultado; **Última cobertura** mostra o ponto de corte a partir do qual a próxima verificação começa. Com a reabertura automática ativada, novas evidências verificadas após o encerramento podem reabrir um achado confirmado; avaliações e notas permanecem inalteradas.

Passe até oito seletores `attribute` para a API. Cada seletor deve corresponder exatamente a um atributo no span raiz. Use `run.label.<key>` para rótulos de negócio definidos via `options.labels`; também é possível filtrar por atributos personalizados do span raiz, como `deployment`, fora do namespace reservado `a13n.`.

```sh
curl -fsS "${A13N_SERVICE_URL%/}/api/v1/finding-analyses" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: analyze-order-123' \
  -d '{"attribute":["run.label.order_id:order:123","deployment:production"]}'
```

Para uma análise manual via API focada em Skills, adicione `"skill_accessed":"review"`, `"skill_available":"review"` ou ambos ao corpo da requisição. Esses nomes exatos registrados combinam-se com os outros seletores de raiz em escopos amplos e não podem ser combinados com um único `trace_id`. O campo `scope` da resposta e a entrada da Run de análise preservam as condições aceitas. Apenas análises anteriores bem-sucedidas com as mesmas condições de Skill fornecem uma referência de análise prévia. Omita os campos, ou passe `null`, para manter o comportamento sem filtro. Os [filtros de trace](#traces) descrevem os limites de nome registrado e captura; uma leitura observada não comprova uso bem-sucedido da Skill.

O Finding Agent consulta execuções, traces e revisões atuais durante a investigação. Uma requisição manual pode iniciar uma análise mesmo quando nenhum trace corresponde à janela informada. Se a aceitação for incerta, tente novamente com a mesma chave de requisição e corpo inalterado. Produtores externos podem enviar `POST /findings` com um `source_key` estável e evidências da revisão de agente nomeada.
