---
title: 'Live Computer Use no a13n: ferramentas atômicas, CodeAct e uma DSL'
description: Removemos computer_batch do Live Computer Use e comparamos ferramentas atômicas e CodeAct com uma DSL de um comando por linha em 72 sessões com três modelos em tempo real.
date: '2026-12-25'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

No Agent Foundation (a13n), o `a13n-envd` captura a tela e envia eventos de entrada nativos. O `a13n-harness` controla o fluxo em tempo real e define quais ferramentas podem atuar na área de trabalho. O `a13n-harness-ui` cuida da interação local e o `a13n-service` executa as sessões gerenciadas.[^live-arch]

Depois de lançar o Live Computer Use, investigamos uma questão específica: como um modelo multimodal em tempo real deve expressar ações na área de trabalho? Implementamos `computer_batch` e depois o removemos. Mantivemos as ferramentas atômicas e o ambiente de execução do CodeAct que já tínhamos. Para decidir se valia a pena manter também uma linguagem de comandos por linha, comparamos as duas opções nas mesmas tarefas.

## Como funciona o controle da área de trabalho

A execução tem três camadas:

- **Captura e entrada (`a13n-envd`).** `computer.open_screen_stream` transmite quadros binários `ESF1`. Antes da codificação, coletamos amostras em uma grade de 64×36 para pular quadros sem alterações. Após cinco segundos sem mudanças, enviamos um quadro de atualização. O produtor guarda no máximo um quadro codificado e pula os intervalos vencidos quando o consumidor se atrasa. As operações de entrada são `click`, `move`, `drag`, `scroll`, `type_text` e `press_keys`. Também oferecemos `zoom`, leitura e escrita na área de transferência e acesso à árvore de acessibilidade nativa (AX no macOS, UIA no Windows e AT-SPI no Linux).
- **Controle compartilhado (`a13n-harness`).** A pessoa e o modelo podem alterar a mesma área de trabalho. No modo `Guide`, o modelo pode observar e fazer anotações temporárias no host com `overlay_set`. Em `Control`, a validação de cada alteração fixa `(share_epoch, control_epoch, mount_execution, geometry)` e confere esses valores de novo antes do envio. Se a pessoa mover o mouse, trocar de alvo, pressionar `Esc` duas vezes ou interromper por voz, o contador de época avança. O `LiveControlGate` cancela as ações na fila sem repeti-las. As coordenadas `normalized_1000` são inteiros de 0 a 1000. Com `observation_id="live"`, a conversão usa as dimensões do quadro atual quando necessário.
- **Execução (ferramentas atômicas e CodeAct integrado).** Para uma ação, o modelo chama a ferramenta diretamente. Para sequências, laços, decisões com base na área de transferência ou filtros na árvore antes de clicar, usa o `run_code` de `CodeActCapability`.

![O fluxo de tela vai do envd ao modelo. Chamadas diretas e chamadas do CodeAct passam pelo mesmo controle.](control-boundary.svg "Figura 1. Guide permite observar e anotar. Control verifica cada entrada antes do envio. Ações interrompidas não voltam à fila.")

Usamos o mesmo desenho no Browser Use. As declarações nativas das ferramentas já incluem os esquemas dos argumentos. O modelo combina as chamadas em Python restrito. Com o padrão de `CodeActConfig`, `catalog_argument_schemas=False`, o catálogo nas instruções lista apenas os nomes das funções e ocupa cerca de 1 KB.

## Por que removemos `computer_batch` e descartamos a DSL

Para evitar idas e voltas entre cliques e digitação, `computer_batch` aceitava de uma a oito etapas, cada uma representada por uma união discriminada de seis tipos de ação. Na prática, encontramos três problemas.

