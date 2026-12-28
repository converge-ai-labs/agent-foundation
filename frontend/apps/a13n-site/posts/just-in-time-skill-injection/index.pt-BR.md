---
title: Agent Skills e injeção de skills sob demanda
description: O a13n usa gatilhos em SKILL.md para pausar uma chamada e revisar o procedimento. A entrega inline reduziu o total de tokens em 88–90% em testes com um catálogo de 1.000 skills.
date: '2026-12-11'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

O catálogo de skills de um agente deve poder crescer sem que o prompt cresça junto. O a13n vincula skills a uma execução, define separadamente o catálogo que aparece nas instruções do modelo e entrega os procedimentos relevantes na hora de usá-los. Se uma chamada aciona uma skill que o modelo ainda não leu, o a13n pausa o envio enquanto o modelo ainda pode rever os argumentos.

## Vincule o catálogo e mostre uma lista reduzida

Um agente pessoal pode ter centenas de procedimentos para os aplicativos e projetos com que trabalha. Um agente corporativo pode ter milhares, distribuídos entre equipes, ambientes e fornecedores. Quando as instruções incluem o nome e a descrição de cada skill, cada nova entrada aumenta o prompt até para solicitações sem relação com ela. O cache pode reduzir o custo dessa entrada repetida, mas ela continua ocupando espaço no contexto do modelo.

`RunBindings.skill_selection` seleciona o catálogo vinculado. `SkillCatalogExposure` controla o que aparece nas instruções do sistema: `all` mostra o catálogo, `none` o oculta, `untriggered` mostra apenas as skills sem gatilhos ativos e `selected` mostra uma lista definida explicitamente. Por padrão, vale a declaração de cada `SKILL.md`, de modo que `expose-in-instructions: false` oculta uma entrada. Uma entrada oculta não consome tokens do catálogo no prompt inicial e mantém a via de leitura e as permissões habituais.

## Revise a operação antes de executá-la

Uma skill pode declarar até 128 regras de acionamento nos metadados iniciais de `SKILL.md`. Basta que uma delas se aplique. A configuração do agente define `trigger_override` como `inherit`, `none`, `replace` ou `append`. O limite de 128 regras vale para o resultado final. O Service pode substituir a política de skills de uma execução. Os quatro tipos de gatilho associam procedimentos às interfaces que o agente já usa:

- `shell` verifica o nome literal do executável, sem o caminho, seguido de até quatro tokens literais do início do subcomando. Wrappers como `sh`, `bash`, `sudo`, `npx` e `uv` não são executáveis válidos para esse gatilho.
- `path` compara o alvo de uma operação de arquivo com um caminho concreto ou um padrão glob ancorado no ponto de montagem identificado.
- `tool` verifica o ID canônico da ferramenta ou um prefixo explícito de namespace, como `mcp/linear/*`.
- `tool_group` abrange todo um grupo nomeado do Tool Search, inclusive chamadas encaminhadas pelo proxy.

Após a validação nativa dos argumentos, o Harness verifica as skills aplicáveis antes de avaliar políticas, solicitar aprovação humana ou executar a ferramenta. Uma proibição explícita tem prioridade e impede que a verificação revele qualquer skill. Se o modelo ainda não leu uma skill acionada, o resultado da ferramenta informa `code: skill_review_required` e `executed: false` sem descontar uma tentativa da ferramenta. A mensagem diz que “a chamada não está necessariamente errada”: o modelo pode consultar o procedimento e repetir, alterar ou abandonar a chamada.

`reject` retorna os caminhos dos arquivos `SKILL.md` a ler. `reject_and_inline` pode entregar o documento completo no checkpoint quando exatamente uma skill se aplica e o texto cabe nos limites do resultado e de bytes (8 KiB por padrão, até 20.000 bytes). Nos dois modos, as regras de autorização existentes determinam o que pode ser executado. A revisão da skill dá ao modelo a chance de corrigir a operação, sem conceder permissões nem validar os dados de negócio.

Isso é útil quando uma rodada extra do modelo custa pouco em comparação com uma chamada errada. Uma solicitação válida de geração de mídia pode iniciar uma renderização cobrada com dimensões ou predefinições incorretas. CLIs de publicação podem aceitar o perfil de implantação errado, e ferramentas especializadas ou comerciais podem exigir convenções específicas da equipe. Gatilhos de arquivo podem apresentar regras de design ou produto antes que o agente edite os arquivos sujeitos a elas.

![As skills vinculadas alimentam separadamente a composição das instruções e a verificação dos gatilhos. Skills ainda não lidas pausam a chamada após a validação dos argumentos e antes da avaliação de políticas, da aprovação e da execução.](preflight-gate.svg "Figura 1. Os dois modos de entrega pausam a chamada. Na decisão seguinte, o modelo pode consultar o procedimento lido em arquivo ou recebido diretamente no checkpoint.")

