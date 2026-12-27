---
title: Desempenho de agentes em execuções longas
description: Como controlamos o custo de ler e salvar conversas longas no Agent Foundation, compartilhamos o banco de dados e as conexões remotas entre tarefas e aproveitamos a espera pelas ferramentas para compactar o contexto.
date: '2026-12-26'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

A cada passo, um agente costuma acrescentar só alguns registros no fim da conversa. A maneira mais simples de salvá-los é gravar o histórico inteiro de novo. Se cada passo acrescentar mais ou menos o mesmo volume de dados, dobrar o número de passos da tarefa quase quadruplica o volume total de dados gravados.

No Agent Foundation, podemos resumir o início da conversa para abrir espaço para a próxima solicitação ao modelo. Mas o usuário ainda precisa consultar a saída original das ferramentas. E, para retomar a execução, precisamos saber quais chamadas já retornaram e quais ainda aguardam confirmação. O contexto do modelo tem um limite. O histórico que o ambiente de execução precisa guardar pode ser bem mais longo.

Nos últimos tempos, dedicamos bastante trabalho a limitar a quantidade de histórico que cada passo precisa processar. Quando várias tarefas rodam juntas, precisamos considerar também como elas afetam umas às outras. Gravar um checkpoint ocupa uma conexão com o banco de dados por pouco tempo. Se dezenas de tarefas salvarem seus resultados de uma vez, outra pode não conseguir renovar sua concessão a tempo. Da mesma forma, vários fluxos de arquivos na mesma conexão afetam o tempo de espera de uma pequena mensagem de controle.

## Como armazenamos e lemos conversas longas

O [checkpoint](/blog/pt-BR/agent-memory-and-durable-execution/) registra de onde o agente pode retomar a execução. No Harness UI local, o mesmo checkpoint tem referências separadas para o estado da execução e para o histórico que aparece na tela. Ao abrir a conversa, a interface lê diretamente o segundo, sem carregar todas as mensagens do modelo e o estado das ferramentas necessários para retomar a execução.

O histórico de exibição se presta bem à paginação. Turnos encerrados raramente mudam e podem ser gravados em páginas imutáveis. O turno atual ainda está recebendo resultados de ferramentas, e a resposta que aparecia no fim da conversa pode mudar à medida que a execução avança. Por isso, deixamos esse trecho à parte e o paginamos de novo a cada gravação. Saídas grandes de ferramentas ficam em arquivos separados. A página guarda uma prévia e uma referência. Só lemos o original quando o usuário expande o resultado.

Depois de paginar o conteúdo, comparamos o tempo de leitura dos últimos 64 itens de duas conversas. Cada uma tinha 50 mil itens, com exatamente o mesmo texto em cada posição e apenas dois itens no último turno. Mudamos só quais registros contavam como entradas do usuário. Com isso, uma conversa ficou com 250 turnos e a outra, com 25.000.

Nos dois casos, lemos apenas duas páginas de conteúdo, cerca de 64 KB no total. A primeira leitura levou 17 milissegundos. A segunda levou 3,8 segundos.

A diferença estava no diretório. Para a interface poder saltar para um turno específico, registramos onde cada turno começa e termina e guardamos uma prévia da entrada e da resposta. Assim dá para exibir um roteiro da conversa sem percorrer todo o conteúdo. Com poucos turnos, é prático guardar o diretório inteiro em um único objeto. Com 25.000 turnos, só o manifesto e o diretório já ocupavam 22,4 MB depois da descompressão.

A cada abertura, era preciso ler o diretório inteiro. A cada gravação, ele era reescrito junto com o último turno. Nas duas medições que fizemos da descompressão isolada, ela levou 6 e 15 milissegundos. A maior parte do tempo de leitura era gasta codificando o mesmo JSON duas vezes na forma canônica, uma para conferir o formato armazenado e outra para calcular o hash do conteúdo. Mesmo para substituir os quatro caracteres finais da última resposta, era preciso processar de novo as prévias de mais de vinte mil turnos anteriores.

![As duas conversas de 50 mil itens exigem a leitura de cerca de 64 KB de conteúdo, mas o manifesto e o diretório crescem com o número de turnos](display-v2-results.svg "Figura 1. Na leitura dos últimos 64 itens, o volume de conteúdo quase não mudou. Ao passar de 250 para 25.000 turnos, o manifesto e o diretório originais cresceram de 0,31 MB para 22,40 MB.")

