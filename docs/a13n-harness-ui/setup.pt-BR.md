---
title: Configure seu primeiro agente
description: Conecte uma assinatura de modelo ou uma chave de API, escolha entre as permissões Full Control e Sandbox e execute sua primeira tarefa em um repositório com o Harness UI.
---

Ao final deste guia, você terá um agente pronto para responder a uma mensagem. Comece com o [Harness UI instalado](installation.md) e uma assinatura de modelo compatível ou uma chave de API do provedor.

Abra o Harness UI no diretório em que quer trabalhar:

```console
cd your-repository
a13n-harness-ui
```

Substitua `your-repository` pelo seu diretório. O assistente de configuração abre se não houver um agente padrão ou se ele não tiver um modelo. Se você já configurou um agente e quer abrir o assistente de novo, feche a interface de terminal e execute `a13n-harness-ui setup` no shell. Na WebUI, abra o link de login exibido por `a13n-harness-ui webui` e siga as telas de configuração.

## 1. Conecte um modelo

Um **Model** é uma conexão salva com um provedor de modelos. Escolha uma conexão para esta primeira sessão:

- **Assinatura:** escolha ChatGPT, Codex, Grok ou GitHub Copilot. Reutilize uma conta detectada ou siga as instruções de login na tela. Para testar uma resposta agora, conclua o login antes de continuar.
- **Chave de API:** escolha o provedor ou o protocolo e informe sua chave no campo oculto do assistente. Se estiver usando um endpoint personalizado, informe também a URL base da API e selecione um protocolo compatível com ela.

A chave de API informada nesse campo é salva separadamente do YAML de `Model`. Se você já gerencia as credenciais, informe `env:OPENAI_API_KEY` para ler uma variável de ambiente ou `key:key-primary` para reutilizar uma chave armazenada. A variável de ambiente precisa estar disponível ao processo que inicia o Harness UI. Informe chaves somente no campo dedicado; não as envie em mensagens da conversa.

