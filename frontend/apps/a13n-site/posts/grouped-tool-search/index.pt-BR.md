---
title: Grouped ToolSearch mantém cinco controles no prompt
description: Mesmo com 2.000 ferramentas, a lista de funções do a13n ocupou 4.212 bytes. No GPT-6.2 Sol e no GPT-6 Luna, a economia de tokens de esquema exigiu mais idas e voltas ao modelo.
date: '2026-12-23'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Um agente precisa conseguir encontrar qualquer ferramenta disponível. Só precisa do esquema completo dos parâmetros da operação que vai chamar. O a13n mantém o diretório no `ToolManager` e envia cinco funções ao modelo. Cada novo esquema chega no resultado de uma ferramenta, sem alterar um único byte da lista de funções.

## Por onde passa o esquema

A posição das definições afeta o cache do prompt. Acrescentar um resultado ao final preserva o prefixo que pode ser reutilizado. Editar a lista de funções pode alterar esse prefixo. O reaproveitamento efetivo depende do provedor. Rastreamos as requisições à API Responses do [a13n em 388064a09](https://github.com/converge-ai-labs/agent-foundation/tree/388064a09b55124160143e6cf57dac1d74dfb4f2) com Pydantic AI 2.82.0 e identificamos quatro caminhos:

- **Exposed** declara todas as funções de início. O modelo pode chamar qualquer uma imediatamente.
- **Native Deferred** usa `ToolSearch()` e `defer_loading=True`. Com esses perfis, o adaptador enviou todas as definições marcadas para carregamento adiado, além de `tool_search` no servidor. Uma única resposta pode conter tanto a busca do servidor quanto a chamada de função que o cliente vai executar.
- **Dynamic** usa o mesmo recurso com a busca nativa e `tool_addition_mode` desativados no perfil. Assim isolamos a alternativa local: as funções reveladas por `search_tools` entram no array `tools` da próxima requisição. Desativar só a busca nativa ainda permite `additional_tools` no histórico.
- **Grouped Proxy** usa `ToolSearchCapability`. O provedor vê `call_tool(group, tool, arguments)`, com um objeto genérico em `arguments`. O modelo lê os tipos durante a descoberta e o validador da ferramenta de destino verifica a chamada.

![Três momentos da lista de funções em cada caminho. Todos passam pelo ToolManager.](request-shapes.svg "Figura 1. Na contestação de cobrança com o Sol, apenas Dynamic alterou a lista principal. Native Deferred transmitiu as 100 definições em cada requisição.")

## Encontrar a operação e ler os parâmetros

`list_tool_groups` retorna domínios, descrições e quantidades. `list_tools` lista os membros por página na ordem dos nomes canônicos. `discover_tools` filtra pelo grupo opcional e prioriza nomes exatos, depois o número de palavras-chave distintas encontradas e a relevância nos nomes, descrições, IDs de grupos e campos de entrada. Uma busca por `post_credit` também pode encontrar `post_variance`. Com `limit=1`, a segunda linha fica oculta, mas o segundo candidato continua lá.

`auto` expande a definição na primeira página quando há um único candidato, o nome corresponde exatamente e a resposta cabe em 8 KiB e no limite configurado. Nos outros casos o modelo recebe resumos. `full` retorna definições completas e falha se a primeira não couber. Os limites padrão são 32 KiB e 20.000 caracteres. [#1081](https://github.com/converge-ai-labs/agent-foundation/pull/1081) introduziu os grupos, [#1158](https://github.com/converge-ai-labs/agent-foundation/pull/1158) a descoberta progressiva e [#2198](https://github.com/converge-ai-labs/agent-foundation/pull/2198) reduziu a construção de esquemas.

Para definições grandes demais, `describe_tool` retorna um `index` com ponteiros para os filhos. A política de roteamento do teste fazia referência a `#/$defs/RoutingRule`. O ponteiro RFC 6901 parte da entrada da ferramenta:

```json
{
  "group": "config",
  "tool": "apply_routing_policy",
  "pointer": "/parameters_json_schema/$defs/RoutingRule"
}
```

O resultado é um `fragment`; strings longas são paginadas como `text`. Para avançar, passe `next_offset` com o mesmo ponteiro. O Harness mascara literais sensíveis **antes** da seleção: apontar diretamente para `default` ou `example` do campo fictício `api_token` retornou `[REDACTED]`. O filtro percorre os nós físicos do esquema e avalia o destino de `$ref` pelo próprio nome. Veja [#2519](https://github.com/converge-ai-labs/agent-foundation/pull/2519) e [#2522](https://github.com/converge-ai-labs/agent-foundation/pull/2522).

## Um único ponto de execução

`call_tool` resolve o grupo e o nome local atuais e encaminha a chamada para `ToolManager.handle_call()`. A ferramenta preparada mantém a validação, as permissões, as aprovações e o limite de tentativas. `ContextualMCP` continua vinculando novos cabeçalhos a cada execução. O CodeAct aplica sua própria política de elegibilidade e chega ao mesmo destino. O agrupamento economiza espaço no prompt, mas preparar as fontes ainda leva tempo.

Na transferência ou compactação do contexto, o Harness [preserva](https://github.com/converge-ai-labs/agent-foundation/pull/1128) o nome e a identidade da fonte de até 32 ferramentas chamadas recentemente. Só buscar não conta. Ele verifica novamente a disponibilidade e reconstrói as definições completas a partir do diretório atual com um orçamento de contexto de 64 KiB. Uma definição grande pode ocupar o espaço de várias pequenas.

## Mesmo com tamanho fixo, a busca percorre o diretório

Geramos 16 domínios com contexto aninhado do locatário, IDs de recibos, enumerações e descrições de campos. Cada catálogo local continha um esquema grande de roteamento. Codificamos o array `tools` do adaptador de Responses em JSON compacto UTF-8 e estimamos os tokens com `o200k_base`, separadamente do uso informado pelo provedor. O proxy se manteve em 4.212 bytes e 886 tokens.

| Ferramentas | Exposed (B) | Exposed (tokens) | Proxy (B) | Proxy (tokens) |
| ----------: | ----------: | ---------------: | --------: | -------------: |
|          50 |     114.346 |           23.076 |     4.212 |            886 |
|         100 |     179.040 |           35.699 |     4.212 |            886 |
|         250 |     373.026 |           73.614 |     4.212 |            886 |
|         500 |     695.641 |          136.692 |     4.212 |            886 |
|       1.000 |   1.343.609 |          263.785 |     4.212 |            886 |
|       2.000 |   2.636.795 |          516.742 |     4.212 |            886 |

Em um Intel Core i5-12450H com Python 3.13.7, medimos as funções locais com o diretório pronto. Após duas rodadas de aquecimento, alternamos a ordem das consultas por 21 medições. As medianas em milissegundos excluem a preparação das fontes e a inferência. `summary`, `auto` amplo e `full` buscaram `search`; `auto` exato buscou `Recertify`. A primeira página trouxe dez resumos ou cinco definições completas.

| Ferramentas | `summary` | `auto` · Exata | `auto` · Ampla | `full` |
| ----------: | --------: | -------------: | -------------: | -----: |
|         100 |      3,61 |           2,35 |           3,65 |   4,18 |
|         500 |     11,02 |           8,82 |          10,99 |  11,70 |
|       1.000 |     19,33 |          17,15 |          19,57 |  19,78 |
|       2.000 |     35,42 |          33,01 |          35,59 |  36,14 |

A busca lê os campos de entrada sem índice persistente. Os resumos não exigiram cópias de esquemas nem leituras de instruções das fontes. Com 500 ferramentas, uma página completa copiou dez esquemas e leu instruções cinco vezes. Só o esquema de roteamento ocupava 51.290 bytes. Ler o índice e uma regra custou 5.742 + 786 bytes e duas chamadas. Cada chamada ainda constrói a entrada com os valores sensíveis ocultos.

![Os bytes de Exposed crescem com o catálogo. A regra de roteamento cabe em um fragmento de 786 bytes.](catalog-scale.svg "Figura 2. O índice raiz levou 4,85 ms e a consulta por ponteiro 3,71 ms. A resposta menor economiza contexto, sem reduzir o tempo de CPU na mesma proporção.")

## Quatro fluxos com dois modelos reais

O GPT-6.2 Sol e o GPT-6 Luna processaram um crédito por cobrança contestada, uma implantação canário, uma conciliação de liquidações e uma mudança de roteamento. Cada fluxo passou por quatro ou cinco grupos em seis operações sequenciais: três leituras e três gravações. Um backend em memória verificou o JSON Schema, a ordem, os identificadores, o contexto do locatário e o recibo anterior. Conferimos os valores gravados à parte. Para passar, era preciso acertar as três gravações, não confirmar alterações inválidas e incluir o último recibo na resposta.

Cada modelo executou cada fluxo uma vez por condição. Com 100 ferramentas usamos uma política compacta; com 500 acrescentamos 80 opções de configuração e mais ferramentas. Os dois endpoints aceitaram 500 funções expostas e também 4.097 funções pequenas de teste. Com 8.192 funções de um campo, o Sol retornou HTTP 400 e o Luna 500. O Luna aceitou 10.001 funções mais curtas sem parâmetros. Não encontramos um limite de quantidade comum a todas as cargas.

Executamos os 64 casos originais em `388064a09`. Na comparação abaixo, substituímos apenas as oito execuções de Grouped Proxy no Sol pelas medições em `5d9a83f83`, correção incorporada pelo [PR #2528](https://github.com/converge-ai-labs/agent-foundation/pull/2528). Os outros 56 resultados permanecem os mesmos.

As 64 execuções passaram, com 192/192 gravações corretas, zero alterações inválidas confirmadas, zero eventos `ModelRetry` e zero erros de esquema. Com 500 ferramentas, Grouped Proxy reduziu o total médio de tokens em relação a Exposed em 88,6% no Sol e 87,5% no Luna. No Sol, o proxy também reduziu a entrada sem cache em 74,5% em relação a Exposed e em 54,9% em relação a Native Deferred.

Ambos leram o índice, solicitaram `RoutingRule` e aplicaram a divisão autorizada de 15% do tráfego com uma verificação de latência. Em Native Deferred, o esquema grande entrou nessa etapa e a entrada do Sol passou de 31.203 para 38.780 tokens.

![Média do total de tokens, entrada sem cache, taxa de acertos e gravações corretas por modelo e tamanho.](workflow-cost.svg "Figura 3. Dynamic consumiu menos tokens nos dois tamanhos. Com 500 ferramentas, Grouped Proxy teve em média 18 requisições no Sol e 18,25 no Luna. Native Deferred usou sete em cada modelo.")

<details>
<summary>Médias por execução dos quatro fluxos</summary>

| Ferramentas | Modelo | Método          |   Inicial |    Entrada |   Em cache | Sem cache |  Saída |      Total | Acertos |
| ----------- | ------ | --------------- | --------: | ---------: | ---------: | --------: | -----: | ---------: | ------: |
| 100         | Sol    | Exposed         | 17.977,25 |  127.997,5 |  122.637,5 |     5.360 | 375,75 | 128.373,25 |  95,81% |
| 100         | Sol    | Native Deferred |     6.767 |     55.944 |  50.175,75 |  5.768,25 |    488 |     56.432 |  89,69% |
| 100         | Sol    | Dynamic         |       386 |     37.578 |     36.236 |     1.342 |    465 |     38.043 |  96,43% |
| 100         | Sol    | Grouped Proxy   |  1.636,75 |  70.692,75 |     64.669 |  6.023,75 | 684,75 |   71.377,5 |  91,48% |
| 100         | Luna   | Exposed         | 17.975,25 |  128.140,5 | 122.656,75 |  5.483,75 | 383,25 | 128.523,75 |  95,72% |
| 100         | Luna   | Native Deferred |  6.781,75 |     56.285 |  49.534,25 |  6.750,75 |    566 |     56.851 |  88,01% |
| 100         | Luna   | Dynamic         |       376 |  37.742,25 |     36.322 |  1.420,25 |    563 |  38.305,25 |  96,24% |
| 100         | Luna   | Grouped Proxy   |  1.635,75 |   67.738,5 |     61.726 |   6.012,5 |  834,5 |     68.573 |  91,12% |
| 500         | Sol    | Exposed         | 96.269,25 |  676.041,5 |  650.949,5 |    25.092 |    366 |  676.407,5 |  96,29% |
| 500         | Sol    | Native Deferred | 30.369,25 |  228.230,5 | 214.041,75 | 14.188,75 | 491,25 | 228.721,75 |  93,78% |
| 500         | Sol    | Dynamic         |    389,25 |  75.606,25 |  74.179,25 |     1.427 |    475 |  76.081,25 |  98,11% |
| 500         | Sol    | Grouped Proxy   |  1.635,25 |  76.717,75 |   70.323,5 |  6.394,25 | 688,75 |   77.406,5 |  91,67% |
| 500         | Luna   | Exposed         | 96.265,75 |  676.126,5 |    651.112 |  25.014,5 | 378,75 | 676.505,25 |  96,30% |
| 500         | Luna   | Native Deferred | 30.386,75 | 228.667,25 | 215.273,25 |    13.394 | 581,25 |  229.248,5 |  94,14% |
| 500         | Luna   | Dynamic         |     379,5 |   79.291,5 |  77.669,75 |  1.621,75 | 588,25 |  79.879,75 |  97,95% |
| 500         | Luna   | Grouped Proxy   |     1.637 |  83.983,75 |  76.760,25 |   7.223,5 | 844,25 |     84.828 |  91,40% |

| Ferramentas | Modelo | Método          | Requisições | Chamadas | Segundos |
| ----------- | ------ | --------------- | ----------: | -------: | -------: |
| 100         | Sol    | Exposed         |           7 |        6 |   23,824 |
| 100         | Sol    | Native Deferred |           7 |       12 | 27,69625 |
| 100         | Sol    | Dynamic         |       11,25 |    10,25 | 27,54025 |
| 100         | Sol    | Grouped Proxy   |       17,75 |    16,75 |    34,81 |
| 100         | Luna   | Exposed         |           7 |        6 |   31,625 |
| 100         | Luna   | Native Deferred |           7 |       12 | 46,63375 |
| 100         | Luna   | Dynamic         |          10 |        9 |   35,806 |
| 100         | Luna   | Grouped Proxy   |          17 |       16 | 56,62225 |
| 500         | Sol    | Exposed         |           7 |        6 |  34,2525 |
| 500         | Sol    | Native Deferred |           7 |       12 | 36,61925 |
| 500         | Sol    | Dynamic         |       11,25 |    10,25 | 27,86325 |
| 500         | Sol    | Grouped Proxy   |          18 |       17 |    37,06 |
| 500         | Luna   | Exposed         |           7 |        6 | 41,15825 |
| 500         | Luna   | Native Deferred |           7 |       12 |  62,8035 |
| 500         | Luna   | Dynamic         |        11,5 |     10,5 | 44,73825 |
| 500         | Luna   | Grouped Proxy   |       18,25 |    17,25 | 61,33025 |

</details>

<details>
<summary>Totais dos quatro fluxos</summary>

| Ferramentas | Modelo | Método          | Inicial |   Entrada |  Em cache | Sem cache | Saída |     Total | Acertos |
| ----------- | ------ | --------------- | ------: | --------: | --------: | --------: | ----: | --------: | ------: |
| 100         | Sol    | Exposed         |  71.909 |   511.990 |   490.550 |    21.440 | 1.503 |   513.493 |  95,81% |
| 100         | Sol    | Native Deferred |  27.068 |   223.776 |   200.703 |    23.073 | 1.952 |   225.728 |  89,69% |
| 100         | Sol    | Dynamic         |   1.544 |   150.312 |   144.944 |     5.368 | 1.860 |   152.172 |  96,43% |
| 100         | Sol    | Grouped Proxy   |   6.547 |   282.771 |   258.676 |    24.095 | 2.739 |   285.510 |  91,48% |
| 100         | Luna   | Exposed         |  71.901 |   512.562 |   490.627 |    21.935 | 1.533 |   514.095 |  95,72% |
| 100         | Luna   | Native Deferred |  27.127 |   225.140 |   198.137 |    27.003 | 2.264 |   227.404 |  88,01% |
| 100         | Luna   | Dynamic         |   1.504 |   150.969 |   145.288 |     5.681 | 2.252 |   153.221 |  96,24% |
| 100         | Luna   | Grouped Proxy   |   6.543 |   270.954 |   246.904 |    24.050 | 3.338 |   274.292 |  91,12% |
| 500         | Sol    | Exposed         | 385.077 | 2.704.166 | 2.603.798 |   100.368 | 1.464 | 2.705.630 |  96,29% |
| 500         | Sol    | Native Deferred | 121.477 |   912.922 |   856.167 |    56.755 | 1.965 |   914.887 |  93,78% |
| 500         | Sol    | Dynamic         |   1.557 |   302.425 |   296.717 |     5.708 | 1.900 |   304.325 |  98,11% |
| 500         | Sol    | Grouped Proxy   |   6.541 |   306.871 |   281.294 |    25.577 | 2.755 |   309.626 |  91,67% |
| 500         | Luna   | Exposed         | 385.063 | 2.704.506 | 2.604.448 |   100.058 | 1.515 | 2.706.021 |  96,30% |
| 500         | Luna   | Native Deferred | 121.547 |   914.669 |   861.093 |    53.576 | 2.325 |   916.994 |  94,14% |
| 500         | Luna   | Dynamic         |   1.518 |   317.166 |   310.679 |     6.487 | 2.353 |   319.519 |  97,95% |
| 500         | Luna   | Grouped Proxy   |   6.548 |   335.935 |   307.041 |    28.894 | 3.377 |   339.312 |  91,40% |

| Ferramentas | Modelo | Método          | Requisições | Chamadas | Segundos | Sucessos | Gravações |
| ----------- | ------ | --------------- | ----------: | -------: | -------: | -------: | --------: |
| 100         | Sol    | Exposed         |          28 |       24 |   95,296 |      4/4 |     12/12 |
| 100         | Sol    | Native Deferred |          28 |       48 |  110,785 |      4/4 |     12/12 |
| 100         | Sol    | Dynamic         |          45 |       41 |  110,161 |      4/4 |     12/12 |
| 100         | Sol    | Grouped Proxy   |          71 |       67 |  139,221 |      4/4 |     12/12 |
| 100         | Luna   | Exposed         |          28 |       24 |    126,5 |      4/4 |     12/12 |
| 100         | Luna   | Native Deferred |          28 |       48 |  186,535 |      4/4 |     12/12 |
| 100         | Luna   | Dynamic         |          40 |       36 |  143,224 |      4/4 |     12/12 |
| 100         | Luna   | Grouped Proxy   |          68 |       64 |  226,489 |      4/4 |     12/12 |
| 500         | Sol    | Exposed         |          28 |       24 |   137,01 |      4/4 |     12/12 |
| 500         | Sol    | Native Deferred |          28 |       48 |  146,477 |      4/4 |     12/12 |
| 500         | Sol    | Dynamic         |          45 |       41 |  111,453 |      4/4 |     12/12 |
| 500         | Sol    | Grouped Proxy   |          72 |       68 |  148,249 |      4/4 |     12/12 |
| 500         | Luna   | Exposed         |          28 |       24 |  164,633 |      4/4 |     12/12 |
| 500         | Luna   | Native Deferred |          28 |       48 |  251,214 |      4/4 |     12/12 |
| 500         | Luna   | Dynamic         |          46 |       42 |  178,953 |      4/4 |     12/12 |
| 500         | Luna   | Grouped Proxy   |          73 |       69 |  245,321 |      4/4 |     12/12 |

</details>

A entrada inicial corresponde à primeira requisição. O total soma entrada e saída; a entrada sem cache desconta as leituras de cache. A taxa de acertos divide as leituras acumuladas pela entrada acumulada. As chamadas incluem buscas do servidor e controles acionados pelo modelo; cada `call_tool` conta uma vez. Medimos a execução do Harness com até quatro fluxos simultâneos. O cache era compartilhado: três das quatro execuções do Luna com 500 ferramentas expostas começaram com 95.872 tokens em cache cada uma.

## Lista estável não garante acerto de cache

A primeira pista foi a diferença entre dois modelos que usavam as mesmas cinco funções. Nas medições originais com 100 e 500 ferramentas, Grouped Proxy atingiu 72,88% e 75,67% de acertos no Sol, com 17,5k e 19,0k tokens de entrada sem cache por execução. No Luna, a taxa ficou entre 91,1% e 91,4%.

Subtraímos da entrada da requisição anterior as leituras de cache da requisição atual. A partir da terceira, `prev_input - curr_cache` deu **exatamente 677 tokens em 126/126 requisições**. A segunda requisição não teve nenhum acerto nas oito execuções (0/8).

O método `get_instructions()` de `ToolSearchSurfaceToolset` retornava as instruções fixas de `tool_search` como uma simples `str`. O Pydantic AI tratava esses 670 tokens como conteúdo dinâmico. Com a configuração abaixo no perfil do Sol, eles ficavam em `instructions` no nível superior e o prefixo de entrada que podia entrar no cache da primeira requisição ficava abaixo de 1.024 tokens:

```python
OpenAIModelProfile(
    openai_responses_stable_instructions_as_input=True,
)
```

O [PR #2528](https://github.com/converge-ai-labs/agent-foundation/pull/2528) marcou as instruções como estáticas com `InstructionPart(..., dynamic=False)`. O mesmo texto passou para a mensagem de sistema inicial. Na nova medição, a segunda requisição teve acertos em 8/8 execuções. A diferença foi de **3 tokens em 135/135 requisições** após a primeira. As taxas do Sol subiram para 91,48% e 91,67% e a entrada sem cache caiu 65,7% e 66,4%. Com 100 ferramentas, dois turnos extras de `discover_tools` elevaram o total médio de 65,4k para 71,4k tokens. Com 500, a média caiu de 79,0k para 77,4k.

É difícil prever o reaproveitamento do cache só pela lista de funções. Na mudança de roteamento com o Sol, o array `tools` de Dynamic passou de 20 para 30 entradas e a requisição seguinte teve 13.032 dos 13.153 tokens de entrada em cache. Nos dois tamanhos, Dynamic alcançou 96,4%–98,1% no Sol e 96,24%–97,95% no Luna, com a menor entrada sem cache: 1,3k–1,6k por execução.

Com 500 ferramentas, Dynamic teve em média 11,25 requisições no Sol e 11,5 no Luna, contra 18 e 18,25 com Grouped Proxy. As idas e voltas extras serviram para encontrar ferramentas e inspecionar definições, inclusive o ramo de `$defs` necessário para a mudança de roteamento.

Use [Grouped ToolSearch](/docs/pt-BR/a13n-harness/tool-search/) quando o catálogo enviado ao provedor precisar ser pequeno ou o modelo só precisar de um ramo de um esquema grande. Se o provedor puder buscar e retornar uma chamada tipada na mesma resposta, compare as idas e voltas e a entrada sem cache além do total de tokens.