Aplicamos então ao diretório a mesma solução que usamos para o conteúdo. Agora a raiz do histórico de exibição só precisa registrar os intervalos que cada página do diretório cobre e o trecho final que ainda muda. Cada página de diretório comporta até 128 turnos e ocupa no máximo 256 KiB depois de codificada. Na leitura, primeiro localizamos as páginas do diretório pelos intervalos e depois buscamos o conteúdo. Na gravação, reutilizamos os turnos já fechados e suas páginas de diretório.

![O estado de execução e o histórico de exibição ficam separados. O histórico localiza o conteúdo fechado pelas páginas do diretório e aponta diretamente para a página final que ainda muda](display-layers.svg "Figura 2. Na conversa de 25.000 turnos, os últimos 64 itens se dividem entre uma página de conteúdo fechada e a página do trecho ativo. Para encontrá-los, basta ler uma página do diretório.")

Na mesma conversa de 25.000 turnos, o volume de dados descomprimidos na leitura caiu de 22,46 MB para 0,27 MB. Acrescentamos uma conversa com uma única entrada do usuário seguida de 5.000 itens de saída. A tabela mostra os tempos medianos antes e depois da paginação do diretório.

| Histórico                   | Leitura dos últimos 64 itens | Gravação do checkpoint |
| --------------------------- | ---------------------------: | ---------------------: |
| 50,000 itens, 250 turnos    |             16.85 → 12.06 ms |        38.78 → 5.60 ms |
| 50,000 itens, 25,000 turnos |          3,811.83 → 11.06 ms |    2,951.29 → 21.11 ms |
| 5,001 itens, um único turno |               9.78 → 7.91 ms |     310.98 → 331.82 ms |

Com o diretório paginado, a conversa com menos itens foi a que mais demorou para ser salva. Como o turno inteiro ainda pode mudar, a gravação precisa percorrer os 5.001 itens e dividi-los em páginas outra vez. Mesmo quando dá para reutilizar quase todas as páginas, descobrir quais continuam iguais leva tempo.

## Reutilização e remoção de páginas entre checkpoints

A paginação também mudou a forma de salvar checkpoints. De uma gravação para a seguinte, quase todo o conteúdo continua igual. Quando uma conversa se divide em dois ramos, eles também compartilham boa parte do histórico. Se cada checkpoint guardasse uma cópia própria, bastaria acrescentar algumas linhas para duplicar uma grande quantidade de dados antigos.

Usamos o hash do conteúdo como nome do arquivo de cada página. Se dois checkpoints têm uma página em comum, basta uma cópia em disco. Salvamos em duas etapas. Primeiro gravamos os objetos novos. Depois, em uma transação curta do SQLite, movemos o ponto de retomada da conversa do checkpoint anterior para o novo. No commit, conferimos se o ponto de retomada ainda está onde esperávamos, para não sobrescrever o progresso que outro processo acabou de salvar.

Entre essas duas etapas, há um intervalo em que o arquivo já está no disco, mas a referência nova ainda não aparece no banco de dados. Na limpeza de arquivos em segundo plano, o caso mais fácil de deixar passar é o de **uma página antiga que acabou de ser reutilizada**.

Imagine que nenhum checkpoint faça mais referência a uma página e o coletor a coloque na lista de candidatos à exclusão. Outro processo produz exatamente o mesmo conteúdo, encontra o arquivo no disco e economiza uma gravação. Mesmo que o coletor consulte o banco outra vez antes de apagar o arquivo, enquanto o novo checkpoint não for confirmado ele continuará sem ver referência alguma.

Poderíamos proteger a publicação e a coleta com um bloqueio comum. O problema é que o coletor precisa partir dos pontos de retomada de todas as conversas e seguir as referências, nível por nível, para encontrar os objetos em uso. Uma gravação que muda poucas páginas poderia ter que esperar a varredura de todo o diretório de dados.

Limitamos o bloqueio a duas ações. Quando o gravador reutiliza um arquivo antigo, atualiza a data de modificação. Quando o coletor vai apagar o arquivo, confere a data e faz a exclusão sob o mesmo bloqueio. Se a reutilização vier primeiro, o coletor vê a mudança de data e pula o arquivo. Se a exclusão vier primeiro, o gravador percebe que o arquivo sumiu e grava outra cópia.

