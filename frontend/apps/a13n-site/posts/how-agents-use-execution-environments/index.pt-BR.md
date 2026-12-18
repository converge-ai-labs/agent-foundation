---
title: Como os agentes usam ambientes de execução
description: Como o Harness combina o contexto do ambiente, as ferramentas e o retorno da execução para que os agentes trabalhem com arquivos, executem programas e concluam tarefas.
date: '2026-11-17'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

Um usuário pede a um agente que analise um arquivo CSV, identifique tendências nas vendas mensais e gere um gráfico. No [artigo anterior](/blog/pt-BR/where-agents-run-their-commands/), vimos onde esse trabalho pode acontecer: na máquina local, em um sandbox ao lado do agente ou em um ambiente de execução separado.

Agora, suponha que a aplicação já tenha escolhido um ambiente e colocado o CSV no diretório de trabalho dele. Como o agente usa esse ambiente na prática?

O modelo precisa saber onde está o arquivo e quais operações estão disponíveis. Em seguida, precisa de ferramentas para ler e gravar arquivos, executar programas e obter os resultados.

No [a13n Harness](/docs/a13n-harness/), três partes trabalham em conjunto: o contexto informa ao modelo quais ambientes estão disponíveis, as ferramentas definem as operações permitidas e o Harness encaminha as chamadas de ferramentas ao ambiente escolhido para executá-las.

## O que o Harness informa ao modelo

O Harness fornece as informações necessárias para agir por meio do contexto do ambiente e das ferramentas.

O contexto descreve o que está ao alcance da execução atual: nomes dos ambientes, caminhos raiz, ambiente padrão, operações permitidas e o que se sabe sobre a disponibilidade de cada ambiente. O Harness gera esse contexto a partir do conjunto atual de ambientes e o atualiza quando o conjunto muda.

As definições das ferramentas descrevem as operações e seus parâmetros. Cada conjunto de ferramentas também traz instruções: como um caminho seleciona um ambiente, como ler um arquivo e como aguardar um comando ou consultar sua saída. As ferramentas de arquivos, shell e desktop trazem orientações específicas para suas operações.

Na tarefa com o CSV, o usuário ou a aplicação indica o arquivo de entrada. O contexto informa ao modelo quais ambientes estão disponíveis e como fazer referência a eles. As ferramentas de arquivos e comandos oferecem as operações para ler os dados e executar a análise.

![No Harness, o contexto e as ferramentas conectam o modelo ao ambiente selecionado.](context-tools-execution.svg "Figura 1. O Harness fornece contexto e ferramentas, encaminha as operações e devolve informações sobre a execução.")

## Por que combinar acesso ao shell com ferramentas específicas?

Uma das primeiras decisões é se o modelo terá acesso apenas ao shell ou se também contará com ferramentas específicas.

- **Só o shell.** O modelo usa comandos para ler arquivos, editar código e executar programas. Há menos interfaces de ferramentas, e os programas de linha de comando existentes oferecem bastante flexibilidade. O modelo também precisa montar os comandos e lidar com argumentos, caracteres de escape e formatos de saída. As permissões ficam mais complexas: para permitir apenas a leitura de arquivos, por exemplo, é preciso controlar o que os comandos de shell de fato conseguem fazer.
- **Shell e ferramentas específicas.** Ao lado de uma interface geral de comandos, há operações próprias para ler arquivos, editar texto e controlar processos. O modelo pode indicar diretamente um caminho, um intervalo de linhas ou o texto a substituir. A aplicação também pode conceder acesso por operação. O custo é manter mais ferramentas e administrar a sobreposição de funções para que a escolha continue simples.

O Harness adota a segunda abordagem. Com acesso ao shell, o modelo pode executar scripts, chamar programas de linha de comando e combinar operações. As ferramentas específicas oferecem interfaces consistentes para tarefas comuns, como ler parte de um arquivo, fazer uma substituição exata de texto, aguardar um processo ou interagir com um desktop.

