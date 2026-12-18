---
title: Como os sandboxes de agentes controlam a rede de saída
description: Acompanhe um upload por HTTPS pelo envd e veja como um namespace de rede do Linux, o DNS da sessão e um proxy em Rust aplicam a lista de domínios permitidos do sandbox.
date: '2026-11-27'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

No [artigo anterior](/blog/pt-BR/how-an-execution-environment-runs-a-command/), o envd iniciou `python analyze.py` em um ambiente de execução. O Python leu os registros de vendas, somou os valores por mês e salvou o gráfico em `/workspace/chart.png`. Deu para fazer tudo isso sem acesso à rede.

Agora o usuário pede ao agente que envie o gráfico ao serviço de relatórios da empresa. Suponha que o nome de host público desse serviço seja `reports.example.com`. Quando o Python tenta se conectar via HTTPS, quem decide se a conexão vai passar?

## Por que restringir o acesso do sandbox à rede de saída?

O gráfico mostra um total por mês. Já o script que o gerou tem acesso a cada venda. Um erro no código de upload ou uma biblioteca de terceiros que se comunica com outro serviço pode enviar registros privados a um destino que o usuário nunca aprovou.

Antes de iniciar o Python, o Harness pode verificar se o agente tem permissão para executar um comando. Mas é o próprio processo em execução que abre as conexões de rede. A linha de comando `python analyze.py` diz pouco sobre quais serviços o script vai acessar. Com uma **política de tráfego de saída**, a aplicação define quais destinos os processos do ambiente podem acessar.

Para essa tarefa, a aplicação pode liberar o acesso apenas ao serviço de relatórios. Isso limita quem pode receber o upload. Ainda cabe ao script selecionar o arquivo correto.

## Quais políticas de tráfego de saída o envd aceita?

Se você está escolhendo onde rodar um sandbox, comece pela página sobre [ambientes de execução](/docs/environments/). A [documentação do Envd](/docs/a13n-envd/) explica como o runtime se conecta ao sandbox responsável por aplicar a política de rede.

Ao abrir uma sessão de execução, a aplicação escolhe um modo de rede dentro dos limites da implantação. A escolha vale para os scripts e seus processos filhos durante toda a sessão.

| Modo         | Acesso à rede                                                   | Quando usar                                                                        |
| ------------ | --------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `deny`       | A sessão não tem rota para destinos externos.                   | Gerar o gráfico localmente.                                                        |
| `controlled` | O envd verifica os destinos de acordo com a política da sessão. | Enviar o gráfico a um serviço aprovado.                                            |
| `inherit`    | A sessão usa o acesso à rede que o ambiente já tem.             | Manter as restrições da implantação, como as regras `allow_out` de um sandbox E2B. |

No modo `controlled`, há duas formas de especificar destinos. Suponha que tanto o serviço de relatórios quanto o site da documentação tenham nomes de host públicos:

- **`public`** permite que o script acesse os dois sites e outros serviços públicos pelo nome, sem precisar listar cada um previamente. Todos os endereços retornados para um nome de host devem ser públicos.
- **`allowlist`** permite apenas os destinos da lista. Se a lista contiver apenas `reports.example.com`, o upload do gráfico será permitido e a conexão com o site da documentação será negada. Os nomes de host precisam corresponder exatamente, sem curingas, e os endereços passam pela mesma verificação para garantir que sejam públicos.

Se o script se conecta diretamente a um endereço IP numérico, esse IP público precisa constar explicitamente na lista de permissões. Para o nosso upload, basta o nome de host do serviço de relatórios.

## Como o envd controla as conexões de um processo no sandbox?

O script usa uma biblioteca HTTP do Python. O código de upload não faz nenhuma chamada ao envd. Como a política entra em ação?

Nas implantações Linux com suporte ao controle de rede de saída, o envd executa os processos da sessão em um **namespace de rede** privado. Neste upload por HTTPS, regras do **nftables** nesse namespace redirecionam a conexão TCP de saída para uma porta local em escuta. O broker do envd, um proxy em Rust que roda na mesma máquina, aceita a conexão e pode abrir outra até um destino aprovado.