Assim podemos fazer a varredura fora do bloqueio. Para apagar um arquivo, duas condições precisam ser atendidas. A última gravação ou reutilização deve ter ocorrido há pelo menos 24 horas. Além disso, duas varreduras com intervalo de pelo menos uma hora precisam encontrar o arquivo sem referências e com a mesma data de modificação. Antes de processar cada lote de candidatos, o coletor também confere se os pontos de retomada mudaram no banco. Parte do espaço em disco demora mais para ser liberada, mas a leitura do histórico e a gravação de páginas novas podem continuar durante a varredura.

![Depois de duas varreduras, um processo reutiliza a página e atualiza a data de modificação. O coletor detecta a mudança e preserva a página.](gc-aba-and-contention.svg "Figura 3. A varredura gera uma lista de candidatos. O coletor processa até 64 arquivos por lote e confere a data de modificação sob o bloqueio antes de apagar cada arquivo.")

Testamos essa sequência com dois processos. Um cuidou da limpeza de 4.096 arquivos candidatos. O outro fez 320 gravações seguidas e, a cada quatro, reutilizou uma página da lista. Fizemos duas rodadas de limpeza de cerca de três segundos cada. Nas duas, as 320 gravações terminaram antes do fim da limpeza. Cada rodada preservou as 80 páginas reutilizadas e removeu as outras 4.016. Ao reunir os tempos de gravação das duas rodadas, vimos que o percentil 99 passou de 10,21 milissegundos com o coletor ocioso para 14,11 milissegundos com o coletor ativo.

## A fila de gravação do SQLite

Tirar a gravação dos arquivos de dentro da transação reduziu bastante o trabalho do SQLite. Um commit pode alterar só uma referência a um checkpoint ou atualizar um registro de consumo. Com várias tarefas em andamento, essas pequenas transações chegam em rápida sucessão.

O SQLite só permite um gravador por vez. Se cada corrotina pegar uma conexão e depois esperar pelo bloqueio de escrita no banco, as que estiverem no fim da fila vão ficar com as conexões enquanto esperam. Mesmo que o SQLite permita leituras simultâneas, pode faltar conexão para a interface ler os dados.

No Harness UI local, usamos uma thread dedicada para essas gravações curtas. As solicitações entram na fila da aplicação e só usam a conexão de escrita para abrir uma transação quando chega sua vez. As leituras comuns passam por outro pool de conexões. Enquanto a thread de gravação está ocupada, algumas solicitações se acumulam na fila. É a oportunidade de agrupar os commits.

Não usamos um temporizador para esperar a próxima gravação. Se a thread está livre e chega uma solicitação, ela é executada na hora. Quando a thread termina, se já houver várias gravações que aceitam agrupamento na fila, elas entram na mesma transação, em lotes de até 32.

O commit é compartilhado, mas cada solicitação tem seu próprio resultado. Se a segunda de três inserções violar uma restrição de unicidade, por exemplo, podemos voltar ao ponto de salvamento imediatamente anterior a ela e confirmar a primeira e a terceira juntas. Quem fez a chamada só recebe o resultado ao fim da transação externa. Também fica claro o que acontece em caso de cancelamento. Enquanto a solicitação está na fila, dá para retirá-la. Depois que a thread de gravação assume o trabalho, a chamada espera o resultado da transação antes de retornar.

![Três gravações compartilham uma transação. A segunda é desfeita até o ponto de salvamento e a primeira e a terceira são confirmadas juntas](sqlite-group-commit.svg "Figura 4. Os pontos de salvamento isolam a falha de uma gravação. A thread só confirma os resultados para quem fez as chamadas depois do commit da transação externa.")

No teste, 32 corrotinas atualizavam linhas diferentes enquanto outra lia sem parar. Com o agrupamento, bastaram 155 commits para as mesmas 3.072 atualizações. As gravações ficaram mais rápidas, mas as leituras simultâneas ficaram mais lentas.

| 32 corrotinas de gravação                 | Commit individual | Commit em lote |
| ----------------------------------------- | ----------------: | -------------: |
| Atualizações por segundo                  |             1,498 |          2,848 |
| Tempo até a confirmação da gravação (P95) |          29.47 ms |       18.19 ms |
| Tempo de leitura (P95)                    |          3.365 ms |       7.443 ms |