Há duas razões principais para essa escolha. Primeiro, parâmetros e resultados explícitos permitem que o modelo expresse a operação diretamente e que o Harness verifique a permissão correspondente. Segundo, cada tarefa exige recursos diferentes. Uma aplicação pode oferecer apenas ferramentas de leitura de arquivos para uma pesquisa e liberar o shell quando uma tarefa exigir a execução de um script de análise. O Harness monta o conjunto de ferramentas disponíveis com base nos recursos do ambiente, nas permissões por operação e na configuração da aplicação.

Para analisar o CSV, o modelo pode usar as ferramentas de arquivos para examinar os dados e escrever um script, executar o Python pelo shell, acompanhar a execução com as ferramentas de processos e conferir o gráfico com as de arquivos. As interfaces são as mesmas, seja qual for a tecnologia usada pelo backend: APIs locais, Docker ou um provedor como E2B, Modal ou Daytona.

## Como uma chamada chega ao ambiente certo

A [documentação dos ambientes de execução](/docs/environments/) descreve o ciclo de vida do ambiente de destino que o Harness seleciona para cada chamada.

Depois que o modelo escolhe a ferramenta e os argumentos, o Harness envia a chamada ao ambiente de execução correspondente.

O primeiro passo é selecionar o destino. A aplicação define quais ambientes a tarefa pode acessar, e o Harness fornece ao modelo os nomes e caminhos raiz desses ambientes. Nas operações com arquivos, o caminho do arquivo determina o ambiente. Nos comandos, o diretório de trabalho ou o nome do ambiente pode indicar o destino. Se nenhum dos dois for informado, o Harness usa o ambiente padrão configurado pela aplicação.

Em seguida, o Harness verifica se o ambiente selecionado permite a operação e, se necessário, prepara o ambiente e a conexão. Por exemplo, quando o modelo pede para executar um script em um diretório de trabalho, o Harness verifica se o ambiente indicado pelo diretório permite executar comandos. A conexão pode ser estabelecida no primeiro uso. Para ambientes já prontos, as interfaces são as mesmas.

Por fim, o Harness encaminha a operação ao backend. Um backend local pode chamar APIs do sistema operacional. Um backend remoto pode usar o SDK de um provedor ou um serviço de execução que roda no ambiente de destino. É no ambiente selecionado que os arquivos são lidos, os scripts são executados e os gráficos são salvos. O modelo recebe o status e a saída no resultado da ferramenta.

O modelo escolhe as operações e os argumentos. O Harness seleciona o destino, verifica as permissões e encaminha a chamada. O ambiente de execução fornece os recursos de processamento e armazenamento.

## Como obter os resultados e continuar a tarefa