Este cabeçalho de `SKILL.md` reconhece `make site-build` e mantém a skill fora das instruções iniciais.

```yaml title=".agents/skills/site-build/SKILL.md"
---
name: site-build
description: Validate the public site build.
expose-in-instructions: false
triggers:
  - shell: [make, site-build]
---
```

Uma negativa explícita tem precedência. Se uma chamada apta a prosseguir coincide com uma skill ainda não lida, `reject` indica o caminho de leitura e `reject_and_inline` pode incluir o procedimento na mesma pausa. Depois da leitura, a nova chamada ainda passa pela política da ferramenta e pelas verificações de aprovação.

[MCP, Agent Skills e ACP (em inglês)](/blog/mcp-vs-skills-vs-acp/) mostra onde essa etapa entra em uma revisão de pull request com acesso somente de leitura.

## Verifique o que o modelo ainda consegue ver

O Harness determina o que já foi revisado a partir da solicitação exata preparada e enviada ao modelo principal. Cada comprovante `_SkillPage` identifica a origem e a revisão do documento, registra o intervalo de linhas retornado e `eof` e inclui um hash SHA-256 do texto. O texto ainda precisa constar no resultado da ferramenta com esse mesmo hash. O documento conta como lido quando os intervalos verificados de uma mesma revisão cobrem, sem lacunas, do deslocamento `0` até o fim do arquivo.

Se a compactação ou um filtro do histórico remover ou substituir esse texto, a próxima chamada que acionar a skill poderá pausar de novo. Os checkpoints com texto incorporado definem `COLD_START_RETENTION_METADATA_KEY` como `"preserve"` para que o filtro de inicialização a frio possa mantê-los. Um lote de chamadas paralelas usa o contexto visível na solicitação que o gerou: ler uma skill em paralelo com uma chamada que produz efeitos colaterais não dispensa essa chamada do checkpoint.

Chamadas diretas, destinos de encaminhamento e CodeAct passam pela mesma revisão. Uma chamada adiada e aprovada sem mudanças nos argumentos mantém a verificação prévia. Mudar os argumentos pode acionar outra skill e exigir revisão. Por padrão, um mecanismo de proteção por execução deixa de pausar as chamadas por causa de uma mesma skill depois de quatro bloqueios. As verificações habituais de permissão e execução continuam valendo.

## Otimize a busca por correspondências e a inicialização separadamente

O Harness adota um limite padrão de 2.048 skills e aceita até 10.000. Pelo parâmetro `A13N_CONTROL__MAX_AGENT_SKILLS`, o Service aplica os mesmos limites padrão e máximo à seleção conjunta de skills do workspace e integradas. O Service pode montar o catálogo a partir dos manifestos de revisões fixadas e sincronizar os pacotes ao abrir o ambiente. A sincronização a frio mantém no máximo oito arquivos ZIP por lote.