Ao separar as etapas da gravação, vimos que o tempo de espera de cada lote na fila caiu de cerca de 20 milissegundos para 5. Já o tempo de processamento do lote depois de obter o bloqueio de escrita passou de cerca de 0,3 milissegundo para 5,8. A fila encurtou e cada transação passou a durar mais. Ao escolher o tamanho do lote para uma aplicação interativa, levamos em conta também a latência das leituras feitas no mesmo período.

## Atribuição de tarefas e renovação de concessões no PostgreSQL

No [a13n Service](/blog/pt-BR/self-hosted-ai-agent-platform/), que gerencia as execuções hospedadas, vários workers podem buscar tarefas no PostgreSQL ao mesmo tempo. Se também usássemos uma fila única aqui, bastaria a primeira tarefa estar bloqueada para os outros workers ficarem esperando, mesmo com várias tarefas prontas logo atrás dela.

Ao assumir uma tarefa, usamos `FOR UPDATE SKIP LOCKED` para pular as linhas que outras transações já bloquearam. Na transação, o worker registra quem ficou responsável pela execução e quando a concessão vence. Feito o commit, devolve a conexão ao pool. Depois pode esperar a resposta do modelo, rodar comandos e enviar os objetos do checkpoint fora da transação.

O bloqueio de linha só protege a atribuição da tarefa. Uma execução pode durar horas. Nesse período, o worker envia sinais de vida periódicos para verificar pedidos de cancelamento e permissões atuais e, quando necessário, estender a concessão. Se o worker parar no meio da execução, outro pode assumir assim que a concessão expirar. Mesmo que o worker original receba mais tarde o resultado de uma ferramenta, já não pode salvar seu progresso com a concessão vencida.

Há uma dependência fácil de esquecer. Quanto mais ocupado o sistema, maior a chance de várias tarefas salvarem resultados ao mesmo tempo. Se elas usarem todas as conexões do banco, o sinal de vida nem consegue emitir a primeira consulta. As tarefas continuam rodando normalmente enquanto a solicitação responsável por confirmar que estão ativas espera no fim da fila.

Um sinal de vida pode verificar várias tarefas de uma vez. Testamos com 1, 64 e 128 tarefas ativas. Em todos os casos, foram 6 instruções SQL para verificar e renovar as concessões do lote. O processamento em lote reduz as idas e voltas ao banco, mas não elimina a espera por uma conexão. Reservamos duas conexões do PostgreSQL para a supervisão de cada worker, separadas das 32 que atendem às solicitações comuns.

![Mesmo com as 32 conexões do pool principal ocupadas, os sinais de vida têm duas conexões exclusivas com o PostgreSQL.](postgres-pools-and-locks.svg "Figura 5. Uma transação curta protege a atribuição da tarefa. A concessão protege os commits seguintes. Com um pool separado, a renovação pode começar mesmo com o pool principal ocupado.")

Fizemos 48 tarefas disputar o pool principal, cada uma segurando a conexão por 200 milissegundos, enquanto renovávamos as concessões de 128 execuções. Com o pool compartilhado, 8 das 25 renovações levaram mais de 200 milissegundos. Com o pool separado, a mais demorada levou 105 milissegundos. A diferença ficou ainda mais clara quando mantivemos as 32 conexões principais ocupadas o tempo todo. Com prazo de 500 milissegundos, as 5 renovações pelo pool compartilhado estouraram o prazo e as 10 pelo pool separado terminaram a tempo.

## Compactar o contexto durante a execução

Boa parte de uma tarefa longa se passa à espera do retorno das ferramentas. Nesse intervalo, as conexões com o banco podem ficar disponíveis para outras tarefas. O próprio agente também pode adiantar parte do trabalho, como gerar um resumo do contexto.

É fácil escolher a hora de compactar de forma síncrona. Quando a próxima solicitação ao modelo precisa de mais espaço, primeiro resumimos as mensagens antigas e depois fazemos a solicitação. A cada compactação, a tarefa precisa esperar todo o tempo de geração do resumo. Mas, quando a janela está quase cheia, o trecho do histórico que queremos resumir em geral já não muda há bastante tempo.

Com a compactação em segundo plano, separamos o momento de começar a preparar o resumo do momento em que precisamos liberar espaço. Com os limites padrão, quando o uso do contexto chega a 90%, o ambiente de execução já pode selecionar um trecho completo do início do histórico e enviá-lo para resumo em segundo plano. O trabalho em primeiro plano continua. Ao chegar a 95%, se um resumo compatível estiver em andamento, a execução espera que ele termine. Se não houver uma tarefa em segundo plano que possa aproveitar, ela faz a compactação síncrona.

