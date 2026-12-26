---
title: Armazenamento, bloqueios, compactação e controle de fluxo em um runtime de agentes
description: Nos testes do Agent Foundation, medimos o efeito de paginar índices de histórico, o custo de renovar concessões sob carga e a relação entre vazão e latência de controle no WebSocket.
date: '2026-12-26'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Você abre uma conversa em que vem trabalhando há três semanas. Antes da última resposta, há dezenas de milhares de mensagens e registros de ferramentas. Você quer encontrar uma compilação que falhou. Outras execuções estão salvando checkpoints no mesmo arquivo SQLite local e o agente que corrige a falha já usou 90% da janela de contexto. Bem na hora em que você rola a página para cima, chega mais um resultado de ferramenta.

Em uma instalação hospedada, um worker do Service pode ter 128 execuções para supervisionar e 32 conexões com o banco de dados no pool principal. Um sandbox está enviando megabytes de saída por um WebSocket reverso. Você clica em Parar. A solicitação cabe em poucas centenas de bytes. Quanto do log da compilação precisa passar pela conexão antes que você veja a resposta?

Nos dois casos, uma operação pequena pode acabar no fim de uma fila de tarefas que nada têm a ver com ela. Nem sempre é fácil achar a fila. Em um de nossos testes, a leitura de apenas duas páginas de mensagens do histórico levou quase quatro segundos. Encontramos os outros 99,7% dos bytes nos metadados.