![O Python e o nftables rodam no namespace de rede da sessão. O broker do envd roda no mesmo host do sandbox e se conecta ao serviço externo de relatórios.](connection-path.svg "Figura 1. O upload por HTTPS cruza o limite da rede da sessão a caminho do broker.")

As mesmas regras valem se o script trocar de biblioteca HTTP ou iniciar um processo filho para fazer o upload. Mas o proxy recebe uma conexão TCP destinada a um IP, e a lista de permissões indica um domínio. Como o proxy sabe qual nome o script solicitou?

## Por que executar um servidor DNS para a sessão?

Quem configura o envio conhece o serviço de relatórios pelo nome `reports.example.com`. Esse nome pode continuar o mesmo quando o serviço muda de IP. Por outro lado, dois sites podem compartilhar um IP público. Só pelo endereço, o proxy tem poucas pistas sobre qual site o usuário autorizou.

O envd oferece um serviço DNS próprio às sessões com controle de rede. Quando o Python consulta o nome do host de relatórios, o DNS da sessão primeiro verifica se o nome é permitido. Se for, o DNS aloca um endereço **dentro da sessão**, registra qual nome de host ele representa e devolve o endereço ao Python. Se o nome estiver fora da lista de permissões, o DNS já recusa a consulta nessa etapa.

![O serviço DNS verifica reports.example.com e atribui a esse nome um endereço local da sessão.](session-dns.svg "Figura 2. O DNS da sessão mantém o nome do host associado ao endereço que fornece ao Python.")

O Python então se conecta ao endereço recebido. Com esse mapeamento, o broker recupera o nome do host solicitado. Quando está pronto para abrir a conexão com o serviço de relatórios, o broker resolve o nome para obter o endereço público real do serviço.

## Como o proxy em Rust aplica a lista de domínios permitidos?

Acompanhe as três verificações feitas durante o envio:

1. **Qual era o destino original da conexão TCP?** Ao aceitar a conexão redirecionada, o broker lê o IP e a porta de destino originais pela opção de socket `SO_ORIGINAL_DST` do Linux. Neste envio, a porta é 443. Com o IP, o broker localiza `reports.example.com` no mapeamento DNS da sessão e confere se o nome consta na lista de permissões em vigor.
2. **A requisição HTTP indica o mesmo site?** Depois da negociação TLS com o script, o broker lê o cabeçalho HTTP `Host` e o compara com o nome recuperado a partir do IP de destino original. Aqui, tanto `Host: reports.example.com` quanto `Host: reports.example.com:443` correspondem ao nome esperado. O broker rejeita requisições que indiquem outro site.
3. **Para quais endereços o nome do host resolve agora?** O próprio broker faz a resolução. Se alguma resposta contiver um endereço que não seja público, ele recusa a conexão. Caso contrário, conecta-se a um endereço validado, verifica o certificado TLS do serviço de relatórios e encaminha os dados.

![Antes de se conectar ao serviço, o broker compara o nome obtido pelo destino TCP com o cabeçalho HTTP Host.](broker-checks.svg "Figura 3. O mapeamento DNS da sessão e a requisição HTTP fornecem o nome do host de forma independente.")

## A aplicação pode revogar o acesso durante o envio?

Suponha que o usuário cancele o compartilhamento enquanto o envio está em andamento. A aplicação pode remover o nome do host de relatórios da lista de permissões da sessão. O envd recusará novas conexões com esse destino e encerrará as conexões existentes afetadas pela mudança. O Python pode continuar trabalhando no relatório local. Os bytes que o serviço de relatórios já recebeu permanecem lá.

A permissão acompanha a tarefa: dá para gerar o gráfico offline, e a aplicação pode liberar o acesso a um único site para o envio e revogá-lo quando o compartilhamento terminar.
