---
title: a13n Harness no FrontierHarness Eval com Kimi K3
description: O a13n resolveu 21 das 30 tarefas selecionadas. Veja duas métricas de custo de inferência, os registros das tarefas e as limitações de tempo nesta comparação local.
date: '2026-11-03'
authors: [a13n team]
report:
  title: 'a13n Harness × FrontierHarness Eval: 21/30 tasks with Kimi K3'
  url: https://github.com/converge-ai-labs/agent-foundation/discussions/1064
  author:
    name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Executamos o a13n Harness com Kimi K3 nas 30 tarefas do FrontierHarness Eval. Ele resolveu **21 tarefas (70,0%)**. A mediana do custo por tarefa foi de **US$ 0,41** e o custo total informado dividido pelo número de tarefas resolvidas foi de **US$ 2,93**. Há dados brutos completos de consumo para **22 das 30 tarefas**. [Relatório de avaliação](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

Resta uma questão sobre a comparação dos tempos: os registros públicos não confirmam que os limites de tempo do DeepSWE tenham sido iguais nesta execução local e nas execuções de referência publicadas. Apresentamos os resultados observados sem atribuir uma posição no ranking.

O conjunto fixado na versão 1.0 reúne **21 tarefas do Terminal-Bench 2.1** e **nove do DeepSWE v1.1**. O a13n resolveu **15/21** e **6/9**, respectivamente. Essa seleção é diferente da avaliação do Terminal-Bench 4.0 que apresentamos em outro relatório. [Manifesto da versão fixa do benchmark](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/benchmark.json)

## A questão do tempo por trás da pontuação

Nos dados de referência da versão fixa, **20 falhas no DeepSWE duraram exatamente 3.600 segundos**. Todas as outras tentativas de referência registradas terminaram antes disso. O padrão é compatível com um limite de uma hora, mas as durações por si só não revelam quais fases da execução entram nesse limite. Segundo a metodologia do projeto original, o watchdog de cada célula registra o limite configurado. [Registros de referência](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/results/eval-data.json) · [Definição da medição de tempo](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/SKILL.md)

Três tentativas locais do a13n no DeepSWE duraram mais de 3.600 segundos:

| Tarefa                                   | Resultado considerado | Duração total da tentativa |
| ---------------------------------------- | --------------------- | -------------------------: |
| Referências de esquema JSON no Arktype   | Sucesso               |                  4.902,6 s |
| Declarações de recursos no Meriyah       | Falha                 |                  4.834,6 s |
| Escopo de estados no Python statemachine | Falha                 |                  5.555,7 s |

Esses tempos locais incluem a preparação e a verificação em Apple Silicon com emulação de amd64. Faltam no relatório público os tempos de cada fase e a configuração dos prazos necessários para comparar essas medições com as de referência. A emulação pode explicar parte do tempo adicional, mas não comprova que o agente teve o mesmo tempo disponível.

Em uma análise de sensibilidade, se contássemos o sucesso no Arktype como falha, teríamos **20/30 (66,7%)**, o mesmo número de tarefas resolvidas pelo Codex na versão fixa. Mantendo o total informado de US$ 61,4333, teríamos **US$ 3,07 por tarefa resolvida**. É uma recontagem hipotética, não uma nova execução nem uma correção verificada por estouro de tempo. Antes de atribuir ao harness a diferença de uma tarefa, precisamos esclarecer os prazos e os tempos de cada fase.

## Taxa de sucesso e duas métricas de custo

O gráfico mostra a **mediana do custo por tarefa**, incluindo sucessos e falhas. A mediana informada para o a13n é de US$ 0,4137. A do Codex na versão fixa é de US$ 0,2305. Onze das doze configurações de referência publicadas têm mediana inferior à informada para o a13n, embora a cobertura e as condições de execução variem.

![Taxa de sucesso e mediana do custo informado por tarefa para o a13n e as 12 configurações publicadas na versão fixa](comparison.svg "Figura 1. A mediana do custo por tarefa usa os custos disponíveis com a primeira geração a frio, incluindo falhas. A execução local do a13n fica fora do ranking porque os dados de consumo estão incompletos e a comparabilidade dos tempos continua em aberto. Os pontos vazados indicam configurações de referência sem dados de custo para algumas tarefas. O eixo de custo usa escala logarítmica.")

A tabela apresenta o **custo por tarefa resolvida** ao lado da mediana porque essa métrica responde a outra pergunta: como o custo total informado, incluindo as falhas, se distribui entre as tarefas resolvidas?

<details>
<summary>As 13 configurações e a cobertura dos dados de custo</summary>

| Harness                 | Resolvidas | Mediana por tarefa | Custo por tarefa resolvida | Dados de custo                   |
| ----------------------- | ---------: | -----------------: | -------------------------: | -------------------------------- |
| **a13n Harness, local** |  **21/30** |     **US$ 0,4137** |             **US$ 2,9254** | 30 estimativas; **22 completas** |
| Codex                   |      20/30 |         US$ 0,2305 |                 US$ 3,4683 | 30/30 tarefas                    |
| Claude Code             |      19/30 |         US$ 0,3941 |                US$ 18,3368 | 29/30 tarefas                    |
| DSH Creator             |      19/30 |         US$ 0,1697 |                 US$ 3,2849 | 27/30 tarefas                    |
| DSH PTC                 |      18/30 |         US$ 0,1648 |                 US$ 4,5774 | 27/30 tarefas                    |
| DSH Standard            |      18/30 |         US$ 0,3088 |                 US$ 3,4589 | 27/30 tarefas                    |
| Pi                      |      18/30 |         US$ 0,2347 |                 US$ 2,4330 | 30/30 tarefas                    |
| DSH Minimal             |      17/30 |         US$ 0,3385 |                 US$ 4,7180 | 26/30 tarefas                    |
| Kimi Code               |      17/30 |         US$ 0,2564 |                 US$ 3,6471 | 30/30 tarefas                    |
| Oh My Pi                |      17/30 |         US$ 0,2392 |                 US$ 4,7455 | 30/30 tarefas                    |
| Exo Harness             |      16/30 |         US$ 0,3142 |                 US$ 1,0452 | 30/30 tarefas                    |
| Hermes                  |      15/30 |         US$ 0,4331 |                 US$ 2,9043 | 28/30 tarefas                    |
| OpenCode                |      15/30 |         US$ 0,0870 |                 US$ 3,2443 | 29/30 tarefas                    |

Recalculamos as medianas de referência com os valores não nulos do campo canônico `cost_first_cold_usd` nos dados da versão fixa, incluindo as falhas. Tarefas sem custo registrado ficam fora da mediana. A mediana do a13n vem das 30 estimativas por tarefa do relatório, oito delas com dados brutos de consumo incompletos. O total e o custo por tarefa resolvida excluem nove requisições de custo desconhecido. Os valores parciais refletem o consumo disponível e, portanto, têm cobertura diferente das linhas com medição completa.

Pi, Exo Harness e Hermes registraram custos por tarefa resolvida menores que o do a13n e resolveram menos tarefas. O Hermes tem dados de custo para 28 das 30 tarefas. A mediana da duração total das tentativas bem-sucedidas foi de 7 min 03 s na execução local e de 6 min 43 s no Codex. Os tempos incluem preparação e verificação.

As orientações do projeto original na versão fixa trazem convenções conflitantes para nomear as métricas de custo, incluindo uma regra posterior de alinhamento com o site que usa o custo total dividido pelo número de tarefas resolvidas. Aqui, **mediana** sempre indica a mediana estatística dos custos das tarefas, e **custo por tarefa resolvida** sempre indica o total informado dividido pelo número de tarefas resolvidas. [Orientações do projeto original](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/SKILL.md)

</details>

As nove tarefas do DeepSWE responderam pela maior parte do custo informado. A diferença de custo se inverte entre os dois subconjuntos:

| Subconjunto selecionado        | Custo informado do a13n | Custo do Codex na versão fixa |
| ------------------------------ | ----------------------: | ----------------------------: |
| DeepSWE, 9 tarefas             |               US$ 54,80 |                     US$ 64,51 |
| Terminal-Bench 2.1, 21 tarefas |                US$ 6,63 |                      US$ 4,86 |

As execuções de referência usaram ambientes restaurados da Runta e o Fireworks. O a13n usou OrbStack local, versões diferentes dos runners e a rota `bailian-kimi-k3` por um gateway interno. Não houve uma execução de controle nas mesmas condições. Essas diferenças também afetam a velocidade, o uso de cache e o custo.

## Três registros de tarefas considerados na avaliação

**O a13n resolveu a tarefa de gravação em disco com memória limitada do SCC em cerca de 3.065 segundos.** O a13n concluiu `datacurve/scc-bounded-memory-spilling`. Nenhuma das 12 configurações resolveu essa tarefa nos resultados publicados da versão fixa. As ressalvas sobre tempo e ambiente descritas acima continuam valendo. [Resultados por tarefa](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

**A tarefa Merge-diff continuou registrada como falha mesmo após uma nova tentativa bem-sucedida.** A tentativa original ultrapassou o limite de 900 segundos do agente, mas um erro de limpeza mascarou o estouro de tempo no status bruto do runner. Mantivemos esse primeiro resultado válido e excluímos a tentativa posterior bem-sucedida.

**Para o Meriyah, mantivemos a primeira reexecução limpa e válida.** Uma tentativa anterior obteve uma resposta de referência do projeto original e foi colocada em quarentena. Após uma falha restrita à preparação, a reexecução limpa passou em 48 dos 49 testes que deveriam passar após a correção e em todos os 51.469 testes que já passavam. A falha restante envolvia `for-of` com `using` e `of` como nome da variável vinculada. Mantivemos a falha sem selecionar outra tentativa para melhorar o resultado.

Na reexecução do Meriyah, usamos um cache offline de dependências, restringimos a rede de saída do agente ao gateway do modelo e usamos um verificador offline separado. As demais tarefas mantiveram as políticas de cada tarefa ou suíte. [Auditoria da seleção e da reexecução limpa](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

## Como calculamos os custos informados

Calculamos o custo dos tokens com a [tabela `kimi-k3-2026-08-20`](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/scripts/pricing.json) da versão fixa do projeto original: US$ 3,00 por milhão de tokens de entrada nova ou de gravação em cache, US$ 0,30 por milhão de tokens de leitura do cache e US$ 15,00 por milhão de tokens de saída. São tarifas padronizadas para a avaliação, não valores de uma fatura real do fornecedor.

A normalização com a primeira geração a frio cobra as leituras de cache da primeira geração do agente raiz incluída no cálculo de cada tarefa pela tarifa de entrada nova. Isso eleva o total informado de US$ 60,91 para **US$ 61,4332878**. A divisão pelas 21 tarefas resolvidas dá **US$ 2,9254 por tarefa resolvida**. A mediana das 30 estimativas informadas é de **US$ 0,4137 por tarefa**.

O cálculo inclui **1.110 dos 1.119 registros de requisições mantidos**. Nove requisições não retornaram resposta nem dados de consumo, então o custo delas é desconhecido. Excluímos testes preliminares, tentativas invalidadas por problemas de infraestrutura, tentativas em quarentena, novas tentativas substituídas por outras e custos das máquinas. Há dados brutos completos de consumo para **22/30 tarefas**. Os totais publicados contabilizam o consumo disponível nas 30 tarefas. [Cálculo detalhado](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

<details>
<summary>Condições de execução e limites de reprodução</summary>

| Parâmetro                | Execução local do a13n                                                                                                                       |
| ------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------- |
| Commit do Foundation     | [`c7e2871`](https://github.com/converge-ai-labs/agent-foundation/commit/c7e287142188dd581ef37daea8fdcfa59f310857)                            |
| Versão fixa do benchmark | FrontierHarness Eval v1.0 no commit [`e837a70`](https://github.com/frontier-harness-eval/eval/tree/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63) |
| Origem das tarefas       | Seleção do Terminal-Bench 2.1 e do DeepSWE v1.1                                                                                              |
| Acesso ao modelo         | Kimi K3 via `bailian-kimi-k3` por um gateway interno compatível com OpenAI, sem alterações explícitas nos parâmetros do modelo               |
| Aplicação                | Aplicação real do Harness UI com ferramentas nativas de arquivos, shell e leitura de imagens                                                 |
| Runners                  | Harbor 0.23.0 para o Terminal-Bench e Pier 0.3.1 para o DeepSWE                                                                              |
| Host                     | Apple Silicon/macOS com OrbStack e imagens Linux amd64 das tarefas sob emulação                                                              |
| Datas da avaliação       | 15 e 16 de outubro de 2026                                                                                                                   |

Usamos as instruções de uso geral do Harness UI com as mesmas orientações fixas do adaptador em todas as tarefas, sem ajustes específicos para o benchmark para reduzir o consumo de tokens ou o custo de inferência. Enviamos a instrução de cada tarefa como pedido do usuário. O adaptador preservou o ciclo do agente. O [procedimento de reprodução](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/README.md) do projeto original exige uma execução de controle nas mesmas condições para estabelecer a comparabilidade.

O relatório público inclui resultados selecionados, cálculos de custo e identificadores dos artefatos. Os artefatos brutos da execução local continuam privados, e os dados de tempo necessários para uma comparação em condições equivalentes não foram publicados. O relatório não constitui um pacote público de reprodução.

</details>

## Execute o a13n

Use o [Harness UI](https://a13n.dev/docs/a13n-harness-ui/) para realizar uma tarefa de forma interativa ou siga a [documentação do Harness](https://a13n.dev/docs/a13n-harness/) para incorporar um agente à sua aplicação Python.

Para ver os resultados do GPT-6.1 Sol em outra versão do benchmark, leia [a13n Harness no Terminal-Bench 4.0](/blog/pt-BR/terminal-bench-4-benchmark/).