Usamos como referência o [Agent Foundation no commit `74eebcdb9`](https://github.com/converge-ai-labs/agent-foundation/tree/74eebcdb9). Repetimos os testes de armazenamento e coleta de lixo com as mudanças do [#2591](https://github.com/converge-ai-labs/agent-foundation/pull/2591) (integradas em `05f1d7a92`) e os de transporte com as do [#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590) (integradas em `491cae7d1`). Rodamos os testes no Linux com um i5-12450H e Python 3.13.7, históricos e cargas de trabalho sintéticos, repositórios locais temporários em ZFS e uma instância local do PostgreSQL. Quando o tempo de resposta do modelo importava, usamos um script para controlar as respostas. O teste anterior de checkpoints tem sua própria referência.

## Duas páginas de mensagens e um diretório de 22 MB

No [teste original de checkpoints](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/dev/harness-ui/README.md#long-history-performance-benchmark), codificar e publicar um checkpoint com 50.000 itens de exibição levou 4,46 ms. Com 5.001 itens, levou 826 ms. A conversa menor consistia em um único turno longo ainda em andamento.

A primeira versão do arquivo de exibição, introduzida no [#1019](https://github.com/converge-ai-labs/agent-foundation/pull/1019), fechava os turnos anteriores em segmentos imutáveis. No cenário maior, o fechamento do histórico levou 12,08 segundos uma única vez. Só dois itens ficaram no trecho ativo. Para publicá-los junto com os demais objetos de uso frequente, foi preciso processar 20.000 bytes de JSON sem compressão, em vez dos 66,21 MB de uma gravação completa. Na conversa de um turno, ainda era preciso codificar 5,98 MB a cada gravação. Não havia turno anterior para fechar.

### O que continua na tela depois que o modelo esquece

Um agente pode resumir o trabalho de ontem e continuar a partir do resumo. Quem procura a asserção que falhou ontem ainda precisa do resultado original da ferramenta. Em [Memória de agentes e execução durável](/blog/pt-BR/agent-memory-and-durable-execution/), explicamos como funcionam os dois históricos. No ambiente local, o manifesto do checkpoint associa o estado nativo da execução e um histórico de exibição separado ao mesmo ponto de recuperação. Podemos ler o que aparece na tela sem reconstruir a conversa do modelo.

No [Display v2](https://github.com/converge-ai-labs/agent-foundation/pull/2451), cada item recebe um número de ordem. Até o trecho final, ainda sujeito a alterações, [é dividido em páginas](https://github.com/converge-ai-labs/agent-foundation/pull/2453) de até 128 itens e 256 KiB de dados codificados por página. Uma chamada de ferramenta sem resposta pode manter milhares de itens posteriores nesse trecho. O leitor vai direto à página da chamada. O gravador ainda percorre e repagina o trecho final, reaproveitando os objetos de conteúdo idêntico.

Se um campo puder ser armazenado à parte e passar de 16 KiB, a página recebe uma prévia e uma referência `ContentRef`. O Harness UI conserva o valor completo até o limite padrão de 256 MiB por objeto sem compressão. Acima disso, a publicação falha e o checkpoint anterior continua selecionado. O Service armazena à parte os campos públicos de exibição com mais de 32 KiB e guarda até 16 MiB de cada um, sem cortar caracteres UTF-8 pela metade. Um valor JSON truncado volta como texto com `truncated=true`. Ao expandi-lo, o leitor recupera o prefixo preservado. Nos dois ambientes, o agente retoma a execução a partir do estado nativo.

### Mesmo texto, outros interlocutores

Mantivemos o estado nativo em cerca de 14 KiB e medimos o tempo para o proprietário obter uma janela `raw` dos últimos 64 itens, incluindo a codificação em JSON. A cada gravação, alteramos os quatro últimos caracteres da última resposta, publicamos os objetos e fizemos a seleção condicional do novo checkpoint no SQLite. Preparamos o prefixo imutável antes de iniciar a medição. Cada mediana reúne 11 testes após dois de aquecimento. Em outra passagem, contamos os bytes descomprimidos que o leitor de objetos devolveu.

Com 250 turnos, ao passar de 5.000 para 50.000 itens, a mediana do tempo de abertura na v2 foi de 15,31 para 16,85 ms. Depois mantivemos o texto dos 50.000 itens e mudamos apenas quais deles eram entradas do usuário. Agora, a cada dois itens começava um turno. O trecho ativo continuava com dois itens. As duas leituras acessaram duas páginas de conteúdo, cerca de 64 KB. Abrir o histórico de 25.000 turnos levou 3.811,83 ms. Salvar a alteração de quatro caracteres levou 2.951,29 ms.

Para localizar as páginas, era preciso decodificar o diretório inteiro. O leitor descomprimiu 22,46 MB, dos quais 22.399.622 bytes pertenciam ao manifesto e ao diretório. A resposta tinha apenas 66.072 bytes. Só o array `turns` ocupava 21,93 MB, incluindo as prévias. Em uma análise de desempenho à parte, duas passagens pelo objeto grande em [`objects.py`](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness-ui/a13n_harness_ui/storage/objects.py#L787-L822) consumiram de 92% a 97% do tempo: uma para conferir o JSON canônico com os bytes armazenados e outra para recalcular o hash do conteúdo.

No [#2591](https://github.com/converge-ai-labs/agent-foundation/pull/2591), paginamos o próprio diretório. A raiz `ContinuationDisplay` da v3 contém intervalos que apontam para um único nível de páginas imutáveis do tipo `display_directory`. Cada página comporta até 128 turnos e 256 KiB de dados codificados. O leitor busca os intervalos que se sobrepõem à janela. Quando só muda o trecho ativo, o gravador reutiliza o diretório dos turnos fechados. Mantivemos as páginas de conteúdo e as referências a campos da v2, além do contrato OpenAPI da WebUI.

![O checkpoint separa o estado nativo da raiz de exibição da v3, que aponta para as páginas de conteúdo e os campos grandes por meio das páginas do diretório](display-layers.svg "Figura 1. A janela lê os intervalos do diretório de que precisa. Para expandir um resultado de ferramenta, o leitor segue mais uma referência até o campo.")

|  Itens | Turnos | Itens no trecho ativo | P50 de abertura (ms), v2 → v3 | P50 de gravação (ms), v2 → v3 | Bytes descomprimidos na abertura, v2 → v3 |
| -----: | -----: | --------------------: | ----------------------------: | ----------------------------: | ----------------------------------------: |
|  5,000 |    250 |                     2 |                 15.31 → 12.48 |                  24.06 → 7.68 |                         341,413 → 225,675 |
| 50,000 |    250 |                     2 |                 16.85 → 12.06 |                  38.78 → 5.60 |                         378,557 → 221,577 |
|  5,000 |  2,500 |                     2 |                679.13 → 11.75 |                 192.73 → 8.33 |                       2,342,112 → 188,291 |
| 50,000 | 25,000 |                     2 |              3,811.83 → 11.06 |              2,951.29 → 21.11 |                      22,463,620 → 270,192 |
|  5,001 |      1 |                 5,001 |                   9.78 → 7.91 |               310.98 → 331.82 |                         150,703 → 150,809 |

Com 25.000 turnos, a v3 leu uma página do diretório e duas de conteúdo. A janela adaptativa `conversation` da interface retornou apenas oito itens nas duas versões. A mediana caiu de 3.043,43 para 11,11 ms. No caso de um único turno, todos os 5.001 itens ainda podiam mudar. O gravador precisou repaginar o trecho ativo inteiro e a mediana de gravação subiu de 310,98 para 331,82 ms.

![Medianas dos tempos de abertura e gravação dos mesmos históricos com o diretório embutido da v2 e o diretório paginado da v3](display-v2-results.svg "Figura 2. Com 25.000 turnos, o tempo para abrir os últimos 64 itens caiu de 3.811,83 para 11,06 ms. Um único turno em aberto ainda exige reescrever todo o trecho ativo.")

Também inserimos um resultado de ferramenta de 150 KiB no antepenúltimo item de um histórico de 5.000 itens. Nenhuma das versões leu o campo ao abrir a janela. Ao expandi-lo, uma única leitura do campo recuperou os bytes originais. A mediana dessa solicitação separada caiu de 12,39 para 9,87 ms com 250 turnos e de 320,57 para 8,77 ms com 2.500 turnos.

<details><summary>Atualização dos arquivos antigos e interpretação dos tempos</summary>

No cenário de 50.000 itens e 25.000 turnos, o worker em segundo plano criou 196 páginas de diretório e reduziu o conteúdo da raiz de exibição de 22.398.327 para 169.080 bytes. As 392 referências a páginas de conteúdo e as datas de modificação dos arquivos permaneceram iguais. O worker levou 7,51 segundos, incluindo a inicialização e a seleção do arquivo auxiliar para a mesma origem. O primeiro checkpoint durável a adotá-lo levou 2,65 segundos para verificar o grafo. Medimos esses custos pontuais fora das medianas de gravação. Na conversão dos primeiros arquivos da v2, os trechos finais sem contagem de linhas exigem uma leitura para recuperar essa informação.

A máquina era compartilhada e os caches do sistema de arquivos continuaram aquecidos. Em duas rodadas independentes com 5.000 itens e 2.500 turnos, as medianas de abertura foram de 679,13 e 313,93 ms na v2 e de 11,75 e 11,14 ms na v3. Nas duas rodadas foram descomprimidos exatamente 2.342.112 bytes na v2 e 188.291 na v3. A contagem mede o trabalho de decodificação independentemente do tráfego físico no disco.

</details>

A janela também precisa indicar de onde retomar a leitura. Se, ao percorrer os itens 81–100, um filtro ocultar os itens 81–85, voltar uma página a partir do primeiro item visível, o 86, fará o leitor examinar os mesmos cinco itens de novo. O cursor associa `source_id` ao `ordinal` do limite já percorrido, nesse caso 81. Na tela, o navegador acompanha a posição de um item visível à medida que chegam linhas mais antigas acima dele. Novos dados abaixo podem alterar a altura do documento sem deslocar o item. Se a origem selecionada mudar, a interface localiza o item na nova origem antes de pedir outra página.

## O coletor está prestes a apagar uma página que acabamos de reutilizar

Ontem era possível chegar à página A a partir de uma raiz. Substituímos o checkpoint e uma varredura constatou que A já não era alcançável. Agora um gravador prepara um novo checkpoint e produz exatamente os bytes de A. Ele encontra o arquivo existente e o reutiliza. Antes que o gravador confirme a nova referência, o coletor verifica o banco outra vez. A continua inalcançável. Se o coletor remover o arquivo agora, o próximo commit pode ser bem-sucedido e ainda assim apontar para uma página inexistente.

É o problema ABA em um repositório endereçado por conteúdo. O nome volta a ser o mesmo. O arquivo ganhou um novo usuário que a varredura das raízes ainda não enxerga. No [#2446](https://github.com/converge-ai-labs/agent-foundation/pull/2446), implementamos uma trava no SQLite entre a publicação e a varredura, bloqueios do sistema operacional para manter as origens em uso e um cache de referências a objetos no SQLite. Removemos os três na mesma alteração. As duas operações que precisamos coordenar são a reutilização e a remoção de um arquivo antigo.

### Publicar os bytes antes de selecionar o checkpoint atual

O gravador local calcula o hash SHA-256 do conteúdo canônico. `ContinuationState` chama `json.loads` para o histórico de mensagens e o estado do ambiente. Isso evita reconstruir e revalidar uma árvore de mensagens tipadas do modelo. O codificador reúne pequenos fragmentos de JSON em blocos de cerca de 1 MiB antes de enviá-los à função de hash ou ao compressor.

O envelope de um novo objeto inclui o hash, então o gravador precisa dos dados outra vez depois de calculá-lo. Cada processo tem quatro buffers que podem guardar até 16 MiB cada um na primeira passagem. Se os dados excederem a capacidade de um buffer, o gravador descarta a cópia parcial e codifica tudo de novo. Se todos estiverem ocupados, processa os dados em fluxo, sem esperar. O gravador verifica o arquivo temporário comprimido antes de criar o link no destino definitivo.

Quando o manifesto fica pronto, uma transação curta do SQLite compara o checkpoint selecionado com aquele de que o gravador partiu. Só se os dois coincidirem o ponteiro avança. Uma falha na operação de comparação e troca (CAS) deixa arquivos válidos sem uma nova raiz. Mesmo uma gravação bem-sucedida pode desativar um manifesto enquanto uma ramificação ainda aponta para algumas de suas páginas.

No Service, o caminho padrão de `RunState.to_json_bytes()` insere os bytes já validados do histórico diretamente no JSON. No [#1357](https://github.com/converge-ai-labs/agent-foundation/pull/1357), passamos a guardar, durante a tentativa de execução atual, os bytes codificados do último trecho ativo de exibição confirmado. Se os novos bytes forem iguais e não houver páginas nem campos novos, basta um PUT no repositório de objetos para gravar o estado da execução. Um upload cuja transação foi revertida nunca vira referência para a comparação. Cada nova tentativa grava de novo seu primeiro trecho ativo.

### Dois prazos cobrem intervalos de risco diferentes

O coletor examina arquivos com pelo menos 24 horas de idade. Em uma transação curta, tira um retrato das raízes duráveis, incluindo os pontos de reinício preservados. Depois percorre as referências fora da transação. Registra em disco os candidatos inalcançáveis. Para excluir um arquivo, precisa observá-lo em uma segunda varredura completa pelo menos uma hora depois, com a mesma data de modificação.

Antes de cada lote de até 64 exclusões, o coletor verifica se as raízes mudaram. Na mesma conexão do SQLite, `pragma_data_version` detecta commits de outras conexões e `total_changes()` cobre as gravações locais. Se houver mudanças ou a conexão for desconhecida, o coletor tira um novo retrato. As dependências das novas raízes ficam protegidas pelo resto da varredura. Se uma dependência de uma raiz ainda selecionada estiver quebrada, as exclusões param.

Essa verificação detecta uma reutilização já confirmada. Para cobrir o intervalo anterior, ao reutilizar um arquivo com mais de 12 horas o publicador atualiza a data de modificação sob o bloqueio `objects.gc.lock`. O coletor usa o mesmo bloqueio apenas para conferir de novo a idade e a data de modificação e remover o arquivo. Se a reutilização vier primeiro, o arquivo volta a ser recente. Se a remoção vier primeiro, o gravador publica outra cópia. Novas publicações e leituras comuns ficam fora desse bloqueio.

![A data de uma página antiga é atualizada antes da seleção enquanto outro processo verifica candidatos à exclusão](gc-aba-and-contention.svg "Figura 3. Atualizar a data de uma página antiga a protege até que a nova raiz fique visível. Uma varredura simultânea ainda aumenta a latência de gravação.")

Para a referência da v2, criamos 384 conversas com 768 raízes e 6.402 arquivos. Em sete pares de varreduras antes do fim do período de carência, a mediana caiu de 530,41 para 300,80 ms na segunda passagem. A identidade e os metadados dos arquivos de 1.154 objetos pai coincidiam com os registros do cache de arestas local ao processo. Com isso, o número de leituras e verificações dos objetos pai caiu de 1.154 para zero. As duas passagens ainda inventariaram os arquivos, verificaram as folhas e registraram 4.096 candidatos. Nenhuma excluiu arquivos.

Para testar a exclusão, simulamos a idade dos arquivos e o instante da primeira observação. Depois rodamos a segunda passagem normal em outro processo. Em cópias do repositório, seguimos esta sequência: repouso, varredura, varredura e repouso. Cada rodada teve 320 gravações de checkpoint. Uma em cada quatro reutilizou um candidato antigo.

| Outro processo | Gravações | P50 de publicação + seleção (ms) | P95 (ms) | P99 (ms) |
| -------------- | --------: | -------------------------------: | -------: | -------: |
| Ocioso         |       640 |                             6.53 |     8.91 |    10.21 |
| Em varredura   |       640 |                             7.81 |    11.09 |    14.11 |

Em cada rodada com o coletor ativo, as 320 gravações ocorreram durante a varredura. O coletor removeu 4.016 arquivos e preservou as 80 páginas reutilizadas, com os mesmos inodes. Reabrimos as raízes finais e lemos e verificamos 2.306 dos 2.306 objetos alcançáveis. O gravador continuou fazendo commits durante toda a varredura. O P99 subiu 3,90 ms.

Na v3, `CheckpointPruner` também percorre as páginas imutáveis `display_directory` até os objetos `display_page` e suas referências a campos. Valem a mesma idade mínima de 24 horas, o intervalo de uma hora entre verificações e o mesmo bloqueio de escopo restrito. Nas duas repetições da varredura com 6.403 objetos, verificamos todos os 2.307 objetos alcançáveis, mantivemos as 80 páginas reutilizadas e removemos 4.016 órfãos.

## Trinta e dois gravadores e um arquivo SQLite

Imagine 32 conversas terminando uma chamada de ferramenta ao mesmo tempo. Cada uma tem uma atualização de consumo pronta para registrar. Abrir 32 transações e deixá-las disputar o único gravador do SQLite ocuparia conexões enquanto o trabalho espera na fila. Quem abre uma conversa também precisa de uma conexão.

O pool assíncrono do Harness UI tem cinco conexões e comporta mais dez sob demanda. As leituras curtas comuns podem usar 14 dessas vagas, deixando uma para gravações assíncronas. O caminho mais comum para gravações síncronas curtas tem um pool separado com uma conexão, sem vagas extras, e uma thread de gravação. Quem faz a chamada coloca uma função na fila. Quando a thread pode executá-la, obtém a conexão, adquire o bloqueio de escrita com `BEGIN IMMEDIATE`, lê os valores atuais, aplica as mudanças e confirma ou reverte a transação.

Por exemplo, antes de entrar na fila, quem atualiza o consumo pode preparar os lançamentos a partir de um retrato do registro de consumo. O gravador confere o retrato de novo dentro da transação. Se alguém já atualizou o registro, quem fez a chamada repete a preparação com a nova versão. Assim, a preparação mais cara fica fora do bloqueio de escrita e dados desatualizados não sobrescrevem um lançamento mais recente.

### Três inserções e dois cancelamentos

Por padrão, cada gravação tem seu próprio commit. O código que faz a chamada, como o do registro de consumo, pode optar por `group=True`. A primeira solicitação agenda o lote de imediato. As próximas podem entrar no último lote compatível até a thread retirá-lo da fila, chegar uma gravação avulsa ou o lote atingir 32 solicitações. Não há temporizador para esperar o lote encher.

Nos [testes do gravador](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness-ui/tests/test_sqlite_writer.py), três inserções compartilham uma transação. Cada uma roda dentro do próprio `SAVEPOINT`, inclusive o envio das alterações ao banco que pode revelar uma violação de restrição. A inserção 2 falha. O gravador desfaz as alterações até esse ponto e executa a inserção 3. Se pausarmos o gravador logo antes do commit, outra conexão verá uma tabela vazia e os três solicitantes continuarão esperando. Quando o liberamos, aparecem as linhas 1 e 3 e o solicitante 2 recebe o erro. Um erro que aborta a transação externa, como um conflito com `INSERT OR ROLLBACK`, faz o lote inteiro falhar.

Agora cancelamos duas chamadas. Um dos trabalhos ainda está na fila e pode ser retirado. O gravador já admitiu o outro, e quem fez a chamada aguarda o resultado antes de passar o controle adiante. Os dois solicitantes recebem o cancelamento. A inserção admitida é confirmada e a linha permanece no banco. Quem assumir em seguida precisa consultar o banco para saber de onde retomar.

![Pools separados de leitura e gravação, três pontos de salvamento em um commit e comparação do número de commits, do P95 de gravação e do P95 de leitura com 1, 8 e 32 gravadores](sqlite-group-commit.svg "Figura 4. Os pontos de salvamento isolam as falhas comuns. O commit da transação externa determina quando as gravações bem-sucedidas ficam visíveis.")

### O leitor paga parte da conta

Usamos o SQLite 3.50.4 em modo WAL com `synchronous=NORMAL`. Nesse modo, uma queda de energia pode causar a perda de commits recentes. Cada corrotina de gravação incrementava a própria linha e aguardava a confirmação antes de enviar outra atualização. Um leitor consultava a linha zero continuamente. Após 256 atualizações de aquecimento por cenário, reunimos os resultados de três rodadas de 1.024 atualizações cada.

| Gravadores | Agrupamento | Commits | Tamanho médio do lote | P95 de gravação (ms) | P95 de leitura (ms) | Atualizações/s |
| ---------: | ----------- | ------: | --------------------: | -------------------: | ------------------: | -------------: |
|          1 | Não         |   3,072 |                  1.00 |                 1.24 |               2.434 |          1,309 |
|          1 | Sim         |   3,072 |                  1.00 |                 1.33 |               2.546 |          1,220 |
|          8 | Não         |   3,072 |                  1.00 |                 7.46 |               3.263 |          1,630 |
|          8 | Sim         |     661 |                  4.65 |                 6.12 |               5.419 |          2,195 |
|         32 | Não         |   3,072 |                  1.00 |                29.47 |               3.365 |          1,498 |
|         32 | Sim         |     155 |                 19.82 |                18.19 |               7.443 |          2,848 |

Com um produtor só, não há o que agrupar. Com 32, o gravador fez 155 commits para 3.072 atualizações. O P95 da espera entre a entrada da primeira solicitação do lote na fila e o início do processamento caiu de 28,50 para 11,45 ms. Depois de adquirir o bloqueio, o P95 do tempo gasto pelo gravador, incluindo o commit e a comunicação do resultado, subiu de 0,80 para 13,89 ms. As leituras curtas continuaram usando suas próprias conexões, mas o P95 delas mais que dobrou. Em uma página que faz muitas consultas, esse custo aparece mesmo quando a vazão de gravação é excelente.

A manutenção pode ceder a vez. Uma solicitação `advisory` retorna de imediato se a fila local estiver ocupada. Se for aceita, altera temporariamente `busy_timeout` para 25 ms. Em cinco ocasiões, mantivemos `BEGIN IMMEDIATE` em outro processo por cerca de 180 ms. As cinco gravações de manutenção encontraram o banco ocupado e cederam a vez, com mediana de 27,11 ms. As 1.689 leituras que começaram e terminaram dentro desses intervalos de bloqueio tiveram P95 de 0,914 ms. A gravação comum seguinte voltou a ter o prazo original de 30.000 ms. O prazo curto limita a espera pelo bloqueio. Depois de adquiri-lo, ainda é preciso limitar o volume de trabalho.

## Duas conexões do PostgreSQL para o que não pode esperar

Em uma instalação como a descrita em [Como operar uma plataforma auto-hospedada de agentes de IA](/blog/pt-BR/self-hosted-ai-agent-platform/), um worker do Service pode cuidar de 128 execuções com um pool principal de 32 conexões, sem vagas extras. Na maior parte das execuções, boa parte do tempo é de espera por modelos ou ferramentas, sem uma sessão aberta no banco. O problema surge quando muitas terminam juntas. O worker precisa de conexões para salvar os resultados e de uma conexão para verificar se ainda tem permissão para executá-las.

Guardar em cache o resultado de uma verificação de permissão, mesmo por poucos segundos, muda o efeito de uma revogação. Se um administrador revogar um acesso ou arquivar um espaço de trabalho, um acerto de cache poderá manter a execução ativa mesmo depois do próximo sinal de vida. Verificamos as permissões atuais a cada sinal. No [#2033](https://github.com/converge-ai-labs/agent-foundation/pull/2033), demos à supervisão um pool próprio, `supervisor_storage`, com duas conexões e nenhuma vaga extra. Também testamos reduzir o número de comandos `EXPIRE` enviados ao Redis para os lotes de saída em tempo real. Depois voltamos a renovar a expiração a cada lote do fluxo.

### Quem fica com a próxima execução?

O Redis acorda um worker. O PostgreSQL decide quem assume a execução. A thread guarda a conversa, a execução corresponde a uma rodada de trabalho e a tentativa é o período em que um worker tem uma concessão temporária para conduzir essa execução. As operações que precisam dos três registros os bloqueiam na ordem `thread → run → attempt`. Para assumir uma execução basta o trecho `run → attempt`. Com `FOR UPDATE OF runs SKIP LOCKED`, o worker pode escolher as execuções prontas por ordem de disponibilidade e deixar a primeira linha, se ocupada, com quem já a bloqueou.

Uma única transação consulta as tentativas anteriores em lote, insere as novas, atualiza as execuções e registra o trabalho pendente de entrega em uma caixa de saída. Uma recuperação acrescenta a limpeza da tentativa antiga. Se houver assinante, entram também as notificações de ciclo de vida. Isso explica por que assumir uma execução pode exigir dez instruções SQL e assumir 128 pode exigir nove.

Usamos o PostgreSQL 17.12 via loopback com `fsync` e `synchronous_commit` habilitados. Usamos o caminho de atribuição para um único membro, que dispensa a consulta extra para dividir o trabalho acumulado entre workers. Depois de cinco consultas de aquecimento, contamos as instruções na tarefa que fez a chamada, sem incluir o controle da transação. Uma instrução que afeta várias linhas conta uma vez. Com `executemany`, contamos cada conjunto de parâmetros.

| Atribuição                      | Testes | SQL | P50 (ms) | P95 (ms) |
| ------------------------------- | -----: | --: | -------: | -------: |
| Fila vazia                      |     30 |   2 |     9.41 |    15.69 |
| 1, sem assinante                |     20 |   8 |    37.04 |    42.70 |
| 1, sem assinante, recuperação   |     20 |  10 |    41.06 |    50.94 |
| 1, primeiro candidato bloqueado |     20 |   8 |    39.15 |    50.18 |
| 128, com assinante              |     15 |   9 |   281.29 |   764.08 |
| 128, com assinante, recuperação |     15 |  11 |   312.18 |   372.16 |

Com o primeiro candidato bloqueado, outro worker assumiu o seguinte. A mediana ficou 2,11 ms acima da do caso sem bloqueio. Para esses lotes não vazios, a contagem foi `8 + int(recovery) + ceil(outbox_rows / 256)`. Os dois lotes grandes geraram 256 e 384 linhas na caixa de saída. Com mensagens maiores, a inserção pode atingir o limite de 1 MiB antes do limite de linhas. Ao dividir as medianas dos lotes pelo número de execuções, chegamos a 2,20 e 2,44 ms por execução. Ainda assim, todas as execuções do primeiro lote esperaram pela mesma transação, com mediana de 281,29 ms.

### O sinal de vida também precisa de uma conexão do pool

O supervisor verifica os cancelamentos e as permissões atuais do conjunto inteiro. Depois tenta bloquear só as tentativas que precisam de renovação, pulando as linhas ocupadas por um checkpoint. Essas tentativas continuam pendentes de renovação. Para estender a concessão, o supervisor verifica se a tentativa ainda é a atual e se o prazo não venceu pelo relógio do banco. Se o worker não receber a confirmação de uma renovação pendente, ele para de iniciar novos trabalhos.

| Tentativas | SQL da verificação | P50 da verificação (ms) | SQL da verificação + renovação | P50 da verificação + renovação (ms) |
| ---------: | -----------------: | ----------------------: | -----------------------------: | ----------------------------------: |
|          1 |                  4 |                    8.11 |                              6 |                               14.35 |
|         64 |                  4 |                   12.87 |                              6 |                               37.29 |
|        128 |                  4 |                   17.58 |                              6 |                               64.09 |

Cada célula resume 30 chamadas. A quantidade de instruções ficou constante. Processar e atualizar todas aquelas linhas ainda levava tempo. Para medir o custo de obter uma conexão, fizemos 48 tarefas ocupar repetidamente as 32 conexões principais por 200 ms e renovamos 128 concessões por vez.

| Pool de renovação    | P50 (ms) | P95 (ms) | Acima de 200 ms | Pool principal ocupado, prazo de 500 ms |
| -------------------- | -------: | -------: | --------------: | --------------------------------------- |
| Dedicado 2 + 0       |    70.24 |   100.49 |       0/25 (0%) | 10/10 concluídas                        |
| Compartilhado 32 + 0 |   186.44 |   296.69 |      8/25 (32%) | 5/5 excederam o prazo                   |

Para a última coluna, mantivemos ocupadas as 32 conexões principais até o fim do teste. Uma renovação no pool compartilhado podia esgotar todo o prazo antes de emitir a primeira consulta. Com duas conexões reservadas, o supervisor continuou trabalhando no mesmo banco.

![A atribuição de execuções pula linhas bloqueadas e a verificação de concessões usa um pool separado do que confirma os checkpoints](postgres-pools-and-locks.svg "Figura 5. Os bloqueios de linha decidem quem assume o trabalho. Um pool separado permite ao supervisor conferir essa atribuição quando o principal está cheio.")

Para isso funcionar, precisamos liberar a conexão assim que possível. O worker envia os objetos do checkpoint fora da transação. Depois bloqueia as linhas na ordem prevista, valida o token da concessão, o prazo e a tentativa atual e verifica o ponteiro anterior antes de confirmar o novo. Se o upload terminar depois que outro worker assumiu a execução, os objetos ficam para a coleta de lixo. O ponteiro atual não muda.

Um navegador lento é outro motivo para liberar a conexão. Quando um fluxo de Session chega a 1.024 sinais na fila ou a 4 MiB, para de aceitar saída em tempo real, esvazia a fila e se fecha. O [#2263](https://github.com/converge-ai-labs/agent-foundation/pull/2263) acrescentou um prazo para cada envio pela rede. Se um envio ficar bloqueado por 15 segundos, a resposta é encerrada. O leitor pode se reconectar a partir do estado de exibição confirmado. O worker pode fechar a transação do checkpoint sem esperar que o navegador coloque a leitura em dia.

## Quanto trabalho cabe entre 90% e 95%?

Uma ferramenta informa uma falha quando o uso do contexto chega a 91%. O agente ainda pode rodar um teste mais específico e examinar a saída. Se começarmos a resumir as mensagens antigas agora, a espera pelo teste pode cobrir quase todo o tempo de geração do resumo. Se a ferramenta produzir tanta saída que o uso salte direto para 96%, perdemos essa oportunidade.

É a mesma questão de escalonamento que discutimos em [Como iniciar a inferência antes de o sandbox ficar pronto](/blog/pt-BR/starting-inference-before-the-sandbox-wakes/), com uma restrição a mais: o histórico que estamos resumindo pode mudar antes da chegada do resultado.

Com a compactação em segundo plano habilitada, o Harness pode congelar um prefixo completo a partir do limiar de 90%. A solicitação de saída e os lotes de ferramentas que atravessam o ponto de corte ficam no sufixo. Se houver um limite de solicitações, ainda deve haver espaço para pelo menos duas. Abaixo de 95%, o trabalho em primeiro plano pode continuar assim que a operação é admitida. Ao atingir o limiar de bloqueio, ele espera por uma operação compatível ou recorre à compactação síncrona se não houver nenhuma em andamento cujo resultado possa aproveitar.

### Um segundo de resumo sem outra tarefa para rodar em paralelo

Partimos de 20 turnos e uma janela de contexto de 10.000 tokens. Um modelo controlado por script levava `G = 1,000 ms` para devolver um resumo. Dividimos o trabalho previsto em primeiro plano `W` entre uma ferramenta e uma etapa do modelo. No caso sem sobreposição, a primeira verificação já indicava 96%. Rodamos o loop real do Harness e o operador local em segundo plano com SQLite, com um turno de aquecimento e cinco medidos por modo e por ponto.

A espera adicional é a duração do turno menos a mediana da mesma sequência em primeiro plano com a compactação desligada. `max(0, G − W)` estima quanto tempo de geração ainda resta para o primeiro plano esperar.

| W (ms) | Geração sem sobreposição (ms) | P50 do turno de referência (ms) | P50 adicional no modo síncrono (ms) | P50 adicional em segundo plano (ms) |
| -----: | ----------------------------: | ------------------------------: | ----------------------------------: | ----------------------------------: |
|      0 |                         1,000 |                           31.65 |                            1,018.27 |                            1,033.67 |
|    500 |                           500 |                          582.22 |                            1,038.11 |                              492.00 |
|  1,000 |                             0 |                        1,069.51 |                            1,020.89 |                               28.30 |
|  1,500 |                             0 |                        1,640.77 |                              997.94 |                               18.01 |

Sem sobreposição, o caminho em segundo plano consultou o estado armazenado e acabou recorrendo à compactação síncrona. Custou 15,40 ms a mais. Com 1.500 ms de trabalho útil, a espera adicional caiu para 18,01 ms. Introduzir uma pausa de meio segundo só para chegar a esse valor seria uma troca ruim: o turno inteiro levou 1.658,78 ms, contra 1.097,81 ms com `W = 1,000`.

![O trabalho da ferramenta em primeiro plano se sobrepõe à geração do resumo até o limiar de bloqueio](compaction-overlap.svg "Figura 6. O trabalho útil pode absorver o tempo de geração. Se o uso cruzar os dois limiares de uma vez, todo o resumo fica no caminho crítico.")

Cronometramos as etapas de custo fixo à parte em 30 testes. Congelar o prefixo, adquirir o bloqueio do sistema operacional e registrar a admissão levou 11,68 ms na mediana. Depois da publicação dos objetos, preparar a conclusão da operação e selecionar o checkpoint levou 7,43 ms. As medianas somam 19,11 ms e dão uma ideia do custo de coordenação que sobra. Como os tempos dos turnos incluem variações de escalonamento e da própria referência, a diferença entre duas medianas pode ficar um pouco abaixo dos 500 ms de geração sem sobreposição previstos no cálculo.

### O resumo pode ficar pronto depois que a execução que o pediu terminou

A política básica do Harness e as revisões de agentes do Service deixam a compactação em segundo plano desativada por padrão. O Harness UI a ativa nas novas threads raiz nativas com compactação habilitada. Os dois ambientes permitem uma operação pendente de conclusão por thread. A identidade da operação inclui o comprimento do prefixo e um hash para que a próxima execução possa decidir se um resumo pronto ainda se aplica.

Imagine uma nova execução que atualiza as instruções do sistema depois que a anterior pediu um resumo. O cálculo do hash exclui apenas as entradas do tipo `SystemPromptPart` e preserva as posições das mensagens e a ordem das demais partes. Se o usuário citar as instruções antigas, o texto dele continua contando. Editar um resultado de ferramenta anterior muda o hash. Acrescentar outro resultado de teste depois do corte mantém o prefixo intacto.

Quando há correspondência, o resumo substitui o prefixo com alguma perda de informação e as mensagens mais recentes vêm em seguida. O significado delas se mantém, mas um `provider_response_id` antigo pode reconectar a próxima solicitação a uma conversa remota que ainda contém o prefixo descartado. O Harness limpa esses IDs, os IDs de conversa e os marcadores antigos de compactação do provedor, preservando o texto legível dos resumos anteriores.

No ambiente local, o gerador mantém um [bloqueio de arquivo do sistema operacional por operação](https://github.com/converge-ai-labs/agent-foundation/pull/2408). Uma linha em estado `running` com o bloqueio livre indica que houve interrupção. Quando a thread já não tem consumidor nem gerador ativo, resultados ainda não retirados podem expirar sete dias após `created_at`. No Service, a linha de `compactions` tem uma concessão renovável própria, independente da execução que iniciou o trabalho. Em uma thread ociosa, um resultado não consumido pode expirar sete dias após `completed_at`. Se o responsável pela geração desaparecer, nenhum dos dois ambientes repete a solicitação dele.

O resultado é consumido quando o checkpoint correspondente é selecionado. O Service faz isso no mesmo commit que verifica a concessão. No ambiente local, mudamos as instruções entre execuções, aplicamos o resultado disponível e forçamos um conflito de CAS na atualização do ponteiro atual. A transação foi revertida e o resultado continuou em `ready`. A segunda tentativa de seleção deu certo e só geramos o resumo uma vez. Um [teste separado do histórico](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness/tests/test_background_compaction.py) altera as instruções de sistema tipadas entre outras tarefas e verifica se as instruções atuais e cada entrada intermediária continuam presentes exatamente uma vez.

## A resposta ao comando Parar fica atrás do log da compilação

O sandbox recebe `process.kill` e pode até executar a operação enquanto quem clicou em Parar ainda espera. A solicitação vai em direção ao sandbox. A resposta precisa voltar pela conexão TCP no mesmo sentido que a saída. Uma fila de prioridade no daemon pode colocar a resposta à frente do próximo bloco, mas não à frente de dois megabytes que o kernel já aceitou.

[Como um ambiente de execução roda um comando](/blog/pt-BR/how-an-execution-environment-runs-a-command/) acompanha o percurso do comando por essa conexão. Para ver onde se forma a fila, considere uma transferência com crédito para oito blocos de 64 KiB cada. A 4 MiB/s, esvaziar uma janela cheia leva 125 ms. Quatro fluxos podem colocar 2 MiB à frente da próxima resposta, cerca de meio segundo de transmissão.

### Quatro confirmações com garantias diferentes

O daemon em Rust soma os bytes de dados binários de todos os fluxos do WebSocket reverso, incluindo cabeçalhos de quadros e seletores. Na versão original, quando um quadro fazia o lote atingir ou ultrapassar 64 KiB, o gravador enviava um Ping e esperava o Pong correspondente antes de enviar mais dados. O leitor continua recebendo solicitações enquanto uma gravação está pendente e as respostas de controle podem passar enquanto os dados esperam. Assim que os dados podem ser enviados, `MAX_CONTROL_BURST = 8` dá a vez a eles após oito mensagens de controle consecutivas.

| Sinal                             | O que o remetente pode concluir                                                                                                         |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| Pong do WebSocket                 | A camada de transporte da outra ponta chegou ao Ping depois dos bytes anteriores. A aplicação ainda pode estar processando esses bytes. |
| `CREDIT` do EIP                   | O receptor consumiu um bloco desse fluxo e avançou a posição acumulada. Uma das oito vagas fica livre.                                  |
| `END_ACK` no upload               | O receptor fechou a cópia temporária do upload. Quem lê o destino ainda vê o arquivo anterior.                                          |
| `file.commit_writer` bem-sucedido | O daemon conferiu a quantidade de bytes, o hash e a política do destino e publicou a cópia completa de forma atômica.                   |

A diferença importa quando a conexão cai. Se a limpeza da sessão ocorrer antes da aceitação do commit, ela pode remover a cópia temporária. Se o commit for aceito primeiro, a limpeza deve deixar essa cópia intacta. Se a resposta não chegar depois disso, é preciso conferir o resultado. Um Pong não informa qual arquivo está visível agora.

### O custo de uma ida e volta em um enlace lento

Instalamos na interface de loopback um proxy que limitava a vazão a 4,0 MiB/s e variamos o tempo de ida e volta (RTT). O cliente real em Python lia até o fim um ou quatro fluxos de `file.open_reader` e fazia sondagens `environment.readiness` em sequência, com uma pausa de 30 ms. As sondagens usam a classe `reconcile` e `process.kill` usa `control`. As respostas dos dois compartilham o socket de saída. Medimos a espera com quatro conexões por ponto, variando o instante da primeira sondagem e excluindo as que começaram nos últimos 100 ms da transferência quando já havia amostras anteriores.

No daemon original, transmitir um lote de 64 KiB levava cerca de 16 ms. Com RTT de 50 ms, o gravador passava mais uns 50 ms esperando o Pong. Um fluxo atingiu 0,840 MiB/s. Quatro fluxos compartilhavam o mesmo ciclo de envio e espera e, juntos, atingiram 0,856 MiB/s.

No [#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590), trocamos a vaga única para Ping por uma fila FIFO (`VecDeque`). O gravador começa com espaço para dois lotes e pode enviar o segundo antes de receber o primeiro Pong. A janela varia de 1 a 16 lotes de 64 KiB. O gravador acompanha tanto a quantidade de Pings quanto o número real de bytes à espera de confirmação. Com a janela no máximo, ele para de admitir dados ao atingir 1 MiB. No máximo um quadro já em trânsito pode ultrapassar esse limite.

O gravador estima o atraso na fila como `sample_rtt − min_rtt`. Se a janela estiver cheia e o atraso for de até 20 ms, acrescenta uma vaga. Acima de 35 ms, retira uma. Um RTT menor reduz a referência imediatamente. Para acompanhar uma rota mais lenta, `MinRtt` pode elevar a referência com a menor amostra de uma janela de 10 segundos, considerando só os Pings enviados sem outro Ping pendente. Uma fila persistente de lotes em pipeline, por si só, não eleva a referência.

A [RFC 6455 §5.5.3](https://www.rfc-editor.org/rfc/rfc6455.html#section-5.5.3) permite que a outra ponta envie um único Pong para o mais recente de vários Pings pendentes. Por isso, o Pong correspondente confirma aquele Ping e todos os anteriores. O prazo de 20 segundos é contado a partir do Ping pendente mais antigo.

![Quatro etapas de confirmação do Pong do WebSocket até file.commit_writer, com latência da sondagem de prontidão e vazão de quatro fluxos a 2 ms e 50 ms de RTT](websocket-backpressure.svg "Figura 7. Quatro sinais distinguem o escoamento dos dados do socket da publicação atômica. Com RTT de 50 ms, enviar lotes de 64 KiB em pipeline multiplica a vazão de quatro fluxos por 2,69 e mantém o P50 da sondagem de prontidão em 77,17 ms.")

Comparamos builds de produção do `a13n-envd` no mesmo enlace de 4,0 MiB/s. Dois servidores de teste rodaram sem um limite global por conexão: um manteve o crédito de oito blocos por fluxo e o outro enviou dados sem parar. Com RTT de 2 ms, enviamos 4 MiB por um fluxo ou 2 MiB por fluxo em quatro fluxos. Com 50 ms, reduzimos esses tamanhos pela metade. A vazão é a mediana da taxa agregada. As duas últimas colunas mostram a mesma sondagem de prontidão sob carga.

|   RTT | Fluxos | Vazão antes → depois (MiB/s) | P50 da sondagem antes → depois (ms) | P50 da sondagem, só crédito / envio contínuo (ms) |
| ----: | -----: | ---------------------------: | ----------------------------------: | ------------------------------------------------: |
|  2 ms |      1 |                2.970 → 3.373 |                       11.34 → 33.06 |                                 129.47 / 1,053.45 |
|  2 ms |      4 |                2.934 → 3.359 |                       11.51 → 45.71 |                                 552.66 / 2,117.26 |
| 50 ms |      1 |                0.840 → 2.063 |                       53.25 → 73.49 |                                   131.88 / 565.62 |
| 50 ms |      4 |                0.856 → 2.302 |                       53.33 → 77.17 |                                 548.00 / 1,136.69 |

Com RTT de 50 ms, o pipeline multiplicou a vazão por 2,46 com um fluxo e por 2,69 com quatro. O custo fica mais evidente no enlace de menor latência. Com quatro fluxos, a mediana da sondagem subiu de 11,51 para 45,71 ms, ainda bem abaixo dos 552,66 ms com crédito apenas e dos 2.117,26 ms com envio contínuo. Como as sondagens eram sequenciais, uma resposta lenta atrasava a amostra seguinte. Essas duas últimas medianas abrangem 16 e cinco sondagens, respectivamente.

A 20,0 MiB/s com RTT de 50 ms, o produto da largura de banda pelo atraso é de 1 MiB. Transmitir um lote leva 3,125 ms. Esperar mais 50 ms depois de cada lote impõe ao desenho original um teto teórico de `0.0625 MiB / 0.053125 s ≈ 1.176 MiB/s`. Medimos o gravador com pipeline nesse enlace:

| Fluxos | Transferência por fluxo | Teto com um lote (MiB/s) | Vazão com pipeline (MiB/s) | P50 da sondagem (ms) |
| -----: | ----------------------: | -----------------------: | -------------------------: | -------------------: |
|      1 |                   8 MiB |                    1.176 |                      6.643 |                54.66 |
|      4 |                   4 MiB |                    1.176 |                     10.017 |                76.48 |

### Reservar espaço para a resposta em cada salto

O Service retransmite quadros binários entre o Worker e o Control por um par de Redis Streams. Cada sentido tinha oito vagas, exatamente o número de blocos permitido pelo EIP. O mesmo canal também transporta quadros de vinculação e encerramento. Se chegasse um nono quadro antes que o leitor liberasse uma vaga, o produtor entrava em espera por 20 ms.

O [#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590) ampliou a capacidade de `StreamPair` de 8 para 10 quadros por sentido (`EIP_TRANSFER_WINDOW_CHUNKS + 2`). Assim, cabem um `ATTACH` e oito `CHUNK`, ou oito `CHUNK` e um `END`, sem a espera extra. O limite da fila e as regras do protocolo têm funções distintas: o remetente ainda aguarda a devolução do crédito pendente antes de enviar `END`.

Antes, um quadro na fila custava três idas e voltas ao Redis: verificar o responsável, ler e confirmar. Agora um único script Lua, `_TAKE`, verifica o proprietário e as chaves dos dois fluxos, renova a expiração, lê o próximo quadro após o cursor, confere o tamanho e o exclui, tudo de forma atômica. Quando o fluxo está vazio, ainda usamos um `XREAD` bloqueante seguido de uma confirmação separada. Medimos a retransmissão à parte com uma instância real do Redis 7 e quatro uploads por cenário.

| Enlace com o Redis                       | Upload | Vazão antes → depois (MiB/s) | Fator |
| ---------------------------------------- | -----: | ---------------------------: | ----: |
| Loopback, RTT de cerca de 0.15 ms        |  8 MiB |                46.26 → 59.23 | 1.28× |
| Enlace simulado entre zonas, RTT de 2 ms |  4 MiB |                  3.84 → 5.90 | 1.54× |

Uma solicitação também precisa de uma vaga antes de chegar ao socket. O cliente, o roteador do Service e o daemon em Rust usam os mesmos quatro valores de `AdmissionClass`. A classe `ordinary` cobre tarefas como iniciar comandos. `keepalive` e `control` têm capacidade reservada para manter as sessões ativas e interromper o trabalho. `reconcile` pode usar a capacidade comum e recorrer a uma reserva para consultar o estado. O roteador do Service reserva duas, oito e quatro vagas, respectivamente, para essas três classes. A sessão Python tem vagas separadas para o ciclo de vida, quatro para controle e duas para reconciliação. Se uma fila comum cheia bloqueasse tudo em um único salto, as reservas nos demais seriam inúteis.

O mesmo vale para o tamanho depois da codificação. No Service, o valor padrão de `client_environments.message_bytes` é `M = 4 MiB`. A solicitação muda de formato no roteamento porque o Control reescreve o ID JSON-RPC e pode acrescentar um prazo. A resposta muda de formato na volta.

| Salto                                    | Limite em bytes                         | Motivo da diferença                                                                                                                        |
| ---------------------------------------- | --------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| Solicitação do Worker                    | `min(M, native limit) − 64`             | Reserva 64 bytes para o encaminhamento. Em geral, o limite é `M − 64`.                                                                     |
| Envelope do Redis                        | `M + 8,192`                             | Inclui metadados de roteamento em torno da mesma mensagem interna.                                                                         |
| Resposta retransmitida                   | `max(4,096, B − 32)`                    | `B` é o menor entre o limite de resposta local e o solicitado. O roteador restaura o ID de quem fez a chamada e confere o tamanho de novo. |
| Quadro binário do Service                | `min(1 MiB, native frame limit)`        | Conta o cabeçalho de 24 bytes, a sessão e o identificador do recurso, além dos dados.                                                      |
| Gravação de texto na própria solicitação | `min(1 MiB, max_request_bytes) − 4,096` | Reserva espaço para o envelope de controle e verifica a codificação UTF-8 e os escapes do JSON.                                            |

Quando `file.open_writer` está disponível, gravações de texto maiores passam a usar blocos binários de 64 KiB. `append` continua no método de texto porque ele valida o prefixo existente. Passar a acrescentar dados binários de forma implícita mudaria o critério de validade de um arquivo de texto.

## O que precisa terminar antes da próxima etapa?

| Operação                                    | Onde o trabalho se acumula                                                          | O que precisa ser coordenado                                                                               | Custo que aceitamos                                                                                            |
| ------------------------------------------- | ----------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| Abrir e salvar o histórico                  | Índice de turnos e páginas de conteúdo                                              | Selecionar intervalos do diretório e páginas de conteúdo da mesma origem                                   | Salvar um turno ativo longo ainda exige percorrê-lo inteiro                                                    |
| Reutilizar uma página                       | Percurso da raiz de exibição até os campos pelas páginas de diretório e de conteúdo | Serializar a atualização da data de arquivos antigos e a exclusão sob um mesmo bloqueio de escopo restrito | Duas observações adiam a liberação de espaço e as varreduras elevam os percentis altos de latência de gravação |
| Registrar trabalho local                    | Gravador único do SQLite                                                            | Notificar o resultado após o commit da transação externa                                                   | Lotes mais demorados e leituras simultâneas mais lentas                                                        |
| Supervisionar execuções                     | Espera por conexões e bloqueios de linha                                            | Reservar conexões e validar a concessão no commit                                                          | Conexões extras e processamento de linhas a cada lote                                                          |
| Substituir o contexto                       | Geração do resumo                                                                   | Conferir o prefixo e concluir a operação com o checkpoint selecionado                                      | Perda de detalhes do histórico e pouco benefício quando o uso sobe de uma vez                                  |
| Parar um processo durante uma transferência | Socket compartilhado e retransmissão binária                                        | Limitar o total de bytes sem confirmação nos fluxos e retirar os quadros da fila de forma atômica          | Uma janela maior aumenta a vazão ao custo de mais espera pelas respostas de controle                           |

Quando uma leitura de 64 itens levar segundos, conte os bytes necessários para localizar os itens. Se um sinal de vida com seis instruções SQL estourar o prazo, verifique se chegou a obter uma conexão. Quando Parar demorar a responder, registre tanto a hora de chegada da solicitação quanto a de saída da resposta. Cada par de medições separa o trabalho solicitado daquele que estava à frente na fila.