Com as duas atividades em paralelo, gerar o resumo e alterar o histórico passam a ser responsabilidades de tarefas distintas. Durante a geração, o primeiro plano continua acrescentando mensagens. A execução pode até terminar antes de o resumo ficar pronto. Se a tarefa de fundo gravasse de volta o histórico que recebeu no início, sobrescreveria tudo o que foi acrescentado depois.

A tarefa em segundo plano salva o resumo, a posição da última mensagem que ele cobre e uma impressão digital desse trecho do histórico. O ambiente de execução decide se vai usá-lo antes de chamar o modelo ou ao retomar a execução a partir de um checkpoint. Se a impressão digital conferir, o resumo substitui aquele trecho e as mensagens posteriores ficam intactas. Se uma entrada do usuário ou um resultado de ferramenta no trecho tiver mudado, a execução ignora o resumo. Deixamos as instruções do sistema fora do cálculo da impressão digital. Assim, a próxima execução pode atualizar as instruções e ainda usar o resumo anterior.

No ambiente local, um bloqueio de arquivo indica quem está gerando o resumo. No Service, uma concessão independente cumpre esse papel. Se o responsável sair no meio da geração, quem assumir não repete automaticamente a mesma solicitação ao modelo. O uso de um resumo pronto é confirmado junto com o checkpoint. Se, ao salvar, descobrirmos que outro processo já avançou o ponto de retomada, a transação é revertida. Na nova tentativa de salvar o progresso, podemos reutilizar o resumo se o trecho inicial ainda conferir.

![Enquanto o resumo é gerado, o primeiro plano continua acrescentando mensagens. Ao aplicar o resumo, só o trecho inicial é substituído](compaction-overlap.svg "Figura 6. No início da geração, já se sabe até onde vai o resumo. Os resultados de ferramentas acrescentados depois são preservados após o resumo.")

Fixamos em um segundo o tempo para gerar o resumo e fizemos o trabalho em primeiro plano durar meio segundo, um segundo e um segundo e meio. Descontado o tempo do próprio trabalho em primeiro plano, a compactação acrescentou 492, 28 e 18 milissegundos de espera, respectivamente. Também pode acontecer de um único resultado de ferramenta fazer o uso do contexto saltar de menos de 90% para mais de 95%. Nesse caso, não há tempo para trabalhar em paralelo. Tanto no modo em segundo plano quanto no síncrono, a espera fica em torno de um segundo.

## Mensagens de controle durante a transferência de arquivos grandes

Um [ambiente de execução remoto](/blog/pt-BR/how-an-execution-environment-runs-a-command/) pode se conectar de volta ao host por um WebSocket reverso. Vários fluxos de arquivos compartilham essa conexão. As respostas às consultas de estado do ambiente e aos comandos para parar processos seguem no mesmo sentido.

Dar prioridade a uma mensagem de controle permite colocá-la à frente dos blocos de arquivo que ainda não foram enviados. Mas, depois que os dados são entregues ao TCP, uma resposta que chegar mais tarde terá que esperar por esses bytes. Para a prioridade fazer diferença, o remetente precisa guardar parte dos dados para a próxima vez que decidir a ordem de envio.

O protocolo de transferência já dá a cada fluxo um crédito de até 8 blocos de 64 KiB à espera de confirmação. Isso limita o espaço que um fluxo pode ocupar, mas quatro fluxos juntos podem colocar 2 MiB de dados na fila. Em uma conexão que transmite 4 MiB por segundo, só o envio desses dados leva meio segundo.

Por isso, acrescentamos um limite para a conexão inteira. A cada 64 KiB de dados, aproximadamente, o daemon enviava um `Ping` e esperava o `Pong` da outra ponta antes de mandar o lote seguinte. A resposta indicava que o WebSocket da outra ponta já tinha lido até aquele ponto. Enquanto isso, as mensagens de controle podiam sair.

Funcionava bem quando o tempo de ida e volta era curto. Em um enlace com ida e volta de 50 milissegundos, enviar um lote levava cerca de 16 milissegundos. Depois era preciso esperar mais uns 50 para enviar o próximo. Abrir outros fluxos de arquivos não ajudava, porque todos esperavam o mesmo `Pong`.

