---
title: Como um ambiente de execução roda um comando
description: Acompanhe um script Python desde a chamada de ferramenta no Harness até o processo em execução. Veja como o envd captura a saída e o que permanece quando a sessão termina.
date: '2026-11-24'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

No [artigo anterior](/blog/pt-BR/how-agents-use-execution-environments/), o modelo examinou um CSV de vendas e escreveu um script para somar as vendas de cada mês. Em seguida, o Harness executou `python analyze.py` em `/workspace`. O script leva alguns minutos. Enquanto isso, o modelo pode conferir os requisitos do relatório e depois voltar para buscar o gráfico.

Iniciar o script e verificar o resultado são duas chamadas de ferramenta distintas. Enquanto o modelo lê o template do relatório, quem acompanha o processo do Python na máquina de destino e coleta sua saída? Neste exemplo, quem faz isso é o envd.

## Por que precisamos do envd?

Os dados de vendas e o script de análise ficam em `/workspace` na máquina de destino. O Harness precisa ler os arquivos e iniciar o Python nessa máquina, além de obter os resultados de volta. O [Envd](/docs/a13n-envd/), serviço de execução do a13n, roda na máquina de destino ou dentro do sandbox. Ele oferece ao Harness uma interface comum para trabalhar com arquivos e processos em diferentes máquinas.

Para gerar o relatório de vendas, o envd tem quatro funções.

- **Ler e gravar arquivos.** O Harness pode usar o envd para ler o cabeçalho de `sales.csv`, salvar o script do modelo como `analyze.py` e recuperar o arquivo `chart.png` gerado pelo script.
- **Iniciar e gerenciar processos.** O envd inicia o comando no diretório de trabalho solicitado. O Harness pode consultar um processo em segundo plano, esperar que ele termine ou pedir ao envd que o interrompa se a tarefa for cancelada.
- **Capturar a saída dos comandos.** O envd registra a saída padrão e o erro padrão separadamente. O modelo pode voltar depois para ler as mensagens de progresso do script ou descobrir por que o Python falhou.
- **Gerenciar sessões e seus recursos.** O envd acompanha os processos e a saída de cada sessão de execução. Quando a sessão é encerrada ou expira, o envd interrompe os processos ativos e remove os registros dos comandos e a saída temporária.

![O envd conecta os arquivos do workspace, um comando Python em execução, os fluxos de saída separados e a sessão à qual pertencem os recursos temporários.](envd-capabilities.svg "Figura 1. O que o envd gerencia na máquina de destino durante a análise de vendas.")

Uma **sessão de execução** agrupa operações de um único responsável, em geral ao longo de uma ou mais execuções do agente na mesma thread. Cada sessão tem um diretório de trabalho padrão e mantém um registro dos processos que inicia e da saída que produzem.

Uma **execução (run)** corresponde a uma rodada do agente e pode envolver várias chamadas de ferramentas. Uma sessão pode abranger várias execuções. Quando uma execução termina normalmente, o Harness deixa de usar a sessão, e o envd pode mantê-la disponível. O encerramento explícito ou a expiração da sessão dispara a limpeza de todos os recursos da sessão.

## Como uma chamada de ferramenta chega ao envd?

Uma opção é executar o envd como servidor HTTP. Quando o modelo pede para executar um comando, o Harness verifica se o ambiente atual permite a operação. Em seguida, o adaptador do ambiente usa o cliente do envd para enviar uma requisição HTTP com o identificador da sessão. O envd usa o identificador para localizar a sessão, inicia o comando nela e devolve o resultado na resposta HTTP.

![O Harness verifica o acesso ao shell e envia process.start via HTTP. Antes de iniciar o comando, o envd registra o comando e os dois pipes de saída na sessão. Depois, retorna uma referência.](command-request.svg "Figura 2. Inicialização do Python em segundo plano. Antes mesmo de o programa rodar, o processo e sua saída já pertencem à sessão.")

Na mesma máquina, o Harness e o envd também podem se comunicar pela entrada e pela saída padrão. Uma máquina remota pode abrir uma conexão WebSocket reversa para receber requisições. Os três meios de transporte oferecem as mesmas operações para iniciar comandos e consultar processos.

## Como um comando se torna um processo?

O envd prepara o comando com o diretório de trabalho e a configuração do shell informados na requisição. O diretório de trabalho determina como os caminhos relativos são resolvidos. O Python procura `analyze.py` em `/workspace`. Quando o script chama `open("sales.csv")`, o arquivo aberto é `/workspace/sales.csv`.

