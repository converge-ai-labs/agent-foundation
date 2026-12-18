---
title: Referência de comandos
description: Consulte os subcomandos da CLI a13n-harness-ui, as opções globais e os comandos interativos da TUI, como /agent, /model, /steer, /goal e /resume.
---

Os comandos de shell iniciam e gerenciam o Harness UI. Os comandos de barra controlam conversas dentro da TUI. Encontre sua tarefa na tabela e consulte a referência para ver os argumentos exatos.

| Quero…                                             | Comando                                           | Guia                                              |
| -------------------------------------------------- | ------------------------------------------------- | ------------------------------------------------- |
| Configurar meu primeiro agente                     | `a13n-harness-ui setup`                           | [Configuração inicial](setup.md)                  |
| Conversar no terminal                              | `a13n-harness-ui`                                 | [Uso da TUI](everyday-use.md)                     |
| Conversar no navegador                             | `a13n-harness-ui webui`                           | [WebUI](webui.md)                                 |
| Conectar um editor ou cliente ACP                  | `a13n-harness-ui acp`                             | [Agent Client Protocol](agent-client-protocol.md) |
| Enviar uma mensagem avulsa por script              | `a13n-harness-ui run "PROMPT" --format json`      | [Automação](automation-and-troubleshooting.md)    |
| Localizar ou validar meus arquivos de configuração | `a13n-harness-ui config path` / `config validate` | [Configuração](configuration.md)                  |
| Inspecionar a execução local                       | `a13n-harness-ui environment status`              | [Ambientes](environments-and-projects.md)         |
| Consultar a autenticação                           | `a13n-harness-ui auth status`                     | [Modelos e contas](models-and-authentication.md)  |

## Uso no shell

```console
a13n-harness-ui [GLOBAL OPTIONS] [COMMAND] [COMMAND OPTIONS]
```

Passe as opções globais antes do comando. O exemplo a seguir valida outra árvore de configuração:

```bash
a13n-harness-ui --config ./a13n-harness-ui.yaml config validate
```

Omita `COMMAND` para abrir a TUI. Use `-h` ou `--help` em qualquer nível, por exemplo, `a13n-harness-ui run --help`. A ajuda e `--version` encerram o processo sem inicializar aplicativo, banco de dados, modelo ou ambiente.

Argumentos em maiúsculas representam valores que você deve informar. Colchetes indicam argumentos opcionais nos exemplos de sintaxe. As tabelas distinguem os padrões de parsing das opções carregadas da [Configuração](configuration.md).

### Opções globais

| Opção                   | Valor                     | Efeito quando informada                                                                        |
| ----------------------- | ------------------------- | ---------------------------------------------------------------------------------------------- |
| `--config`              | Caminho YAML              | Seleciona a árvore de configuração. A raiz padrão é `~/.a13n-harness-ui/a13n-harness-ui.yaml`. |
| `--data-root`           | Caminho de diretório      | Substitui o diretório raiz dos dados locais.                                                   |
| `--resume`              | ID da thread              | Abre uma conversa salva.                                                                       |
| `--agent`               | ID do agente              | Seleciona o agente para uma nova conversa.                                                     |
| `--environment-mode`    | `full-control`, `sandbox` | Seleciona um modo integrado para uma nova conversa.                                            |
| `--environment-profile` | ID do perfil              | Seleciona um perfil personalizado para uma nova conversa.                                      |
| `--display`             | `concise`, `detailed`     | Substitui `display.mode`, cujo padrão configurado é `concise`.                                 |
| `--no-update-check`     | Flag                      | Pula a verificação de atualizações da TUI ou WebUI nesta invocação.                            |
| `--version`             | Flag                      | Mostra a versão instalada e encerra.                                                           |

Por padrão, as opções ficam sem valor e as flags ficam desativadas. Use `--environment-mode` ou `--environment-profile`, pois são mutuamente exclusivas. `--resume` é incompatível com opções de agente, ambiente ou título de uma nova conversa. Retome a conversa primeiro e depois altere a seleção na TUI.