Um script de análise pode terminar rapidamente ou levar vários minutos. Para atender a diferentes cargas de trabalho, os ambientes podem oferecer execução em primeiro plano e inicialização em segundo plano. O [SDK JavaScript do E2B](https://github.com/e2b-dev/E2B/blob/main/packages/js-sdk/src/sandbox/commands/index.ts), por exemplo, oferece as duas opções:

- **Execução em primeiro plano:** a chamada aguarda o término do comando e retorna o resultado. É uma opção prática para operações curtas.
- **Inicialização em segundo plano:** a chamada retorna uma referência ao comando enquanto o programa continua rodando no ambiente. Quem fez a chamada pode receber logs por callbacks de saída e chamar `wait()` para aguardar o término e obter o resultado. Essa opção atende bem a tarefas mais longas e programas que devem continuar em execução.

O Harness disponibiliza esses recursos por meio de ferramentas. Quando o modelo chama `shell_exec` em um ambiente com controle de processos, o Harness aguarda um breve intervalo inicial. Se o comando terminar nesse intervalo, o Harness retorna o resultado. Caso contrário, retorna uma referência à execução e o status atual para que o modelo possa acompanhar o comando com ferramentas como `shell_wait`. O modelo usa a mesma ferramenta de comandos nos dois casos, sem precisar escolher de antemão se quer executar em segundo plano.

![Um comando curto retorna o resultado final. Um mais longo retorna uma referência enquanto o mesmo programa continua rodando.](command-waiting.svg "Figura 2. Em ambientes com controle de processos, shell_exec aguarda um breve intervalo antes de retornar o resultado final ou uma referência à execução.")

Se o backend só oferece execução em primeiro plano, a chamada ao backend aguarda o término do comando. A política de execução de ferramentas da aplicação também influencia a decisão do Harness de manter ou não o modelo à espera desse resultado.

Assim, comandos curtos podem retornar o resultado em uma única chamada, enquanto os mais longos continuam disponíveis para acompanhamento. Quando a execução paralela é permitida, o agente pode adiantar outras tarefas independentes enquanto o comando roda.

O resultado da ferramenta precisa incluir o status da execução e a saída. O status indica ao modelo se o programa ainda está rodando, terminou ou falhou. A saída traz os resultados da análise ou os detalhes do erro. Juntos, eles orientam a próxima ação.

## Da leitura do CSV à entrega do gráfico

Vamos reunir essas etapas na tarefa original: analisar as vendas mensais e gerar um gráfico. Suponha que a aplicação tenha colocado `sales.csv` no ambiente selecionado, informado `/workspace/sales.csv` como caminho de entrada e concedido permissões para ler e gravar arquivos, executar comandos e controlar processos.

1. **Fornecer contexto e ferramentas.** O Harness informa o nome do ambiente, o caminho raiz, as operações permitidas e a disponibilidade, além de fornecer as ferramentas de arquivos e shell pertinentes e suas instruções. O modelo consegue identificar a qual ambiente `/workspace` se refere e como ler arquivos, executar comandos e acompanhar um processo.

2. **Examinar os dados e preparar um script.** O modelo usa uma ferramenta de arquivos para ler o cabeçalho e algumas linhas do CSV e confirmar os nomes e formatos reais dos campos de data e vendas. Em seguida, escreve `/workspace/analyze.py` para agregar as vendas por mês e gerar o gráfico. O conteúdo do arquivo vem dos resultados das ferramentas. O contexto do ambiente informa como acessá-lo.

3. **Executar no ambiente selecionado.** O modelo chama `shell_exec` com `/workspace` como diretório de trabalho e `python analyze.py` como comando. O Harness seleciona o destino a partir do caminho, verifica a permissão, prepara uma conexão se necessário e encaminha a chamada. O script usa a CPU do ambiente para processar os dados e o sistema de arquivos para ler o CSV e salvar o gráfico.

4. **Acompanhar o estado da execução.** Se o script terminar rápido, o modelo recebe o resultado imediatamente. Se ainda estiver rodando, o Harness retorna uma referência à execução, e o modelo usa `shell_wait` para aguardar e obter a saída. Se a execução indicar que um campo tem formato inválido, o modelo pode examinar os dados relevantes, revisar o script e executá-lo novamente. O status e as informações recebidas orientam cada decisão.

5. **Conferir e entregar o resultado.** Depois que o script termina com sucesso, o modelo usa uma ferramenta de arquivos para examinar o gráfico e verificar se os meses, valores e rótulos atendem ao pedido. Em seguida, explica as tendências de vendas e entrega o gráfico pelo mecanismo de exibição ou download de arquivos da aplicação.

![Etapas numeradas da análise do CSV que conectam o LLM, o contexto e as ferramentas do Harness ao sandbox onde o script roda.](csv-workflow.svg "Figura 3. Do contexto ao gráfico verificado: as decisões do modelo viram chamadas de ferramentas, e os resultados da execução orientam a próxima decisão.")

Ao longo do processo, o modelo escolhe a próxima ação com base na tarefa e nos resultados da execução. O Harness fornece contexto e ferramentas de forma consistente e encaminha as chamadas ao ambiente selecionado. O ambiente faz os cálculos e as operações com arquivos. Essa sequência de chamadas e retornos permite concluir a análise.

Neste artigo, vimos como essas peças se encaixam do ponto de vista de quem faz as chamadas. No próximo, vamos olhar por dentro do ambiente de execução: como ele recebe requisições, executa comandos, trata a saída e gerencia os recursos criados por essas operações.
