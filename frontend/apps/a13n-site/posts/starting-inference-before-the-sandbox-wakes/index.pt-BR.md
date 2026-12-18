---
title: Como iniciar a inferência antes de o sandbox ficar pronto
description: O a13n Service reutiliza observações de escopo limitado do workspace para iniciar a inferência enquanto o sandbox é ativado. Um modelo ilustrativo de latência compara preparação antecipada, aquecimento em paralelo e ativação sob demanda.
date: '2026-12-11'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

O sandbox só precisa estar no caminho crítico das operações que dependem dele. Tarefas que exigem muito processamento e usam workspaces sensíveis à latência de E/S podem usar o NVMe local do sandbox para evitar a latência de rede de uma montagem NFS. Com essa escolha, o acesso ao workspace depende de o sandbox estar pronto. Se o contexto inicial vier de uma leitura direta do sistema de arquivos, todo o tempo de ativação entra no caminho crítico da primeira requisição ao modelo: de 0,5 s a 5 s nos exemplos a seguir.

O [a13n Service](/docs/a13n-service/) pode iniciar a inferência com as últimas observações autorizadas do workspace enquanto prepara o sandbox em paralelo. A primeira ferramenta que precisa do sandbox espera apenas o tempo restante da preparação. Quando a execução pode terminar só com texto, o modo sob demanda permite manter o sandbox desligado.

## Prepare o sandbox quando a execução precisar dele

O [guia de ambientes de execução](/docs/environments/) explica como preparar e reutilizar ambientes. Para acompanhar o caminho de um comando após a preparação, veja [como um ambiente de execução executa um comando](/blog/pt-BR/how-an-execution-environment-runs-a-command/).

O Service fixa as montagens de ambiente para a execução (Run) e valida a seleção antes de criar as fontes do Harness. O valor efetivo de `lazy_environment` determina quando o Service prepara as instâncias. Quando precisa de acesso direto, o Harness abre uma execução no ambiente por meio da fonte correspondente.

| `lazy_environment` | Quando começa a preparação                                                                                                                                                        | De onde vem o contexto do workspace na primeira requisição ao modelo                          |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `eager`            | Antes de iniciar o Harness. O Service espera até que todas as instâncias fixadas estejam prontas.                                                                                 | Diretamente do sistema de arquivos.                                                           |
| `warmup`           | Em paralelo com a inferência quando o agente raiz ou um agente filho inline tem Files, Shell ou Computer habilitado. A ferramenta aguarda a mesma operação durável de preparação. | Das observações autorizadas do snapshot enquanto a execução no ambiente ainda não foi aberta. |
| `on_demand`        | Na primeira operação que exige a instância. A necessidade de colocar entradas no ambiente pode disparar a preparação antes da inferência.                                         | Das observações autorizadas do snapshot enquanto a execução no ambiente ainda não foi aberta. |

O padrão é `on_demand`. Se o aquecimento já tiver assumido uma operação do provedor, ele pode continuar mesmo após o encerramento de uma execução só de texto. Esse é o custo de reduzir a latência com o aquecimento: o Service pode consumir recursos do sandbox antes de saber se o modelo vai chamar uma ferramenta.

## Inicialização com observações de escopo limitado

O `EnvironmentBootstrapSnapshot` do Harness é um registro independente, desvinculado do provedor e relativo à raiz de uma única montagem. O Service o armazena no PostgreSQL para a instância de ambiente selecionada e o diretório de trabalho canônico. O Harness processa cada solicitação de observação pela rota normal de arquivos, respeitando o limite de permissões da montagem. Assim, a mesma rota controla as leituras diretas e o contexto obtido do snapshot.

Uma `FileBootstrapObservation` registra um trecho inicial de texto com tamanho limitado e um indicador de truncamento, ou a ausência confirmada do arquivo. Um trecho salvo só vale para o mesmo caminho e os mesmos limites de leitura. A ausência confirmada vale para qualquer limite de leitura naquele caminho. Se não houver registro, o estado é **desconhecido**. Uma `ProjectGuidanceObservation` registra um índice superficial de caminhos de `AGENTS.md` e diretórios de skills, com um indicador de índice incompleto. Uma `WorkspaceOutlineObservation` registra uma visão geral do workspace para um perfil de varredura específico.