## Comandos

Cada seção a seguir mostra um subcomando de `a13n-harness-ui`. Quando houver `--format text|json`, o padrão é `text`. Comandos de autenticação e plugins podem alterar o armazenamento local. Consultas `config` também abrem o estado do aplicativo.

### `webui`

Inicia em primeiro plano o servidor para o navegador. Conclua a [Configuração de acesso à WebUI](webui.md) antes de expô-lo a outras máquinas.

| Opção                                                             | Padrão          | Finalidade                                                                                                                |
| ----------------------------------------------------------------- | --------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `--host ADDRESS`                                                  | `127.0.0.1`     | Endereço de escuta IPv4 ou IPv6.                                                                                          |
| `--port PORT`                                                     | `8765`          | Porta TCP de 1 a 65535.                                                                                                   |
| `--apikey KEY`, `--api-key KEY`                                   | Sem valor       | Substitui `A13N_HARNESS_UI_API_KEY`. O valor fica visível nos argumentos do shell.                                        |
| `--dangerous-skip-permissions`, `--dangerously-bypass-permission` | Desativado      | Desativa a autenticação Web e mantém as permissões do agente.                                                             |
| `--share-computer` / `--no-share-computer`                        | Ativado         | Compartilha arquivos do host, alterações do Git e terminal com as permissões da conta do servidor no sistema operacional. |
| `--browser-no-sandbox` / `--browser-sandbox`                      | Sandbox ativado | Sobrescreve `A13N_HARNESS_UI_BROWSER_NO_SANDBOX`.                                                                         |

`--no-share-computer` também desativa o painel do navegador do host, sua detecção e sua automação. O compartilhamento do host é independente das permissões do agente.

