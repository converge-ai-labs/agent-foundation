---
title: MCP Apps interativos
description: Exiba widgets interativos de resultados de ferramentas MCP na WebUI e configure origens de sandbox isoladas em implantações remotas.
---

Os MCP Apps transformam resultados de ferramentas em cartões interativos na WebUI. Por exemplo, um contador pode continuar respondendo a cliques após o agente terminar, pela mesma conexão com o servidor MCP. Esses cartões exibem resultados. Para controlar o navegador, use o [Navegador do host](host-browser.md#browse-on-the-host).

## Ative Apps para servidores selecionados

Você precisa de uma WebUI funcionando e de um servidor MCP que produza Apps. Esta opção exibe cartões interativos para ferramentas MCP que fornecem metadados `ui.resourceUri` e um recurso `text/html;profile=mcp-app`. Use o perfil padrão de MCP Apps; o HTML legado de MCP-UI não é compatível.

1. [Adicione o servidor MCP](mcp.md) ao subdiretório `mcp/` da configuração selecionada. Anote o ID exato do recurso.

2. Acrescente o trecho a seguir ao `a13n-harness-ui.yaml` principal selecionado. Troque `mcp-counter` pelo ID do servidor.

   ```yaml
   webui:
     mcp_apps:
       enabled: true
       servers: [mcp-counter]
   ```

3. Execute `a13n-harness-ui config validate` com a mesma configuração selecionada. Corrija eventuais erros antes de continuar.

4. Reinicie a WebUI, abra uma conversa e peça ao agente para chamar a ferramenta do servidor que produz um App.

5. Confira se aparece um cartão de App ao lado do resultado normal da ferramenta. Se não aparecer, consulte [Solução de problemas](#troubleshooting).

Apps vêm desativados. Na WebUI, os servidores selecionados ficam disponíveis para agentes principais e subagentes sem editar o YAML do agente. Os filtros e as permissões de ferramentas continuam valendo. A TUI e o comando avulso `run` usam suas seleções normais de MCP.

Para testar sem uma conta, prepare o [Ambiente de desenvolvimento a partir do código-fonte](installation.md#run-from-source) e execute o seguinte comando na raiz do repositório:

```bash
make mcp-apps-demo
```

Abra a URL de login exibida, inicie uma conversa e envie `[mcp-app] Open the counter.` Ative as interações no cartão e clique em **Add one** depois que o agente terminar: o valor deve mudar sem iniciar outro turno. Ctrl+C encerra a demonstração e remove o estado temporário. A demonstração usa um modelo com respostas roteirizadas e um servidor stdio real. Veja os pré-requisitos de compilação e a configuração do servidor independente em `examples/mcp-apps/README.md` no checkout.

## Abra e interaja

Um resultado em tempo real pode exibir o App imediatamente. No histórico salvo, escolha **Abrir App** para exibir o resultado original preservado. A abertura não repete a chamada da ferramenta nem se conecta ao servidor.

1. Escolha **Ativar interações** no cartão do host para criar uma visualização com controles ativos para aquele resultado.
2. Use os controles do App. Requisições a ferramentas e recursos do mesmo servidor são verificadas conforme a seleção atual do agente, a visibilidade das ferramentas e as permissões.
3. Se houver pedido de aprovação, confira o servidor, a ferramenta e os argumentos exatos no cartão do host, fora do iframe. Depois, aprove ou negue.
4. Se o resultado de uma operação for incerto, use **Verificar resultado** para consultar o recibo existente. Evite repetir uma gravação que pode já ter acontecido.

Chamadas feitas pelo App tratam `deny` como bloqueio e `ask` como pedido de aprovação. Uma regra `review` permite despachar a chamada sem acionar o modelo revisor ou o revisor personalizado do agente. Chamadas feitas pelo agente mantêm a política normal de revisão. Apps de subagentes também exigem que a rota de delegação original continue selecionada.

Uma solicitação do App pode exigir [Entrada humana de MCP](mcp.md#human-input-from-mcp-servers). Responda na interface do host, fora do iframe, para continuar a operação. Só o resultado final completo pode ser salvo como snapshot do App.

Cada ação afeta uma parte diferente do ciclo de vida:

| Ação                                                                         | Resultado                                                                                        |
| ---------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| Fechar uma visualização                                                      | Encerra os controles e as confirmações pendentes; operações já despachadas ainda podem terminar. |
| Recarregar e clicar em Abrir App                                             | Exibe o resultado original salvo. Mudanças interativas da visualização não são persistidas.      |
| Reativar                                                                     | Verifica as permissões atuais e permite que o App consulte o estado atual do servidor.           |
| Concluir uma execução ou desconectar o navegador                             | Mantém ativa uma conexão elegível com o servidor gerenciada pelo host.                           |
| Encerrar o host, fechar a conexão, desativar o vínculo ou descartar a thread | Encerra a conexão. A WebUI não restaura o estado privado do servidor.                            |

As conexões não expiram por inatividade. Se um servidor falhar, não há reinicialização silenciosa nem repetição de chamadas de negócio. Remover uma seleção MCP comum do agente mantém o servidor disponível enquanto ele ainda estiver selecionado para Apps. Remover a seleção de Apps desativa o vínculo que oferece Apps. Uma seleção comum independente segue `mcp.host_owned_servers`. Alterações de seleção valem a partir das próximas execuções.

## Inclua contexto quando necessário

Para incluir um valor do App em uma mensagem:

1. Use a ação do App que oferece texto ou contexto estruturado.
2. Confira e selecione o valor no cartão do host.
3. Escreva uma mensagem normal no campo de conversa e envie.

O envio captura os valores exatos selecionados nos Apps montados na conversa da aba atual. Contexto não selecionado fica fora da mensagem; seleções ausentes ou desatualizadas geram erro visível. Cada valor tem limite de 64 KiB, e o envio aceita até oito visualizações. O modelo recebe os dados externos com identificação da origem em mensagens comuns. Mensagens de orientação durante uma execução não incluem contexto do App.

Um App também pode propor uma mensagem separada. Confira o texto e o destino e escolha **Enviar uma vez** ou **Recusar** fora do iframe. Um App de subagente propõe encaminhar a mensagem à conversa principal responsável. Se ela estiver ocupada, rejeita a proposta imediatamente e preserva seu rascunho. Se o resultado for incerto, consulte o recibo antes de agir novamente.

## Links externos

Confira o destino mostrado no cartão do host e clique para abri-lo. O host abre links HTTP(S) confirmados em nova aba, sem que a página aberta possa acessar a bancada. O host rejeita links com credenciais embutidas ou que apontem para a origem da WebUI ou do sandbox. A abertura dispensa conexão MCP ativa.

## Origens locais, Docker e proxy reverso

Os Apps rodam em um iframe de origem opaca, por meio de um proxy de sandbox com origem separada. O servidor desse proxy pertence à WebUI e fica separado do ambiente de execução do agente. Ele não oferece API autenticada do host nem login. Não encaminhe cabeçalhos de autenticação ou cookies do host a esse servidor.

### Desenvolvimento na mesma máquina

Se o navegador e a WebUI rodam na mesma máquina, use os padrões: `127.0.0.1` e uma porta livre escolhida automaticamente. Outros dispositivos não alcançam essa URL de loopback. Para acesso remoto, informe uma origem que o navegador consiga acessar.

### Contêiner ou WebUI remota

Para uma WebUI publicada em `https://chat.example.com`, configure uma origem diferente para o sandbox, como `https://apps.example.net`:

1. Acrescente o trecho abaixo ao YAML principal, usando o ID do servidor e o hostname real do sandbox.

   ```yaml
   webui:
     mcp_apps:
       enabled: true
       servers: [mcp-counter]
       sandbox:
         bind: 0.0.0.0
         port: 8766
         public_url: https://apps.example.net
   ```

2. Permita que o proxy reverso acesse a porta 8766. Encaminhe `https://apps.example.net/sandbox.html` ao servidor do sandbox, preservando a query string e os cabeçalhos de segurança da resposta.

3. Use HTTPS nas duas origens públicas. Mantenha o tráfego do sandbox separado dos endpoints de API e autenticação do host e não encaminhe credenciais do host ao sandbox.

4. Reinicie a WebUI. No navegador remoto, chame uma ferramenta que produza um App e confira se é possível abrir o cartão e ativar as interações.

`public_url` recebe apenas uma origem com esquema, host e porta, como `https://apps.example.net`, sem caminho no final. Ela precisa ser diferente da origem da WebUI. Prefira um hostname distinto que não receba os cookies do host definidos para o domínio. Para um proxy na mesma máquina, mantenha `bind: 127.0.0.1` e encaminhe a porta fixa. Em testes Docker locais via HTTP, publique portas diferentes para a WebUI e o sandbox e anuncie uma origem do sandbox acessível ao navegador.

| Opção                | Padrão      | Quando alterar                                                            |
| -------------------- | ----------- | ------------------------------------------------------------------------- |
| `enabled`            | `false`     | Use `true` para oferecer Apps.                                            |
| `servers`            | `[]`        | Selecione os IDs exatos dos recursos de servidor de Apps.                 |
| `sandbox.bind`       | `127.0.0.1` | Use um endereço IP literal acessível quando o proxy estiver fora do host. |
| `sandbox.port`       | `0`         | Defina uma porta fixa para encaminhamento.                                |
| `sandbox.public_url` | `null`      | Obrigatório quando a WebUI escuta em um endereço fora do loopback.        |

Wheels e sdists instalados incluem o sandbox e os arquivos compilados do host. Rodar a WebUI instalada ou reconstruir o wheel a partir de um sdist dispensa Node.js. Para preparar os arquivos a partir do repositório, use Node.js.

## Solução de problemas

| Sintoma                                                      | O que conferir ou fazer                                                                                                                                                                                                                                                                                   |
| ------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Cartão do App não aparece                                    | Confira se Apps está ativado e se o ID do servidor está correto. Reinicie a WebUI e chame uma ferramenta que produza um App. Resultados antigos sem metadados de App não ganham cartão retroativamente.                                                                                                   |
| Sandbox indisponível                                         | Confira o endereço de escuta, conflitos de porta e a origem pública e reinicie. Resultados comuns em texto continuam disponíveis. Não há alternativa que execute o HTML na origem da WebUI.                                                                                                               |
| Falha de inicialização                                       | A negociação do SDK entre navegador e sandbox excedeu 15 segundos. Confira erros no navegador e as origens declaradas para recursos e CSP. Conexões com o servidor MCP não expiram por inatividade.                                                                                                       |
| Ativação falha após uma alteração                            | Pode ter mudado uma permissão, o vínculo de servidor, a rota do subagente ou o contrato da ferramenta original. Se for apropriado, chame a ferramenta novamente com a configuração atual.                                                                                                                 |
| Limite de operações atingido                                 | Feche e reabra a visualização. Cada visualização retém até 128 requisições de ferramenta, de até 256 KiB cada.                                                                                                                                                                                            |
| Arquivos externos não carregam                               | Confira as origens exatas declaradas para recursos e conexões. A origem do host e permissões com curingas não são aceitas. Arquivos externos também podem impedir a exibição offline.                                                                                                                     |
| App exige armazenamento do navegador ou recursos não aceitos | O perfil é compatível com exibição embutida, ferramentas e recursos do mesmo servidor, contexto textual ou estruturado, mensagens, links externos e mudanças de tema. Armazenamento com origem estável, contexto de imagem, ferramentas de modelo fornecidas pelo App e tela cheia não estão disponíveis. |