Você pode configurar a conexão agora e fazer login mais tarde com `a13n-harness-ui login <provider>`. O [guia de autenticação](models-and-authentication.md#subscription-login-and-api-keys) explica como fazer login em cada provedor e onde ficam as credenciais.

## 2. Escolha o modelo e os ajustes

Escolha um dos modelos sugeridos no catálogo integrado ou informe o ID de API do modelo, respeitando maiúsculas e minúsculas. Depois de salvar, envie um prompt de teste para confirmar que sua conta tem acesso ao modelo. Novos modelos da API da OpenAI começam com GPT-6.2 Sol tanto em Responses quanto em Chat Completions. GPT-6.3 Astra também é uma opção inicial em OpenAI Responses e Codex. Os modelos salvos mantêm seus ajustes.

Na primeira sessão, mantenha os ajustes sugeridos, a menos que tenha uma necessidade específica. Você pode alterar os [limites de raciocínio e contexto](models-and-authentication.md#context-and-modality-policy) depois. Em uma conexão Codex, **Fast** solicita o nível de serviço prioritário. O processamento depende da capacidade do provedor e pode consumir uma cota adicional.

Na configuração com chave de API, você também pode escolher um modelo para revisar comandos do shell em **Shell review model**. Pule essa opção se quiser deixar a revisão desativada. Ao selecionar um revisor, o assistente cria outro `Model` com o mesmo endpoint e a mesma referência de chave. Cada revisão faz uma requisição adicional ao modelo. A revisão do shell e o isolamento de execução têm controles separados.

## 3. Escolha as permissões de execução

A opção escolhida define o acesso das ferramentas de arquivos e comandos:

| Opção            | Uso e efeito                                                                                                                                                |
| ---------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Full Control** | As ferramentas usam as permissões de arquivos e de rede da sua conta no host. A execução direta dispensa o download do Envd.                                |
| **Sandbox**      | A configuração prepara o isolamento local e verifica os pré-requisitos antes de salvar. Se a verificação falhar, a configuração não muda para Full Control. |

Se escolher Sandbox, consulte os [requisitos da plataforma](environments-and-projects.md#execution-permissions). No Windows, o suporte usa o isolamento nativo e experimental por MXC.

No assistente de terminal, a configuração é salva quando você termina de escolher as opções. Na WebUI, aguarde o fim das verificações de **Workspace** e selecione **Save and start chatting**. A preparação do sandbox pode baixar e verificar o Envd. O progresso e as falhas aparecem ao lado da opção de execução e no rodapé. Você pode cancelar a preparação ou refazer uma verificação que falhou.

Não é necessário criar um arquivo de projeto. O terminal usa o diretório a partir do qual você o abriu. Ao enviar o primeiro prompt, o Harness UI seleciona ou cria um projeto com um único diretório raiz.

## 4. Confirme que o modelo responde

Na primeira configuração pelo terminal, o campo de composição abre ao final. Se você executou `setup` explicitamente, voltará ao shell. Abra `a13n-harness-ui` de novo. Na WebUI, uma conversa vazia abre após salvar. O salvamento em si não faz uma requisição ao modelo.

Envie uma mensagem que dispense ferramentas de arquivos e de shell:

```text
Reply with one short greeting. Do not use tools.
```

Uma resposta confirma que o modelo selecionado atende à requisição. Depois, experimente uma tarefa de leitura no seu repositório:

```text
Read the README and summarize what this project does. Do not modify files.
```

Se não receber a saudação, confira o ID do modelo selecionado e a autenticação antes de investigar as ferramentas. Se receber a saudação, mas a tarefa de leitura falhar, verifique o diretório de trabalho e as [permissões do ambiente de execução](environments-and-projects.md). O [guia de uso diário](everyday-use.md) explica como continuar ou interromper tarefas e abrir conversas salvas.

## Confira os dados salvos

Feche a interface de terminal antes de executar os comandos abaixo no shell:

```console
a13n-harness-ui config path
a13n-harness-ui config show --format json
a13n-harness-ui config validate
```

`config path` mostra os caminhos da configuração selecionada e dos dados. O YAML raiz guarda os valores padrão. Os diretórios `models/` e `agents/`, no mesmo nível, contêm os recursos de modelo e agente. `config validate` verifica arquivos e referências. Use o teste de resposta acima para verificar o modelo: o comando de validação não envia uma requisição.

A configuração inclui o modelo de conversa escolhido em `agent_creation.allowed_models`. O modelo padrão fixo fica indefinido para que os subagentes dinâmicos herdem o modelo da conversa atual. Para mudar a política, abra **Settings → Agents** e use **New chats & workers**, **Subagents** ou **Allowed models**.

**Ao atualizar uma instalação existente.** Confira **Settings → Agents → Allowed models**. As chaves antigas `subagents.dynamic.allowed_models` e `subagents.dynamic.default_model` passaram ao bloco `agent_creation` no nível raiz. Os arquivos YAML existentes continuam carregando: as chaves antigas são promovidas automaticamente e geram um aviso de descontinuação. Valores conflitantes entre chaves antigas e atuais são rejeitados. Salvar na WebUI os modelos usados para criação migra as chaves para `agent_creation`. Deixar `agent_creation.allowed_agents` indefinido permite todos os agentes nativos e ACP configurados; definir uma lista vazia desativa a criação de conversas e workers por agentes. Com `agent_creation.allowed_models` vazio, conversas novas e workers usam o modelo do agente configurado, e subagentes podem usar o modelo da conversa atual. Ative a criação dinâmica para habilitar `spawn_subagent`, com ou sem um modelo padrão. Se alguma configuração de agente incluir explicitamente `run_thread` ou `steer_thread` na lista `tools`, remova essas entradas obsoletas, pois o carregador as rejeita. Adicione `send_thread_message` somente se quiser que o agente possa tanto iniciar uma thread inativa quanto direcionar uma thread ativa. Se você selecionava um modelo por `webui.sidekick`, escolha o modelo aqui e remova essa configuração obsoleta. O carregador registra o nome do campo antigo quando ele está presente.

## Adicione outra conexão ou outro agente

Depois que o primeiro agente estiver funcionando, execute um destes comandos no shell:

```console
a13n-harness-ui add model
a13n-harness-ui add agent
```

`add model` cria um modelo reutilizável e pode abrir um fluxo separado para criar um agente. Com `add agent`, você pode reutilizar um modelo ou criar um novo e depois nomear o agente. Reutilizar um modelo cria uma referência a ele, sem copiá-lo nem alterá-lo. Os padrões e as conversas existentes mantêm suas seleções.

No terminal, use `/agent` para trocar o agente completo. Use `/model` para trocar o modelo do projeto atual e manter as instruções e as ferramentas do agente. `/model default` limpa essa seleção. Para editar arquivos, consulte as [receitas de configuração](configuration-recipes.md).

## Configuração avançada

Execute `a13n-harness-ui setup --advanced` para ajustar opções de contexto, raciocínio, revisão de shell, subagentes e instruções durante a configuração. Os ajustes ficam em YAML editável.

A configuração normal inclui três papéis de subagentes integrados. Eles herdam o modelo do agente pai. Na configuração avançada, você pode incluir todos ou nenhum. Para escolher papéis específicos mais tarde, use `subagents.include`. Para importar papéis do Codex ou do Claude Code, use o fluxo separado de `/import`.

Quando você seleciona a revisão de shell, o assistente preenche os ajustes de revisão que ainda não existem: revisa o início de comandos no shell e solicita aprovação no nível de risco `extra_high`. A configuração por chave de API, sem um revisor, deixa o atalho desativado. A configuração com Codex cria um modelo revisor separado e vincula os créditos do Guardian. As configurações de revisão existentes ficam intactas. Consulte [revisão de shell](configuration-recipes.md#configure-shell-review) para trocar o revisor ou alterar a política.

O assistente salva os recursos conhecidos de entrada de mídia da rota selecionada. Antes de adicionar suporte a imagem, áudio ou vídeo a um endpoint personalizado, confirme quais mídias ele aceita. Consulte a [política de entrada de modelos](models-and-authentication.md#context-and-modality-policy).

## Cancele ou recupere a configuração

No assistente de terminal, use as setas para cima e para baixo e Enter, ou digite os números das opções. Esc volta à etapa anterior; Ctrl+C ou Ctrl+D cancela. Cancelar a configuração inicial retorna ao shell.

Logins concluídos e chaves salvas continuam disponíveis após o cancelamento. Se houver uma falha ao salvar vários arquivos, confira os caminhos informados na mensagem de erro antes de tentar novamente. O assistente preserva diretórios antigos `.a13n-harness-ui-setup-recovery-*`.