Execute o host do navegador com uma conta sem root e o sandbox do Chromium ativo. Desative o sandbox apenas se o host tiver isolamento próprio e essa for uma escolha explícita. Sem essa opção, o servidor rejeita a execução como root. `--browser-sandbox` restabelece a proteção mesmo quando a variável de ambiente a desativa. Configure separadamente os [Caminhos de executáveis do navegador](configuration.md#host-browser).

### `envd update`

Atualiza a instalação nativa do Envd sem abrir o aplicativo. Antes de atualizar, pare os daemons que usam a instalação. Sem indicação de um executável, o comando prepara a versão gerenciada selecionada pelo cliente Python.

| Opção               | Padrão     | Finalidade                                                                                        |
| ------------------- | ---------- | ------------------------------------------------------------------------------------------------- |
| `--executable PATH` | Sem valor  | Atualiza o executável independente em `PATH`.                                                     |
| `--version VERSION` | Sem valor  | Seleciona uma versão nativa exata. Instalações gerenciadas continuam fixadas à versão do cliente. |
| `--check`           | Desativado | Consulta a atualização sem instalar.                                                              |
| `--force`           | Desativado | Reinstala a versão selecionada. Incompatível com `--check`.                                       |

Veja como atualizar em [Manutenção do Envd](automation-and-troubleshooting.md#logs-updates-and-exit).

### `update`

Atualiza imediatamente a instalação atual feita com `uv tool`. O comando dispensa argumentos adicionais e outra confirmação. Não abre a TUI nem a configuração inicial.

### `setup`

Abre a configuração inicial interativa de modelo, limite de contexto e permissões de execução. Adicione `--advanced` para escolher explicitamente contexto, raciocínio, revisão de ferramentas, subagentes e instruções.

### `add agent`

Cria outro agente sem alterar agentes e padrões existentes. Adicione `--advanced` para personalizar raciocínio, revisão de ferramentas e instruções.

### `add model`

Cria um modelo reutilizável sem criar ou mudar um agente. Adicione `--advanced` para personalizar o contexto e o raciocínio em modelos por assinatura.

### `run`

Envia uma única mensagem e encerra ao final da operação. Use `--format json` quando um script precisar do ID da thread, do estado ou do resultado estruturado.

```bash
a13n-harness-ui run "Reply with one short sentence." --format json
```

| Argumento ou opção                 | Padrão      | Finalidade                                                  |
| ---------------------------------- | ----------- | ----------------------------------------------------------- |
| `PROMPT`                           | Obrigatório | Texto da mensagem. Coloque-o entre aspas se houver espaços. |
| `--resume THREAD_ID`               | Sem valor   | Continua uma thread salva.                                  |
| `--agent AGENT_ID`                 | Sem valor   | Escolhe o agente para uma nova thread.                      |
| `--environment-mode MODE`          | Sem valor   | Escolhe `full-control` ou `sandbox` para uma nova thread.   |
| `--environment-profile PROFILE_ID` | Sem valor   | Escolhe um perfil personalizado para uma nova thread.       |
| `--title TITLE`                    | Sem valor   | Dá um título a uma nova thread.                             |
| `--format text\|json`              | `text`      | Seleciona o formato da saída.                               |

`run` sempre roda sem supervisão. Para trabalho que exige aprovação, use uma interface interativa. `run --resume` preserva o projeto e os diretórios raiz salvos na thread. Se uma decisão salva impedir o início, resolva-a numa interface interativa antes de tentar novamente.

### `acp`

Disponibiliza o [Agent Client Protocol v1](agent-client-protocol.md) via `stdin` e `stdout` no macOS, Linux e Windows. Os diagnósticos saem em `stderr`.

| Opção          | Padrão     | Finalidade                                                                                                                     |
| -------------- | ---------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `--unattended` | Desativado | Oculta ferramentas que exigem entrada humana em vez de encaminhar ao cliente pedidos de autorização para chamadas individuais. |
| `--setup`      | Desativado | Abre `setup` interativo para conectar um modelo. Incompatível com `--unattended`.                                              |

Passe `--config`, `--data-root` e `--no-update-check` antes de `acp`. O comando rejeita `--resume`, `--agent`, `--environment-mode` e `--environment-profile`, pois o ACP seleciona a thread pelo protocolo e usa os padrões de agente e ambiente da configuração.

### `storage compact`

Recupera espaço não utilizado no banco de metadados SQLite local. Antes de executar, feche todos os aplicativos Harness UI e clientes SQLite externos que usam o mesmo diretório de dados. Reserve espaço livre de até duas vezes o tamanho do banco.

| Opção                    | Padrão      | Finalidade                                                                                                    |
| ------------------------ | ----------- | ------------------------------------------------------------------------------------------------------------- |
| `--busy-timeout SECONDS` | 30 segundos | Tempo máximo de espera por um bloqueio no SQLite (0 a 60 segundos). Aplica-se somente a esperas por bloqueio. |

### `config path`

Exibe `configuration_path` e `data_root`. Use o primeiro para localizar o YAML principal e os diretórios de recursos adjacentes. Aceita `--format text|json`.

### `config validate`

Valida a árvore de configuração selecionada e relata erros locais de YAML ou schema e avisos de capacidades (`--format text|json`). Depois, envie uma mensagem de teste para verificar a conectividade do provedor ou do MCP.

### `config show`

Mostra a configuração aceita. Aceita `--format text|json`. Se a validação de uma edição falhou, a configuração em uso pode ser diferente dos arquivos atuais no disco.

### `config subagents`

Lista os subagentes fornecidos pelo pacote e mostra quais estão incluídos. Aceita `--format text|json`.

### `import subagents`

Mostra uma prévia da conversão de definições de subagentes externos. Revise os candidatos antes de repetir o comando com `--apply` para gravar as importações prontas.

```bash
a13n-harness-ui import subagents --product codex --scope project --project-root .
```

| Opção                 | Padrão                | Finalidade                                                 |
| --------------------- | --------------------- | ---------------------------------------------------------- |
| `--product PRODUCT`   | Obrigatório           | `claude-code`, `cursor` ou `codex`.                        |
| `--scope SCOPE`       | Obrigatório           | `user` ou `project`.                                       |
| `--project-root PATH` | Sem valor             | Diretório de origem. Obrigatório para o escopo de projeto. |
| `--user-home PATH`    | Seu diretório pessoal | Diretório pessoal de origem no escopo de usuário.          |
| `--apply`             | Desativado            | Grava todos os candidatos prontos.                         |
| `--format text\|json` | `text`                | Seleciona o formato da saída.                              |

A importação grava os arquivos de subagentes convertidos. Selecione os que deseja usar na [Configuração do agente](agents-and-subagents.md).

### `plugin install`

Instala um Content Plugin pelo Git: `plugin install REPOSITORY`. Use `--plugin ID` se o repositório tiver vários plugins e `--ref REF` para escolher uma branch, tag ou commit. Por padrão, as duas opções ficam sem valor. Aceita `--format text|json`.

### `plugin list`

Lista os Content Plugins instalados e seus diretórios editáveis. Aceita `--format text|json`.

### `plugin uninstall`

Exclui um plugin com `plugin uninstall PLUGIN_ID`. O comando remove permanentemente o diretório instalado, inclusive alterações locais, sem pedir outra confirmação. Faça backup das edições antes de executar. Aceita `--format text|json`.

### `environment list`

Lista modos e perfis de ambiente disponíveis. Aceita `--format text|json`.

### `environment status`

Consulta a instalação e o estado do runtime local do Envd. A consulta não baixa arquivos, não inicia o daemon e não pede permissões de desktop. Aceita `--format text|json`.

### `environment check`

Prepara um perfil integrado e verifica se está pronto, sem alterar o padrão salvo. A preparação pode baixar a versão correspondente do Envd.

```bash
a13n-harness-ui environment check --profile environment-envd
```

`--profile` aceita `environment-native`, `environment-envd`, `environment-desktop` ou `environment-sandbox`. O padrão é `environment-envd`. Também aceita `--format text|json`. O código de saída `0` indica que o perfil está pronto; `1` indica falha na preparação.

Para usar `environment-desktop`, ative primeiro o Computer Use nas configurações do runtime e reinicie o Harness UI. A verificação pode pedir permissões do sistema operacional no host do Harness. Consulte [Configuração do Envd local](environments-and-projects.md#manage-local-envd).

### `environment configure`

Prepara um perfil e salva como padrão para novas conversas. `--profile` é obrigatório e aceita as mesmas opções de `environment check`. Também aceita `--format text|json`.

A preparação bem-sucedida retorna `0`. Se falhar, retorna `1` e preserva o padrão anterior. Threads existentes mantêm suas seleções. A preparação de desktop tem os mesmos pré-requisitos de `environment check`.

### `doctor`

Exibe diagnósticos do aplicativo e das extensões. Aceita `--format text|json`. Consulte [Solução de problemas](automation-and-troubleshooting.md) para escolher a próxima verificação a partir do sintoma mostrado.

### `extensions`

Lista extensões instaladas e diagnósticos de provedores de modelos OAuth. Aceita `--format text|json`.

### `app-sdk types`

Exporta as declarações TypeScript da versão 1 do SDK de navegador de App Plugins instalado: `app-sdk types DESTINATION`. Use `-` como destino para gravar na saída padrão.

```bash
a13n-harness-ui app-sdk types app-sdk-v1.d.ts
```

### `auth status`

Consulta a autenticação do modelo: `auth status [PROVIDER]`. O provedor opcional pode ser `chatgpt`, `codex`, `grok`, `copilot` ou a chave de um provedor de modelos OAuth instalado. Aceita `--format text|json`.

### `auth key list`

Lista referências a chaves de API salvas sem retornar valores secretos. Aceita `--format text|json`.

### `auth key set`

Guarda uma chave com `auth key set REFERENCE`, por exemplo, `auth key set key-primary`. Digite o segredo no prompt oculto. Passe somente a referência na linha de comando.

### `auth key delete`

Exclui uma chave com `auth key delete REFERENCE`. O comando pede confirmação a menos que você adicione `--yes`. Modelos que referenciam a chave excluída precisam de outra chave para autenticar.

### `auth sources`

Lista as origens de contas com `auth sources PROVIDER`. O comando aceita `chatgpt`, `codex`, `grok` e `copilot`. Copilot aceita seleção de origem e conta; ChatGPT aceita seleção de registro nativo. Aceita `--format text|json` e mantém as credenciais em sigilo.

### `auth select`

Substitui o vínculo entre conta e origem no diretório de dados atual. Primeiro, execute `auth sources copilot` e depois selecione um dos logins listados:

```bash
a13n-harness-ui auth select copilot --source native --account YOUR_GITHUB_LOGIN
```

`PROVIDER`, `--source` e `--account` são obrigatórios. `--source` aceita `native` ou `copilot_cli_file`. O host resolve o caminho do arquivo. A sintaxe de provedor é a mesma de `auth sources`. Copilot aceita as duas origens; ChatGPT usa `native` com uma chave de registro retornada por `auth sources chatgpt`. Aceita `--format text|json`.

### `auth logout`

Remove as credenciais locais selecionadas com `auth logout PROVIDER`. Use `chatgpt`, `codex`, `grok`, `copilot` ou a chave de um provedor de modelos OAuth instalado. No caso de um plugin, encerra a sessão da conta padrão dele. Aceita `--format text|json`.

Para uma origem em arquivo compartilhado com a CLI do Copilot, o logout também remove do arquivo os campos de token reconhecidos da conta selecionada, afetando a CLI do Copilot. Outras contas ficam intactas. O host não seleciona uma origem alternativa automaticamente.

### `login`

Autentica com `login PROVIDER`. Use `chatgpt`, `codex`, `grok`, `copilot` ou a chave de um provedor de modelos OAuth instalado.

| Opção                                       | Padrão             | Finalidade                                                           |
| ------------------------------------------- | ------------------ | -------------------------------------------------------------------- |
| `--allow-account-switch`                    | Desativado         | Permite substituir uma conta diferente já salva.                     |
| `--device-code` / `--browser`               | `--device-code`    | Seleciona autorização de dispositivo ou callback no navegador local. |
| `--method device\|browser\|manual_callback` | Padrão do provedor | Escolhe um método OAuth declarado.                                   |
| `--format text\|json`                       | `text`             | Seleciona o formato da saída.                                        |

ChatGPT usa por padrão a colagem da URL de callback. Codex e Grok aceitam callback pelo navegador local. Copilot só aceita a autorização de dispositivo e, por padrão, usa a identidade pública do aplicativo Copilot. Assinantes não precisam registrar um aplicativo OAuth. Consulte [Configuração do Copilot](models-and-authentication.md#github-copilot-subscription) para ver permissões e compatibilidade.

## Comandos de barra

Digite estes comandos no campo de mensagem da TUI. Use Tab para completar argumentos, `/help` ou `/?` para ajuda e `/help COMMAND` para consultar um comando específico. Execute setup e login no shell e responda aprovações e perguntas pendentes nos seletores interativos da TUI.

As tabelas agrupam comandos por tarefa. A coluna **Durante execução** indica se a TUI aceita o comando enquanto o agente trabalha. O destino precisa estar disponível. Pressionar Enter durante a execução envia o rascunho e os anexos como orientação.

### Conversa e entrada

| Comando                  | Durante execução | Uso                                                                               |
| ------------------------ | ---------------- | --------------------------------------------------------------------------------- |
| `/new`                   | Não              | Inicia uma conversa e preserva o histórico salvo.                                 |
| `/btw [question]`        | Sim              | Abre uma conversa paralela temporária.                                            |
| `/resume [thread-id]`    | Não              | Busca, visualiza, nomeia ou reabre uma conversa salva.                            |
| `/history`               | Não              | Navega pelas mensagens retidas; também disponível com Ctrl+T.                     |
| `/notes`                 | Não              | Lê notas salvas dentro dos limites de exibição.                                   |
| `/goal task description` | Não              | Inicia trabalho orientado a um objetivo, com auditorias e continuações limitadas. |
| `/attach path`           | Sim              | Adiciona um arquivo ou imagem ao rascunho.                                        |
| `/paste-image`           | Sim              | Lê uma imagem da área de transferência do host da TUI.                            |
| `/recover`               | Não              | Recupera uma mensagem não enviada.                                                |
| `/review request-id`     | Não              | Examina uma solicitação pendente em relação à continuação selecionada.            |
| `/steer message`         | Sim              | Envia orientação a uma operação principal que pode recebê-la.                     |
| `/cancel`                | Sim              | Para a execução ativa.                                                            |
| `/quit`, `/exit`         | Sim              | Sai da TUI e preserva o estado salvo da conversa.                                 |

`/steer` preserva a mensagem que vem depois do comando, inclusive aspas e quebras de linha. A orientação segue `input.steering_mode` global: por padrão, interrompe imediatamente ou passa o controle de forma cooperativa; com `queued`, aguarda o próximo ponto seguro. `/cancel` também impede que a conclusão de ferramentas reative o agente até uma nova entrada. Para cancelar uma ferramenta, solicite seu cancelamento separadamente.

### Seleção de modelo e ambiente

| Comando                                | Durante execução | Uso                                                                                      |
| -------------------------------------- | ---------------- | ---------------------------------------------------------------------------------------- |
| `/agent [agent-id]`                    | Não              | Seleciona um agente com seu modelo, instruções e ferramentas.                            |
| `/model [model-id\|default\|defaults]` | Não              | Sobrescreve o modelo, restaura o padrão ou configura a análise de mídia global.          |
| `/fast [on\|off\|ultrafast\|reset]`    | Não              | Escolhe as opções Fast ou Ultrafast para a sessão atual.                                 |
| `/pro [on\|off\|reset]`                | Não              | Seleciona raciocínio Pro ou Padrão, ou herda a escolha do modelo.                        |
| `/thinking [level]`                    | Não              | Escolhe um esforço de raciocínio aceito pelo modelo.                                     |
| `/environment [mode]`                  | Não              | Altera o modo de execução local para os próximos turnos.                                 |
| `/import`                              | Não              | Mostra uma prévia dos subagentes externos e permite ativá-los com herança do agente pai. |
| `/config`                              | Não              | Localiza arquivos de configuração.                                                       |

`/model` lembra a seleção substituta para o projeto. `default` limpa a seleção da sessão e a escolha lembrada. `defaults` abre o editor global de análise de mídia com as opções Salvar e Cancelar. As escolhas de Fast ficam na sessão.

`/thinking` e o preenchimento automático usam as opções aceitas pelo modelo selecionado. `default` herda a configuração. Dependendo do adaptador, os níveis explícitos podem incluir `off`, `minimal`, `low`, `medium`, `high`, `xhigh` e `max`. Para modelos desconhecidos, aparece só `default`, com uma explicação. O comando rejeita níveis incompatíveis.

`/environment` aceita `full-control`, `envd`, `desktop` ou `sandbox`, quando compatíveis. `envd` e `desktop` preparam o runtime antes de atualizar o perfil do próximo turno da thread atual. Os padrões globais para novas conversas ficam como estavam. Se a preparação falhar, a seleção anterior permanece.

### Estado e aparência

| Comando                                                                     | Durante execução | Uso                                                                                                        |
| --------------------------------------------------------------------------- | ---------------- | ---------------------------------------------------------------------------------------------------------- |
| `/help [command]`, `/?`                                                     | Sim              | Mostra ajuda e atalhos.                                                                                    |
| `/mode [concise\|detailed]`                                                 | Sim              | Alterna o nível de detalhe da TUI (`concise` ou `detailed`).                                               |
| `/theme [auto\|dark\|light]`                                                | Sim              | Altera o tema da TUI.                                                                                      |
| `/mouse [on\|off]`                                                          | Sim              | Ativa ou desativa a captura da roda do mouse. `off` permite seleção e cópia de texto nativas.              |
| `/status`                                                                   | Sim              | Consulta modelo, contexto, ambiente e uso da assinatura.                                                   |
| `/ps`                                                                       | Sim              | Consulta os processos observados e o último estado informado.                                              |
| `/executions [offset\|cancel execution-id]`                                 | Sim              | Pagina execuções de ferramentas retidas ou pede cancelamento.                                              |
| `/questions [list\|answer execution-id answers-json\|dismiss execution-id]` | Sim              | Abre o cartão ou seletor de perguntas assíncronas. Os subcomandos permitem listar, responder ou dispensar. |
| `/subagents [execution-id\|next]`                                           | Sim              | Consulta execuções de subagentes e saídas retidas.                                                         |
| `/usage [all\|root\|subagents\|details\|subscription\|accounts\|reset]`     | Sim              | Consulta uso da thread, limites da assinatura, contas ou créditos confirmados de redefinição do Codex.     |

**F3** ou **Alt+Q** abre a mesma interface de `/questions` sem argumentos, inclusive durante uma execução. `/questions list` exibe IDs de execução e comandos de resposta que você pode copiar. Por exemplo, `/questions answer exec-id ["Option label",["First choice","Second choice"]]` responde uma pergunta de seleção única seguida de uma pergunta de seleção múltipla. `/questions dismiss exec-id` fecha a solicitação sem reativar o agente.

`/usage details` discrimina o uso por execução. `all`, `root` e `subagents` selecionam o escopo. Os limites da assinatura são independentes dos totais de tokens e do custo da thread. `/executions` consulta o estado local do processo sem consumir os resultados. `cancel execution-id` solicita o cancelamento da execução retida correspondente. Consulte [Controles de execução de ferramentas](webui.md#tool-executions-and-immediate-steering).

## Ações com consequências e limites

| Ação                                 | Antes de executar                                                                                                                                        |
| ------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `plugin uninstall`                   | Faça backup das alterações locais do plugin: a exclusão é imediata.                                                                                      |
| `auth key delete --yes`              | Confira a referência. A flag pula a confirmação.                                                                                                         |
| `update`, `envd update`              | A instalação ocorre sem segunda confirmação. Ao ver um aviso de atualização do Harness UI, execute `a13n-harness-ui update` para instalar a nova versão. |
| `import subagents --apply`           | Confira a prévia antes. Essa opção grava os arquivos importados.                                                                                         |
| `run`                                | Sempre roda sem supervisão. Resolva decisões pendentes em uma interface interativa.                                                                      |
| `webui --dangerous-skip-permissions` | Desativa somente a autenticação HTTP da WebUI. As permissões das ferramentas dos agentes são verificadas normalmente.                                    |

## Guias por tarefa

- [Configuração inicial](setup.md): conecte um modelo e envie a primeira mensagem.
- [Configuração](configuration.md): localize arquivos, edite recursos e valide mudanças.
- [Modelos e autenticação](models-and-authentication.md): escolha rotas e gerencie credenciais.
- [MCP](mcp.md) e [Skills e Content Plugins](skills-and-content-plugins.md): adicione integrações.
- [Uso da TUI](everyday-use.md): escreva mensagens, consulte o histórico e responda a decisões.
- [Agent Client Protocol](agent-client-protocol.md): conecte Zed, JetBrains ou clientes ACP v1 sem interface via stdio.
- [Automação e solução de problemas](automation-and-troubleshooting.md): confira resultados, diagnostique falhas e retome trabalhos salvos.