Uma observação opcional de estado desconhecido aguarda a ativação. Quando o contexto exige um arquivo explícito e não há trecho inicial aproveitável, o Harness pode abrir a montagem antes da inferência. Se o cache indicar que esse arquivo está ausente, o Harness confere diretamente no sistema de arquivos. Para contexto opcional, pode usar de imediato a última observação e depois conciliá-la com o estado real do workspace após a ativação.

O Service também monta o catálogo de skills da raiz da conversa a partir de manifestos fixados no PostgreSQL. Assim, o primeiro prompt pode incluir o catálogo junto com as observações do workspace antes de abrir a montagem principal. Os arquivos das skills são materializados quando essa montagem é aberta para uso.

## Como calcular a sobreposição

Os tempos a seguir são ilustrativos. Consideramos um único sandbox e, nos dois modos de preparação adiada, todo o contexto da primeira requisição está disponível sem abrir o sandbox. A contagem começa assim que a preparação ou o envio da requisição ao modelo poderia começar. Suponha que o modelo leve **0,7 s até o primeiro token (TTFT)** e que passem **1,5 s entre o envio da requisição e o momento em que a primeira chamada a uma ferramenta do sandbox fica pronta**. Seja `W` o tempo entre o início da preparação e o momento em que o sandbox fica pronto. O cálculo exclui o custo comum de envio, a abertura da execução, as verificações do diretório de trabalho e o tempo de execução da própria ferramenta. O tempo de início da ferramenta indica quando tanto a chamada do modelo quanto o sandbox estão prontos.

Em `eager`, o envio da requisição ao modelo espera `W`. O primeiro token chega em `W + 0.7 s` e a ferramenta pode começar em `W + 1.5 s`. Em `warmup`, os dois processos começam juntos: o primeiro token chega em `0.7 s` e a ferramenta pode começar em `max(W, 1.5 s)`. Em `on_demand`, o primeiro token também chega em `0.7 s`, mas a ferramenta inicia a preparação em `1.5 s` e pode executar em `1.5 s + W`.

| Exemplo de sandbox | Ativação | Antecipada: token / ferramenta | Aquecimento + snapshot: token / ferramenta | Sob demanda: token / ferramenta |
| ------------------ | -------- | ------------------------------ | ------------------------------------------ | ------------------------------- |
| Contêiner aquecido | 0,5 s    | 1,2 / 2,0 s                    | 0,7 / 1,5 s                                | 0,7 / 2,0 s                     |
| microVM pausada    | 2,0 s    | 2,7 / 3,5 s                    | 0,7 / 2,0 s                                | 0,7 / 3,5 s                     |
| Retomada a frio    | 5,0 s    | 5,7 / 6,5 s                    | 0,7 / 5,0 s                                | 0,7 / 6,5 s                     |

![Três tempos de ativação simulados com preparação antecipada, aquecimento em paralelo com snapshot e preparação sob demanda. Cada linha marca o primeiro token do modelo e o momento em que a primeira ferramenta pode começar.](startup-timeline.svg "Figura 1. Neste cenário, até 1,5 s da preparação do sandbox transcorre durante o primeiro turno do modelo graças ao aquecimento em paralelo.")

A sobreposição corresponde ao menor de dois tempos: o de ativação e o que o modelo leva para solicitar a primeira ferramenta do sandbox. Neste cálculo, a ativação de 2,0 s deixa 0,5 s de espera para a ferramenta, e a de 5,0 s deixa 3,5 s. Se o modelo solicitar uma ferramenta após apenas 0,5 s, o aquecimento pode absorver no máximo 0,5 s em ambos os casos. Para tarefas só de texto que dispensam contexto em tempo real, o modo sob demanda inicia a inferência com a mesma antecedência e pula toda a preparação.

## Capture no encerramento de uma execução e reutilize nas próximas