O Harness cria um índice invertido imutável para IDs exatos, prefixos de namespace, grupos do Tool Search e executáveis de shell. A busca por caminho ainda percorre as regras de arquivo, com os padrões glob associados aos pontos de montagem e compilados de antemão. No [benchmark de busca do PR #2243](https://github.com/converge-ai-labs/agent-foundation/pull/2243), a construção do índice levou 88,6, 155,6 e 374,9 ms com 1.000, 2.000 e 5.000 skills, respectivamente (Intel Core i5-12450H, Python 3.13.7). As consultas por ID exato, prefixo e grupo ficaram em torno de 2,5–2,9 µs, até cerca de 3.810 vezes mais rápidas que a varredura linear com 5.000 skills. A busca por comando de shell levou 10,4–11,8 µs (cerca de 857 vezes mais rápida com 5.000 skills) e a busca por arquivo, 0,5–2,4 ms (cerca de 191 vezes mais rápida com 5.000).

Com um catálogo totalmente oculto fornecido pelo Environment, a opção `preparation="background"` permite descobrir e indexar as skills em paralelo com a inferência. A primeira decisão sobre ferramentas aguarda o fim da preparação. Uma execução só de texto pode terminar e cancelar o trabalho desnecessário. Com 5.000 entradas no manifesto, um atraso simulado de 100 ms na varredura e um modelo simulado, a mediana do tempo até iniciar a primeira solicitação ao modelo caiu de 2.090,9 ms com preparação antecipada para 11,4 ms em segundo plano.

![Tempos de busca em escala logarítmica para varredura linear e índice imutável com 1.000, 2.000 e 5.000 skills, além das medições de inicialização com preparação antecipada e em segundo plano.](trigger-scaling.svg "Figura 2. O índice elimina a varredura do catálogo nas consultas por ferramenta canônica, grupo e executável. Os padrões glob compilados reduzem o custo de percorrer as regras de arquivo.")

## Como os modelos se saíram com 1.000 skills

Testamos o GPT-6.2 Sol e o GPT-6 Luna em fluxos operacionais que combinavam renderização de mídia, lançamentos em etapas, exportações para conciliação e chamadas a sistemas de conformidade e chamados. Usamos modelos reais e backends de teste instrumentados nas ferramentas para diferenciar uma chamada proposta de uma operação executada e de uma alteração inválida efetivada. Nos testes com 125, 255 e 1.000 skills, ocultar o catálogo reduziu a entrada da primeira solicitação de 9,4 mil para 2,7 mil (−71%), de 16,9 mil para 2,7 mil (−84%) e de 75,7 mil para 2,8 mil tokens (−96,3%). Os fluxos também variaram conforme o tamanho do catálogo.

Com 1.000 skills, a referência com catálogo totalmente visível teve bons resultados: cada modelo passou nas 4/4 execuções e concluiu as 18/18 entregas. O Sol usou, em média, 606,7 mil tokens no total, 80,1 mil tokens de entrada sem contar leituras de cache e 7,8 chamadas ao modelo, em 42,5 s por execução. O Luna registrou 1,129 milhão de tokens no total, 81,7 mil de entrada sem contar leituras de cache e 14,5 chamadas, em 87,4 s. Com quase o dobro de chamadas, o Luna carregou o mesmo prefixo extenso por mais turnos: seu consumo total foi 1,86 vez o do Sol, com a maior parte da entrada exposta atendida pelo cache.

Ocultar o catálogo sem exigir revisão eliminou um caminho que funcionava para encontrar as skills. O Luna leu 0 das 18 instâncias de skills aplicáveis, passou em 0/4 execuções, concluiu 0/18 entregas e efetivou duas renderizações faturáveis fora da política no backend de teste. O Sol encontrou as skills pela busca no workspace e passou nas 4/4 execuções, mas também efetivou duas renderizações fora da política, com médias de 121,6 mil tokens e 84,1 s. Os artefatos finais corretos não desfizeram essas operações.

Com `reject_and_inline`, ambos passaram nas 4/4 execuções e concluíram as 18/18 entregas sem efetivar nenhum efeito colateral inválido. O total médio caiu de 606,7 mil para 63,2 mil tokens no Sol (−89,6%) e de 1,129 milhão para 140,6 mil no Luna (−87,6%). A entrada sem leituras de cache caiu 82,4% e 61,4%, respectivamente. O tempo médio decorrido do Luna caiu de 87,4 s para 74,6 s. O Sol usou menos tokens, mas levou 55,7 s contra 42,5 s com o catálogo visível. O consumo e os tempos foram medidos nas condições de cache e transporte observadas.

![Total de tokens e entregas para os dois modelos em quatro políticas com 1.000 skills, além da contagem de tokens da primeira solicitação nos três tamanhos de catálogo.](model-comparison.svg "Figura 3. A entrega no próprio resultado da ferramenta igualou o número de entregas da referência com catálogo visível nos dois modelos. A configuração em que o Luna usou menos tokens, com catálogo oculto e sem revisão obrigatória, não produziu entregas.")

Os traces mostram onde a revisão ajudou. Com 1.000 skills, ela barrou uma chamada de renderização feita por adivinhação antes de dispará-la. A chamada corrigida usou os parâmetros aprovados. Com 255 skills, as oito solicitações de chamados com fila e chave incorretas retornaram `executed: false` e deram certo na nova tentativa. O escopo do gatilho determina quais chamadas passam pelo checkpoint: `shell: [media-gen]` cobre subcomandos inventados, como `generate`, que `shell: [media-gen, render]` não alcança.

O modo `reject`, que retorna só o link, também foi útil: o Sol passou nas 4/4 execuções com 87,7 mil tokens, e o Luna passou em 3/4 e concluiu 16/18 entregas com 109,5 mil tokens. As entregas que faltaram no Luna se deveram a um erro de agregação após a leitura do procedimento de exportação. Com o texto no próprio resultado, o Sol usou os cinco procedimentos de release sem chamadas extras a `view` nesses fluxos. Nos testes com 1.000 skills, o Sol consumiu 28% menos tokens no total por execução do que no modo `reject`. O Luna voltou a abrir os documentos já incluídos e gastou mais tokens do que com `reject`, mas concluiu uma execução a mais e ainda economizou 87,6% em relação ao catálogo visível.

O que entra no prompt determina o que o modelo consegue descobrir de início. A posição dos gatilhos define quando ele precisa parar e revisar o procedimento. Dê ao modelo informações concisas para localizar as ferramentas de que precisa, associe instruções específicas às operações correspondentes e deixe a própria ferramenta validar o trabalho.

A etapa de revisão foi introduzida no [PR #2233](https://github.com/converge-ai-labs/agent-foundation/pull/2233). Para configurá-la, consulte o [guia de skills do Harness](/docs/a13n-harness/skills/) e o [guia de skills do Service](/docs/a13n-service/skills/).