Mantivemos a confirmação por lote e passamos a permitir vários lotes em trânsito. De início, o remetente pode enviar dois seguidos. Mesmo que a outra ponta responda só ao segundo `Ping`, a resposta confirma o recebimento dos dois lotes. Para estimar a espera na fila, o remetente calcula quanto a mais essa ida e volta levou em relação ao tempo habitual. Com a janela cheia e a espera estimada em até 20 milissegundos, ele libera mais um lote. Acima de 35 milissegundos, libera um a menos. A margem entre os limites reduz as oscilações no tamanho da janela. Todos os fluxos de arquivos compartilham essa janela, que varia de 1 a 16 lotes. As mensagens de controle continuam podendo passar entre os quadros de dados.

![Comparação entre esperar a cada lote e enviar em pipeline. O segundo Pong pode confirmar os dois primeiros lotes](websocket-backpressure.svg "Figura 7. Com o pipeline, o remetente pode enviar o segundo lote antes de receber o primeiro Pong. As mensagens de controle ainda podem sair entre os dois lotes.")

Limitamos a largura de banda a 4 MiB/s e fizemos quatro fluxos ler arquivos continuamente enquanto consultávamos repetidamente se o ambiente estava pronto. A tabela compara a vazão total dos quatro fluxos e o tempo mediano da consulta de prontidão, primeiro com espera a cada lote e depois com envio em pipeline.

| Tempo de ida e volta | Vazão de arquivos | Tempo da consulta de prontidão |
| -------------------- | ----------------: | -----------------------------: |
| 2 ms                 | 2.93 → 3.36 MiB/s |               11.51 → 45.71 ms |
| 50 ms                | 0.86 → 2.30 MiB/s |               53.33 → 77.17 ms |

As transferências de longa distância ganharam mais. Agora dá para continuar enviando dados durante o tempo que antes se passava esperando a confirmação. No enlace com apenas 2 milissegundos de ida e volta, a vazão aumentou menos e a consulta demorou cerca de 34 milissegundos a mais. Se medíssemos só a velocidade de cópia dos arquivos, seria fácil deixar esse custo passar.

## Como medimos tarefas longas hoje

Quando começamos a paginar o histórico de exibição, o que nos interessava era quantas páginas precisávamos ler para abrir uma conversa. As duas conversas que nos levaram a mudar a estrutura do diretório exigiam exatamente duas páginas cada. Aumentar uma conversa de cinco mil para cinquenta mil itens e dividir os mesmos cinquenta mil itens em mais turnos são testes de problemas diferentes.

Isso mudou também a forma como escolhemos os casos de teste para tarefas longas. Ao medir a gravação, deixamos outro processo recolher páginas antigas ao mesmo tempo. Ao medir a vazão das gravações locais, mantemos uma corrotina lendo sem parar. Para testar a renovação das concessões de tarefas hospedadas, primeiro ocupamos todo o pool principal com solicitações comuns. Nos testes de resumo, além de dar tempo de sobra para a geração, fazemos uma única chamada de ferramenta consumir todo o espaço restante.

Uma tarefa longa pode durar horas. Nesse período, o usuário continua abrindo a conversa, os workers ainda precisam renovar suas concessões e pode ser preciso parar um comando a qualquer momento. Agora medimos essas operações curtas no meio da tarefa longa, enquanto ela está rodando.

<details><summary>Método de teste e atualização do armazenamento</summary>

Rodamos os testes separadamente na mesma máquina Linux. Usamos conversas sintéticas. O tempo de leitura inclui o acesso ao armazenamento, a verificação e a codificação da resposta em JSON. Depois de duas rodadas de aquecimento, medimos 11 vezes cada leitura e cada gravação e usamos a mediana. O tempo de gravação vai da publicação dos objetos ao commit do ponto de retomada. No teste de coleta, usamos o formato de exibição v2 e medimos 640 gravações em cada condição, com o coletor ocioso e durante a limpeza. O SQLite rodou em modo WAL. Para os testes de concessão, usamos o PostgreSQL 17. Um modelo controlado por script gerou os resumos em tempo fixo. Na transferência de arquivos, usamos o daemon e o cliente reais do ambiente de execução, com um proxy entre eles para controlar a largura de banda e a latência. As consultas usaram `environment.readiness`.

Ao atualizar o histórico de exibição local da v2 para a v3, é possível reutilizar as páginas de conteúdo existentes. Se várias instâncias do Harness UI compartilham o mesmo diretório de dados, pare e atualize todas elas antes que qualquer uma grave checkpoints da v3.

</details>