O Harness registra solicitações de captura para os caminhos e perfis que usa na inicialização. Ao fim de uma Run, se a execução no ambiente já estiver aberta, o Harness relê essas observações enquanto o sandbox e o cliente de arquivos ainda estão ativos. A leitura segue as permissões normais de arquivos e a autorização da tentativa (Attempt) atual. O ciclo de captura tem **limite de 2 s e proteção contra cancelamento**. Na etapa de encerramento da Run, o Service tenta persistir as observações coletadas no PostgreSQL, sem garantia de sucesso e com uma nova verificação de autorização para a gravação. Uma eventual pausa ou parada por inatividade é uma operação separada do ciclo de vida do provedor. Quando a captura e a persistência têm sucesso, o registro já está no PostgreSQL antes de essa operação começar.

Na próxima Run, o registro pode fornecer contexto antes da abertura da execução no ambiente, inclusive durante o aquecimento. Assim que uma ferramenta abre a montagem, o Harness atualiza o contexto dos arquivos com dados lidos diretamente do ambiente na próxima entrada ou entrega de resultados de ferramentas. O Harness acrescenta os blocos alterados em `REQUEST_EPILOGUE`. Quando a atualização ocorre na entrega de resultados, esses blocos vêm depois dos resultados normais das ferramentas. Para os blocos que não mudaram, o Harness reutiliza o histórico preservado, mantendo estável o prefixo anterior do prompt para aproveitar o cache. Essa atualização única do prompt e a captura posterior no encerramento cumprem funções diferentes: a primeira atualiza a conversa em andamento e a segunda registra o estado final do workspace para uma execução futura.

![A Run N captura as observações ao fechar a execução no ambiente e as salva no PostgreSQL antes da pausa ou parada por inatividade. A Run N+1 usa essas observações na inferência durante o aquecimento e atualiza o contexto com os arquivos atuais após a abertura.](lifecycle-loop.svg "Figura 2. A captura no encerramento preserva as observações durante o período de inatividade. Após a ativação, o contexto é atualizado com dados atuais. O próximo encerramento pode registrar uma nova observação.")

## Limite a retenção e impeça gravações desatualizadas

O Service limita o JSON serializado de cada snapshot a **256 KiB** e mantém por instância os **oito diretórios de trabalho observados mais recentemente**. Dentro da mesma geração, uma captura parcial preserva as observações anteriores se o snapshot combinado couber no limite. Dados alterados podem ser gravados de imediato. Se o conteúdo efetivo não mudar, o Service atualiza apenas `observed_at`, no máximo uma vez a cada **5 s**. Esse intervalo regula a ordem de retenção por data de observação. A observação salva continua disponível entre as atualizações.

O Service verifica a geração atual da instância mantendo um bloqueio na linha pai. Na mesma geração, uma captura anterior ao `observed_at` da linha é descartada. Se uma nova captura exceder o limite ou não puder ser representada em JSONB no PostgreSQL, o Service armazena um snapshot vazio e avança o marco temporal que protege a gravação. O registro vazio indica estado **desconhecido** e impede que uma captura mais antiga restaure contexto já substituído enquanto a linha estiver retida. A exclusão lógica limpa as observações na mesma transação. Uma instância substituta começa sem observações.

![Observações de presença, ausência e estado desconhecido passam por um controle de gravação por geração e horário de observação. Capturas que não podem ser representadas geram um snapshot vazio e avançam o marco temporal.](snapshot-fencing.svg "Figura 3. Os limites de armazenamento se aplicam às observações. O controle de gravação ordena as capturas, inclusive o registro vazio de uma captura que não pode ser representada.")

O [PR #1866](https://github.com/converge-ai-labs/agent-foundation/pull/1866) permite iniciar a inferência sem esperar que um ambiente opcional fique pronto. A escolha passa a ser operacional: a preparação antecipada espera o ambiente ficar pronto antes de cada primeira requisição, o aquecimento prepara o ambiente em paralelo com o primeiro turno do modelo e o modo sob demanda só consome tempo de sandbox quando alguma operação precisa dele.
