---
title: Opere e reinicie a WebUI
description: Hospede a WebUI atrás de um proxy reverso, gerencie chaves de acesso, retome execuções após reiniciar e consulte os logs do servidor.
---

Use este guia para operar uma instância do Harness UI para você ou para colaboradores de confiança. Primeiro, [inicie a WebUI e teste uma conversa](webui.md#start-the-server). Quem recebe acesso à instância compartilha as permissões da bancada. Para gerenciar usuários e retomar execuções em outros workers, use o [Service](../a13n-service/index.md).

## Autenticação e armazenamento de chaves

Ao iniciar, o servidor exibe o endereço normal. Se gerar uma chave, exibe também a chave e um link de login que a inclui no fragmento da URL. O navegador remove o fragmento e guarda a chave usada com sucesso no `localStorage` da mesma origem para autenticar requisições de API. **Sair** apaga a chave e fecha as telas protegidas. Os arquivos estáticos não incluem chaves.

A precedência é `--apikey`, `A13N_HARNESS_UI_API_KEY` e, por fim, uma chave nova para o processo. Chaves fornecidas não aparecem na saída, mas argumentos de linha de comando podem ficar visíveis ao sistema operacional. O servidor rejeita chaves vazias ou opções repetidas com valores conflitantes.

`--dangerous-skip-permissions` desativa somente a autenticação Web. As permissões dos agentes e as restrições de compartilhamento continuam valendo. Essa opção não pode ser combinada com uma chave fornecida. `--api-key` e `--dangerously-bypass-permission` continuam disponíveis como aliases de compatibilidade. Confira as [Opções da CLI](command-reference.md#webui) antes de expor o servidor.

## Proxies reversos e endereços públicos

1. Adicione o endereço externo ao YAML principal selecionado. Substitua o esquema, o host e a porta do exemplo pelos valores reais:

   ```yaml
   webui:
     allowed_origins:
       - "https://workbench.example.com:8090"
   ```

2. Configure a terminação TLS e o upgrade para WebSocket. Preserve o `Host` externo (incluindo a porta) e o `Origin` do navegador. Encaminhe o esquema HTTPS com `X-Forwarded-Proto: https`.

3. Se o proxy se conectar de um endereço diferente do loopback `127.0.0.1`, defina `FORWARDED_ALLOW_IPS` no ambiente do processo da WebUI com os IPs ou as redes do proxy vistos por esse processo ou contêiner. Configure o proxy para sobrescrever os cabeçalhos de encaminhamento enviados pelo cliente.

4. Reinicie a WebUI, abra o endereço externo, faça login e teste uma conversa e uma conexão interativa.

A lista de origens verifica esquema, domínio e porta. O exemplo não inclui HTTP nem a porta 443. `[]`, o padrão, restringe a origem ao endereço de escuta; `allowed_origins: ["*"]` aceita qualquer endereço. Em ambos os casos, a autenticação continua valendo e o acesso à API entre origens não é habilitado. Confie apenas nos endereços dos proxies reais. Preserve os cabeçalhos externos em vez de reescrevê-los para loopback e evite aceitar cabeçalhos de encaminhamento de qualquer origem. Consulte [Origens permitidas](configuration.md#webui-allowed-origins).

O pareamento de dispositivos retorna caminhos relativos à raiz, resolvidos a partir da URL do host pareado, com HTTPS e porta públicos preservados. Após aprovar um dispositivo, veja em Configurações se a conexão está ativa e se o sistema operacional concedeu as permissões de desktop.

## Reinicie ou atualize o servidor

1. Salve as alterações privadas do editor.
2. Pressione Ctrl+C uma vez ou envie SIGTERM. Aguarde **WebUI stopped** e o encerramento do processo.
3. Para atualizar, instale o novo pacote após o encerramento, conforme o [Guia de instalação](installation.md).
4. Inicie o novo processo com o mesmo diretório de dados. Confira as conversas interrompidas e eventuais erros de recuperação.

O encerramento normal grava os checkpoints da execução principal e das subordinadas, finaliza os ambientes e registra os dados de retomada de cada grupo de tarefas concluído pelo encerramento. Um grupo lento não bloqueia o trabalho salvo dos demais. Na próxima inicialização, o servidor usa o registro uma vez e continua o trabalho compatível em novas execuções. Os resultados de ferramentas concluídas são preservados sem reenviar as mensagens do usuário.

`shutdown_timeout_seconds` (60 segundos por padrão) define um prazo de tolerância único para o aplicativo. Admissão, pontos de retomada e trabalho ativo usam o tempo restante do mesmo prazo. Pressione Ctrl+C novamente para encerrar a tolerância e adiantar o cancelamento; a limpeza das tarefas e a finalização do armazenamento ainda serão concluídas.

O prazo de tolerância não limita o tempo total de encerramento do processo. Se a execução principal ainda aguarda resposta do modelo quando o cancelamento termina, o último checkpoint de requisição salvo pode ser preservado. Ferramentas inacabadas ou falhas ao gravar checkpoints ou finalizar ambientes excluem aquele grupo de tarefas da retomada. Cancelamento e limpeza também levam tempo, e código Python confiável que ignore o cancelamento pode atrasar a saída. Use um supervisor externo para impor um prazo rígido de encerramento. Aguarde o processo antigo terminar antes de iniciar o novo.

Após encerramento forçado ou falha do processo, a WebUI só retoma automaticamente uma execução principal se ela aguardava resposta do modelo em um checkpoint durável marcado para recuperação. Inicie a WebUI com os mesmos dados para retomar. O modelo pode receber a requisição novamente; os resultados já salvos permanecem no histórico. Subagentes assíncronos ativos não impedem um checkpoint seguro da execução principal, mas não são reiniciados. Seu estado salvo continua disponível e a inspeção indica a ausência do executor local. Uma execução principal interrompida durante o uso de ferramentas, inclusive enquanto aguarda um subagente, fica fora da recuperação automática. Paradas explícitas, threads arquivadas e decisões humanas pendentes permanecem paradas ou em espera. Live, Bot e Memória seguem ciclos de vida próprios.

Consulte o histórico salvo e os logs antes de repetir uma ação com efeito incerto ou refazer uma recuperação que falhou. Antes de chamar o modelo, a recuperação valida a execução original, o checkpoint selecionado e a configuração capturada. Uma tentativa consumida que falhou não é repetida a cada inicialização. Rascunhos de conversas compartilhadas são restaurados dentro dos limites de retenção. Terminais nativos, referências antigas de shell e alterações não salvas do editor não são restaurados. Use versões compatíveis ao substituir uma instância. Para voltar a uma versão anterior, ela precisa ler o novo registro de recuperação.

## Logs e encerramento do servidor

Controle os logs com `process.log_level` e `process.log_format`. INFO mostra a atividade normal da API e as fases de encerramento, com tempo decorrido e tolerância restante. DEBUG acrescenta detalhes sobre arquivos estáticos, sondas de integridade e limpeza. As entradas da API registram modelos de rota, status, duração, códigos e IDs gerados, sem incluir corpos, chaves, valores da query ou caminhos nativos.

| Observação                                                             | O que fazer                                                                                                          |
| ---------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| **Parando a WebUI**                                                    | Aguarde a limpeza. **WebUI stopped** confirma o fim.                                                                 |
| Encerramento lento                                                     | Veja a fase indicada no aplicativo. Pressione Ctrl+C de novo para adiantar o cancelamento sem interromper a limpeza. |
| **Conexão interrompida**                                               | Aguarde a reconexão ou use **Tentar agora**. Se o servidor tiver parado, reinicie-o primeiro.                        |
| `thread_history_continuation_changed` / `thread_continuation_conflict` | Atualize a conversa.                                                                                                 |
| `object_payload_incompatible`                                          | Confira o objeto, a versão e a validação nos avisos de armazenamento. Preserve o diretório de dados.                 |

A reconexão atualiza as informações em tempo real. Revise e reenvie explicitamente as alterações que não foram salvas e as mensagens que não foram aceitas. Uma desconexão do navegador mantém as execuções e os terminais ativos. O nível WARNING oculta o andamento normal.

## Tempo de vida do servidor e do aplicativo

O servidor mantém o aplicativo ativo mesmo sem navegadores conectados. Ao escutar fora do loopback, a instância compartilha suas permissões com uma rede de confiança. Use TLS e controles de acesso adequados. Para isolamento entre locatários, use o Service. `/healthz` e `/readyz`, sem autenticação, expõem um conjunto limitado de informações de atividade e prontidão. A prontidão pode significar que o aplicativo está pronto para a configuração inicial, mesmo sem um modelo cadastrado.

Processos compatíveis da TUI e da WebUI podem usar o mesmo banco de dados local ao atualizar o pacote. As versões compatíveis validam diretamente as tabelas e colunas que exigem, sem apagar registros de migrações mais recentes. Incompatibilidades de armazenamento, continuação, versão ou formato dos dados ainda geram erros. A compatibilidade do banco não transfere a responsabilidade por execuções ativas; os binários publicados mantêm suas próprias verificações.

## Contêineres e arquivos instalados

Instale a distribuição Python no host da bancada. O wheel e o sdist incluem os arquivos compilados da WebUI, dispensando Node.js e um checkout separado do frontend para uso final. Em um contêiner próprio, fixe a versão do pacote e configure o endereço de escuta, a autenticação e os volumes persistentes. A imagem publicada `a13n-sandbox` é destinada aos sandboxes Envd de execução de agentes.

Para desenvolver no repositório, `make webui` compila e instala os arquivos da interface e inicia um servidor em primeiro plano, com configuração e dados isolados em `var/harness-ui/`. Se você não informar uma chave, o comando gera uma e exibe o link de login. Use `WEBUI_ARGS` para opções do servidor e `CLI_ARGS` para opções globais:

```bash
make webui WEBUI_ARGS='--port 9000 --no-share-computer'
```

Consulte o [Guia de desenvolvimento](https://github.com/converge-ai-labs/agent-foundation/blob/main/dev/harness-ui/README.md) para definir dados iniciais e substituir configurações de ambiente.

## Opções e onde configurá-las

Endereço de escuta, porta, autenticação e compartilhamento nativo são opções do processo. Origens adicionais são definidas no YAML principal. Veja todas as opções na [Referência de comandos](command-reference.md#webui).

Para criar um cliente próprio, siga o [Fluxo HTTP](http-api.md). Para integrar no mesmo processo, use o [Aplicativo Python](embedding.md). Para scripts que dispensam um servidor, use a [Execução avulsa](automation-and-troubleshooting.md#automation-and-diagnostics).
