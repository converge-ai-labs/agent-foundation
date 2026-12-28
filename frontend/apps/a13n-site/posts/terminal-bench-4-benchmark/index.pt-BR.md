---
title: 'Terminal-Bench 4.0: avaliação do a13n Harness'
description: O a13n passou em 36 das 62 tarefas do Terminal-Bench 4.0. O custo de inferência foi estimado em 61 tarefas com as taxas de acerto do cache do Codex por tarefa.
date: '2026-11-03'
authors: [a13n team]
report:
  title: 'a13n Harness × Terminal-Bench 4.0: Comparable pass rate and inference cost'
  url: https://github.com/converge-ai-labs/agent-foundation/discussions/1015
  author:
    name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Executamos o [a13n Harness](/docs/a13n-harness/) em 62 tarefas do Terminal-Bench 4.0 com o GPT-6.1 Sol no nível máximo de esforço de raciocínio. O a13n passou em **36 tarefas (58,06%)**, contra **58,77% do Codex 0.159.0**, taxa que recalculamos a partir dos resultados publicados para o mesmo conjunto de tarefas. A diferença observada foi de cerca de **0,7 ponto percentual**.

Nas 61 tarefas com registros oficiais de uso completos, o custo estimado de inferência foi de **US$ 98,73 para o a13n** e **US$ 97,70 por rodada do Codex**. **Para estimar o custo do a13n, presumimos as mesmas taxas de acerto de cache do Codex em cada tarefa.** A estimativa não mede o desempenho real do cache do a13n nem o valor cobrado. [Relatório da avaliação](https://github.com/converge-ai-labs/agent-foundation/discussions/1015)

![Taxas de sucesso e custos de inferência do a13n e do Codex](results.svg "Figura 1. A taxa de sucesso considera as 62 tarefas em comum. O custo considera as 61 com registros oficiais de uso completos. A estimativa do a13n usa as taxas oficiais de acerto de cache por tarefa. Os custos excluem outras tentativas e gastos com máquinas.")

Os custos abrangem as execuções selecionadas ou finais e excluem outras tentativas e gastos com máquinas.

## Comparação das mesmas 62 tarefas

| Condição                 | a13n Harness                                                         | Codex oficial                               |
| ------------------------ | -------------------------------------------------------------------- | ------------------------------------------- |
| Modelo e esforço         | GPT-6.1 Sol, `max`                                                   | GPT-6.1 Sol, `max`                          |
| Conjunto de tarefas      | 62 das 66 tarefas do Terminal-Bench 4.0.0                            | As mesmas 62 tarefas                        |
| Resultados com pontuação | 36 sucessos e 26 falhas                                              | 181 sucessos em 308 registros com pontuação |
| Execuções consideradas   | Um resultado final por tarefa                                        | Cinco registros finais por tarefa           |
| Build                    | Build de desenvolvimento baseado em `4eb06e8`, com alterações locais | Codex 0.159.0                               |

Dos 310 registros finais oficiais, 308 tinham pontuação válida. Excluímos os dois registros sem pontuação do denominador do Codex e mantivemos as 62 tarefas na análise. Como o número de execuções consideradas difere entre os dois sistemas, os resultados observados não demonstram equivalência estatística.

## O que a estimativa de custo mede

Uma das cinco execuções oficiais de `cumulative-layout-shift` não tem registro de uso. Retiramos essa tarefa dos dois lados da comparação de custos. Nas 61 tarefas restantes, a estimativa do a13n ficou **US$ 1,03 acima da do Codex por rodada**, uma diferença de cerca de **1,1%**.

Mantivemos as contagens de tokens de entrada e saída do a13n, aplicamos a taxa oficial de acerto de cache de cada tarefa correspondente e somamos os valores resultantes. Com a mesma premissa de cache, a comparação reflete o consumo de tokens sob essas taxas. As estimativas são muito próximas nessas condições, mas isso não demonstra que o desempenho observado do cache ou os gastos reais com inferência sejam iguais. [Metodologia de cálculo dos custos](https://github.com/converge-ai-labs/agent-foundation/discussions/1015)

Nas 62 tarefas, o custo estimado do a13n é de US$ 106,88 e o custo oficial conhecido é de US$ 102,53 por rodada. Como os registros oficiais de uso estão incompletos nesse conjunto maior, os totais têm coberturas diferentes.

## Quatro tarefas excluídas por limitações de recursos do host

O Terminal-Bench 4.0 tem 66 tarefas. Nosso host tinha 12 threads de CPU, cerca de 32 GiB de memória e nenhuma GPU NVIDIA que atendesse aos requisitos das tarefas excluídas. Removemos estas quatro tarefas dos dois lados da comparação:

| Tarefa excluída         | Limitação de recursos                  |
| ----------------------- | -------------------------------------- |
| `fp8-rmsnorm-gemm`      | Recurso de GPU exigido indisponível    |
| `jax-speedrun-gpu`      | Recurso de GPU exigido indisponível    |
| `math-eval-grader`      | Recurso de GPU exigido indisponível    |
| `live-database-cutover` | Exige 16 CPUs; o host tinha 12 threads |

## Como executamos as tarefas

O Harbor 0.23.0 preparou o contêiner Docker de cada tarefa. Usamos o próprio aplicativo Harness UI para acionar o modelo com ferramentas nativas de arquivos e shell e conectar, quando necessário, as skills e os serviços MCP declarados pela tarefa. O verificador de cada tarefa determinou o sucesso ou a falha. O build do a13n avaliado incluía alterações locais sobre o commit base `4eb06e8`. **O relatório público não inclui o patch nem um manifesto de build completo dessas alterações.** Só fazer checkout do commit base não reproduz o build avaliado. Para repetir a execução nas mesmas condições, são necessárias essas informações de build e a configuração de execução.

Usamos o conjunto de dados do Terminal-Bench 4.0.0. As mudanças nos recursos, nos ambientes, nas instruções e nos verificadores tornam a versão do benchmark parte da comparação. [Notas de lançamento do Terminal-Bench 4.0](https://www.tbench.ai/news/terminal-bench-4-0)

## Execute o a13n

Use o [Harness UI](https://a13n.dev/docs/a13n-harness-ui/) para resolver uma tarefa de forma interativa ou siga a [documentação do Harness](https://a13n.dev/docs/a13n-harness/) para incorporar um agente ao seu aplicativo Python.

O [relatório completo da avaliação](https://github.com/converge-ai-labs/agent-foundation/discussions/1015) detalha os resultados, as exclusões e os cálculos. Para ver outro modelo e outro conjunto de tarefas, consulte [a13n Harness no FrontierHarness Eval com o Kimi K3](/blog/pt-BR/frontierharness-eval-kimi-k3/).

O [ambiente de trabalho para agentes de programação (em inglês)](/use-cases/coding-agent-workbench/) mostra o fluxo interativo. [O que é engenharia de harness](/blog/pt-BR/what-is-harness-engineering/) explica como o harness executa o ciclo do modelo, revisa as chamadas de ferramentas e retoma o trabalho.