Antes que o shell execute o comando, o envd verifica se o diretório está acessível e se há capacidade para mais um processo. Ele registra a execução na sessão, reserva espaço para a saída padrão e o erro padrão e conecta um pipe a cada fluxo. Agora o shell pode iniciar o Python, que lê o CSV e soma as vendas.

Essa ordem importa até para um script que roda por uma fração de segundo. Se faltar a biblioteca que gera o gráfico, o Python pode encerrar logo no primeiro `import`. A essa altura, o envd já está acompanhando o processo e lendo a saída. Assim, o Harness consegue obter tanto o código de saída quanto o erro que indica qual biblioteca está faltando.

## Quem acompanha um processo em segundo plano?

O envd pode executar um comando em primeiro plano ou iniciá-lo em segundo plano. Em primeiro plano, a chamada espera o comando terminar e retorna o status e a saída. Em segundo plano, a chamada retorna uma referência ao processo assim que o envd confirma que o programa iniciou. Os dois modos permitem rodar o mesmo comando no mesmo diretório, e o envd acompanha o processo em ambos.

Suponha que a chamada de ferramenta retorne enquanto o Python ainda está somando as vendas de janeiro. O modelo pode usar uma ferramenta de arquivos para conferir quais unidades monetárias o template do relatório exige. Na próxima chamada à ferramenta de espera, o Harness usa a referência para localizar a mesma execução. Se o script ainda estiver rodando, o Harness pode aguardar. Quando ele terminar, o Harness poderá obter o status de término e a saída.

## Para onde vai a saída enquanto o modelo está ocupado?

Suponha que o script imprima uma mensagem de progresso ao concluir o cálculo de cada mês. Mesmo quando o Harness está ocupado com outra tarefa, o envd continua lendo a saída padrão e o erro padrão e acrescenta os dados de cada fluxo a um arquivo temporário próprio. Um pipe do sistema operacional tem capacidade limitada. Se ninguém ler os dados e o pipe ficar cheio, o Python pode bloquear na próxima gravação. Ao esvaziar os pipes durante a execução, o envd permite que o script continue avançando.

![Duas mensagens de progresso de nove bytes em stdout e stderr vazio. O Harness pode ler a segunda mensagem a partir do byte nove enquanto a posição em stderr ainda é zero.](command-output.svg "Figura 3. A segunda leitura de stdout começa no byte nove, logo após a primeira mensagem e sua quebra de linha.")

O Harness pode ler um trecho da saída salva, guardar a posição e retomar a leitura desse ponto na próxima chamada. Para saídas curtas, a prévia retornada quando o comando termina costuma bastar. Para mensagens de erro mais longas, o Harness pode continuar a leitura. Cada fluxo tem um limite de tamanho. Se um deles ultrapassar o limite, o envd encerra o comando, preserva os bytes já armazenados e marca a saída como incompleta.

## O que permanece depois que o script termina?

Quando o script termina com sucesso, o Harness pode obter o código de saída, ler o log e usar uma ferramenta de arquivos para abrir `/workspace/chart.png`. O código de saída informa ao Harness como o comando terminou. O log ajuda a diagnosticar problemas nos dados. O gráfico é o arquivo que o usuário pediu.

Os registros dos processos e os logs continuam disponíveis para consulta depois que o comando termina. Quem fez a chamada pode liberá-los quando não precisar mais deles. O envd também remove periodicamente os registros de execuções concluídas que ficaram sem uso. Quando a capacidade está perto do limite, o envd primeiro limpa o histórico que já pode descartar. Se ainda faltar espaço, ele recusa a inicialização do novo comando e mantém os processos que estão funcionando normalmente.

Se a conexão cair por alguns instantes enquanto o Python desenha o gráfico, o script pode continuar rodando. Enquanto a sessão original for válida, o Harness pode se reconectar e verificar se o Python ainda está trabalhando ou se já salvou o arquivo.

Quando a aplicação encerra a sessão ou a sessão expira, o envd começa a interromper os processos que ainda gerencia e a remover a saída temporária e os registros deles. Um gráfico salvo em um diretório de trabalho persistente sobrevive à limpeza da sessão. O tempo que ele permanece disponível depende da vida útil do armazenamento usado pelo diretório.

![O modelo lê o template do relatório enquanto o Python soma as vendas. Depois, o Harness confere o gráfico. O encerramento da sessão remove o registro do processo e os logs, mas o gráfico permanece no armazenamento persistente.](background-lifetime.svg "Figura 4. O retorno da chamada de ferramenta, o término do Python e o encerramento da sessão ocorrem em três momentos distintos da mesma análise.")