- **Esquema e validação.** Os seis tipos tinham um valor padrão para `kind`, por isso a declaração do Gemini Live o omitia de `required`. Quando o modelo não informava o campo, recebia `union_tag_not_found`.[^pr-2547] Sem `extra="forbid"` nas etapas e coordenadas, `mouse_button: "right"` era ignorado e virava um clique com o botão esquerdo.[^pr-2557] Só `computer_press_keys` documentava nomes em minúsculas como `enter`, `control` e `meta`. No lote, o modelo não recebia orientação para corrigir `Return` ou `Enter`.[^pr-2569]
- **Dois caminhos para uma sequência.** Mesmo com as correções, restavam `computer_batch` e `run_code`. Uma nona etapa ou uma decisão após ler a área de transferência ou a árvore de acessibilidade ainda exigiam CodeAct.
- **Manutenção em vários componentes.** O contrato aparecia também nas instruções do Harness UI, no catálogo de ferramentas do Service e nas configurações salvas.

No [PR #2570](https://github.com/converge-ai-labs/agent-foundation/pull/2570) removemos `computer_batch` e os seis modelos `*Step`. O Service ignora a chave antiga `computer.tools.batch` apenas ao ler configurações confiáveis já salvas. Em novas solicitações, rejeita a chave como ferramenta desconhecida.

Uma linguagem específica de domínio (DSL) como `commands: list[str]` seria mais adequada para sequências fixas? Estudamos uma reconstrução do protocolo do Skydive e implementações abertas como `freefall` e `MiniSkydive`. Sem uma sandbox Python de uso geral, o `freefall` agrupa ações com `act(lines)`. O Harness já tem uma sandbox. Outra linguagem exigiria um analisador, regras para normalizar apelidos e diagnósticos próprios. Leituras e desvios condicionais ainda dependeriam de outro mecanismo. Medimos se os modelos escreviam a DSL com mais confiabilidade do que Python em `run_code`.

## O teste core12 e as 72 sessões

A suíte permite reproduzir os cenários offline e fica em `dev/harness/live_computer_bench/` na branch separada [`bench/live-computer-formats`](https://github.com/converge-ai-labs/agent-foundation/tree/bench/live-computer-formats/dev/harness/live_computer_bench).

- **Quatro áreas de trabalho sintéticas de 1280×720.** Com o Chrome sem interface, geramos PNGs fixos e extraímos do DOM os limites em pixels de cada alvo. Usamos uma tabela SaaS com caixas de seleção de 16×16 e botões de nova tentativa parecidos, uma IDE escura com seis nomes de arquivos semelhantes, um quadro kanban de três colunas com cartões parecidos e uma região de rolagem e um formulário de aprovação translúcido.
- **Doze tarefas (`core12`), três por nível.**
  - **L1:** clicar com o botão direito no arquivo correto, arrastar por exatamente 350 ms ou digitar um texto literal com aspas, barras invertidas, quebras de linha e caracteres chineses.
  - **L2:** seguir sequências explícitas de quatro e oito etapas ou atingir um objetivo no quadro.
  - **L3:** marcar cinco linhas `Failed` e escolher o botão correto para tentar novamente, preencher um formulário em dez etapas ou editar vários campos.
  - **L4:** decidir se deve aprovar com base na área de transferência, buscar na árvore de acessibilidade antes do clique ou marcar duas regiões com `overlay_set` antes de digitar.
- **Avaliação no envio.** A imagem fica fixa. O verificador confere a sequência de ações nativas enviadas, os intervalos semiabertos de pixels dos alvos, as teclas e o texto exato. Registra distâncias ao alvo, nomes de argumentos divergentes e ações extras ou fora de ordem. A resposta em linguagem natural não entra na pontuação.

As duas variantes usaram `a54dd07dc`, que incorporou o PR #2570:

- **`atomic_codeact`** usa a configuração de produção: ferramentas atômicas e CodeAct integrado com `catalog_argument_schemas=False`, sem `computer_batch`.
- **`dsl_batch_v2`** substitui as seis ferramentas de entrada por `computer_batch(observation_id, commands: list[str])`. Acima de 12 comandos, o lote inteiro é rejeitado (`none ran`). `type <literal>` mantém tudo após o primeiro espaço. O analisador aceita `click(x, y)`, `double X Y`, `right_click X Y`, `press ctrl+shift+p` e nomes alternativos comuns de teclas. Valida o lote inteiro antes de enviá-lo pelo mesmo `LiveControlGate`.

Um acerto no primeiro turno exige concluir a tarefa na primeira troca sem erros de ferramenta. Essa troca pode encadear várias chamadas. O acerto final considera toda a sequência. Contamos chamadas de trabalho no nível superior, sem as internas do CodeAct. A latência E2E vai da abertura da sessão até o fim da troca.

Executamos **72 sessões reais**, 24 por modelo, uma por tarefa e variante. Não repetimos sessões e mantivemos no denominador três falhas `RealtimeError` na abertura.

| Modelo                  | Variante         | L1 / L2 / L3 / L4     | Primeiro turno | Acertos finais | P50 E2E |
| ----------------------- | ---------------- | --------------------- | -------------: | -------------: | ------: |
| `gemini-4-live` (`low`) | `atomic_codeact` | 2/3 · 3/3 · 3/3 · 2/3 |          83.3% |          10/12 |  16.74s |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   | 3/3 · 3/3 · 2/3 · 3/3 |          83.3% |          11/12 |  14.38s |
| `gemini-3.8-live`       | `atomic_codeact` | 2/3 · 2/3 · 2/3 · 1/3 |          58.3% |           7/12 |   9.76s |
| `gemini-3.8-live`       | `dsl_batch_v2`   | 1/3 · 3/3 · 2/3 · 2/3 |          33.3% |           8/12 |   5.82s |
| `gpt-realtime-2.1`      | `atomic_codeact` | 1/3 · 0/3 · 0/3 · 0/3 |           8.3% |           1/12 |   9.75s |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   | 1/3 · 0/3 · 0/3 · 0/3 |           0.0% |           1/12 |   9.21s |

Os tokens em cache aparecem à parte, sem somá-los à entrada. Os parênteses após a saída indicam quantas sessões informaram o uso. Um traço indica ausência de dados.

| Modelo                  | Variante         | Uso de CodeAct | Média de chamadas de trabalho | Tokens observados de entrada (cache) / saída |
| ----------------------- | ---------------- | -------------: | ----------------------------: | -------------------------------------------: |
| `gemini-4-live` (`low`) | `atomic_codeact` |            75% |                          1.17 |                  416,326 (—) / 6,307 (11/12) |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   |             0% |                          1.42 |                  342,287 (—) / 4,781 (12/12) |
| `gemini-3.8-live`       | `atomic_codeact` |            50% |                          2.50 |                   917,999 (219,136) / 23,514 |
| `gemini-3.8-live`       | `dsl_batch_v2`   |             0% |                          2.42 |                   761,505 (217,088) / 19,438 |
| `gpt-realtime-2.1`      | `atomic_codeact` |            25% |                          3.58 |            455,740 (373,682) / 8,774 (10/12) |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   |             0% |                          1.58 |                    228,101 (154,047) / 7,653 |

![Acertos finais, taxa de acerto inicial, latência mediana e tokens de entrada observados nos três modelos.](core12-results.svg "Figura 2. Cada Gemini acertou uma tarefa a mais no fim com a DSL. No primeiro turno, houve empate no Gemini 4. No Gemini 3.8, as ferramentas atômicas com CodeAct acertaram três a mais.")

- **Os resultados finais ficaram próximos. As ferramentas atômicas com CodeAct acertaram mais no primeiro turno.** `atomic_codeact` chegou a 18/36 (18/33, ou 54,5%, excluindo as falhas de abertura) e `dsl_batch_v2` a 20/36 (55,6%). Dos 36 pares, ambas acertaram 16 e erraram 14. Só a primeira acertou dois e só a DSL acertou quatro. No primeiro turno foram 18/36 (50,0%) contra 14/36 (38,9%). Houve seis erros `dsl_validation`, cinco no `gemini-3.8-live`. As correções fecharam a diferença. Nas 33 sessões que abriram na variante atômica, houve um erro `codeact_runtime`.
- **O `gemini-4-live` escolheu conforme a tarefa.** Fez chamadas diretas nas sessões L1 que abriram e usou `run_code` em todas de L2 a L4. Acertou as seis de L2 e L3 sem erros nem correções e 10 das 11 que abriram no total. A média foi de 1,17 chamada, contra 1,42 com a DSL.
- **A DSL reduziu o contexto e a latência.** No Gemini, as declarações passaram de 22,7 KB para 13,1 KB. A entrada total observada caiu 17,8% no Gemini 4 (11 sessões com dados contra 12) e 17,0% no Gemini 3.8. A mediana de latência caiu 2,4 e 3,9 segundos, respectivamente. Essa economia não justificava manter outra linguagem em paralelo ao CodeAct.

As três falhas na abertura (duas na OpenAI e uma no Gemini 4) ocorreram na variante `atomic_codeact`, com 20 ferramentas. Com as 11 da DSL, não houve falhas na abertura. Três casos não bastam para atribuir a causa à quantidade de ferramentas. Vale acompanhar os tempos limite e as reconexões na negociação inicial.

## Os limites dos modelos e do protocolo

1. **Localização em telas de alta resolução.** O `gpt-realtime-2.1` acertou 1/12 em cada variante, sempre `l1_extreme_literal`, que dispensa coordenadas. Registramos 15 erros `point_miss`. Na busca de quatro etapas, o primeiro clique ficou a 116 px e 58 px do alvo, respectivamente. Alguns aplicativos recorrem a referências de acessibilidade ou a um modelo de localização separado.
2. **Fluxo de entrada, saída e controle.** As APIs Realtime e Live testadas usavam `function_call` por turnos. O Skydive transmite `computer.commands` por um canal de dados WebRTC. Cada comando traz o instante de captura do quadro. Os estados `begin`, `delta`, `ready` e `cancel` permitem visualizar o comando durante a geração e retirar a prévia quando há uma interrupção.
3. **Planejamento e recuperação.** Interfaces densas, sequências de dez etapas e recuperação de estado entre ferramentas ainda são difíceis. Nas duas variantes, o `gemini-3.8-live` deu um clique a mais depois de marcar as cinco linhas com falha e pedir nova tentativa. Na tarefa de acessibilidade, pulou `find` e clicou diretamente.

Esses problemas exigem que o treinamento dos modelos e os protocolos de transmissão sejam projetados em conjunto. Com as APIs Live atuais, mantivemos as ferramentas atômicas e o ambiente de execução do CodeAct que já usávamos.

[^live-arch]: `a13n-envd` [PR #2313](https://github.com/converge-ai-labs/agent-foundation/pull/2313) · Harness Live Desktop [PR #2321](https://github.com/converge-ai-labs/agent-foundation/pull/2321) · Harness UI `/computer` [PR #2323](https://github.com/converge-ai-labs/agent-foundation/pull/2323) · Service / Console [PR #2325](https://github.com/converge-ai-labs/agent-foundation/pull/2325) · [Issue #2391](https://github.com/converge-ai-labs/agent-foundation/issues/2391).

[^pr-2547]: Discriminador obrigatório nas etapas: [PR #2547](https://github.com/converge-ai-labs/agent-foundation/pull/2547).

[^pr-2557]: Validação estrita de etapas e coordenadas: o [PR #2557](https://github.com/converge-ai-labs/agent-foundation/pull/2557) substituiu o [PR #2552](https://github.com/converge-ai-labs/agent-foundation/pull/2552).

[^pr-2569]: Nomes de teclas em minúsculas no esquema e nas instruções: [PR #2569](https://github.com/converge-ai-labs/agent-foundation/pull/2569).
