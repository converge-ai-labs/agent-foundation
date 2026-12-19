---
title: Conectores
description: Conecte uma vez contas de serviços externos, como GitHub, para usar nas conversas interativas da WebUI e nos fluxos automatizados do Bot.
---

Os conectores disponibilizam contas e ferramentas em toda a instância para conversas da WebUI e para o [Bot](bot.md). Cada conexão tem configuração, credenciais privadas e status próprios. Você pode conectar várias contas do mesmo tipo. Conversas no terminal, o modo Live e subagentes não recebem automaticamente as ferramentas dos conectores.

## Conecte o GitHub

1. Abra **Configurações → Conexões → Conectores**.
2. Escolha **Adicionar conexão → GitHub**, dê um nome à conta e clique em **Continuar**. Cancelar antes dessa etapa não cria uma conta.
3. Se precisar de um token, abra **Criar um token de acesso pessoal**. Escolha as permissões de repositório e de organização necessárias ao trabalho que você quer autorizar.
4. Informe o token e escolha **Salvar conexão**. Ao salvar, a configuração é concluída e a janela fecha.
5. Envie uma nova mensagem para usar a conexão. Uma execução já iniciada mantém as ferramentas selecionadas no início.

A tela de conexões mostra primeiro as contas salvas, com o estado de prontidão de cada uma. Se interromper a configuração de uma nova conta, escolha **Guardar para depois** ou **Remover conexão**. Para retomar uma conta guardada, use **Continuar configuração**.

O tipo de token, a aprovação da organização e as permissões do GitHub determinam quais operações funcionam. Depois de salvar a configuração local, use **Testar conexão** no menu da conta para verificar a conectividade. Os detalhes da conexão com o GitHub já vêm no provedor; basta informar o token.

Ao salvar pela primeira vez, informe um token não vazio. Espaços no início e no fim são removidos, e caracteres de controle são rejeitados. Depois disso, deixe o campo em branco para manter o token existente. O indicador **Salvo** confirma que o token está armazenado. Use **Remover token salvo** para apagá-lo. Substituição e remoção são ações separadas. As credenciais ficam em texto puro no banco de dados privado da instância, protegido pelas permissões do sistema de arquivos do host. Mantenha tokens fora das conversas, das instruções do agente e das chamadas de ferramentas.

O conector GitHub oferece ferramentas MCP. Ele não consulta notificações, não cria entradas automáticas para o Bot e não usa um aplicativo OAuth próprio do GitHub.

## Conecte o Linear ou o Notion

1. Em **Configurações → Conexões → Conectores**, escolha **Adicionar conexão → Linear** ou **Notion**, dê um nome à conta e continue.
2. Escolha **Conectar** e autorize no navegador. Se a janela pop-up for bloqueada, use **Continuar autorização**. A instância armazena a autorização em caráter privado e renova os tokens automaticamente.
3. Selecione **Testar conexão** para verificar a conexão MCP separadamente e depois clique em **Concluir**. Envie uma nova mensagem para incluir as ferramentas da conexão na execução.

O Linear usa leitura e gravação por padrão. Para trocar de modo, abra as configurações da conta, ajuste **Acesso** para `read_only` ou `read_write` e escolha **Salvar configurações**. Em seguida, abra **Editar conexão** e autorize novamente. O modo somente leitura usa o endpoint dedicado e exatamente o escopo `read`. O modo de leitura e gravação usa o endpoint padrão e os escopos descobertos. A troca de modo apaga a autorização anterior, em qualquer direção. Após autorizar, envie outra mensagem para usar as ferramentas selecionadas. O Notion solicita os escopos descobertos e não tem um seletor local de somente leitura. Confira a tela de consentimento e as permissões do workspace. Nenhuma das duas integrações declara eventos automáticos ou ativa o Bot. O GitHub continua usando a configuração por token de acesso pessoal.

Use **Reconectar** quando a autorização expirar ou quando a renovação não puder ser concluída com segurança. **Desconectar** apaga a autorização local. Fechar uma configuração incompleta cancela o login pendente; autorizações concluídas permanecem salvas. O primeiro login e a reconexão exigem a WebUI. Esses provedores usam o mesmo [Serviço OAuth com DCR](mcp.md#oauth-authorization) dos recursos MCP comuns, sem aplicativo OAuth ou armazenamento de tokens separado.

## Conectores e servidores MCP

Os conectores integram serviços específicos, como GitHub, e o provedor do serviço define a configuração da conta. O seletor **Adicionar conexão** lista as integrações instaladas.

Para configurar um servidor MCP genérico, use as configurações de [Servidores MCP](mcp.md). Esses recursos são selecionados por agente e também funcionam na TUI. O suporte a MCP remoto do SDK de conectores é uma biblioteca Python para criar integrações com serviços específicos.

## Acesso do agente a ferramentas

Use `list_connectors`, `list_connector_tools`, `discover_connector_tools` e `describe_connector_tool` para descobrir ferramentas de conectores e `call_connector_tool` para executá-las. Cada conta usa o **Nome do grupo** salvo, como `github` ou `work-github`; a descrição identifica a conta. Ao criar a conta, você recebe uma sugestão de nome normalizado. Edite-a antes de continuar ou, mais tarde, em **Gerenciar → Configurações da conta**. Nomes de grupo devem ser únicos entre conexões e ter no máximo 32 caracteres, entre letras minúsculas, dígitos e hífens simples. O primeiro caractere precisa ser uma letra. Alterar o nome de exibição preserva o grupo salvo. Após mudar o grupo, inicie uma nova execução para usar as ferramentas.

Na atualização, as contas existentes recebem automaticamente nomes de grupo legíveis e, se necessário, sufixos numéricos. IDs de conta, credenciais e configurações salvas permanecem intactos. Capturas anteriores à adoção dos nomes de grupo explícitos não são compatíveis. Inicie uma nova execução.

Com CodeAct ativado, um agente pode aguardar esses mesmos controles em `run_code` ou `run_program`. O GitHub e os demais provedores desenvolvidos com a biblioteca Remote MCP são compatíveis com esse fluxo. Os métodos do servidor continuam acessíveis por `call_connector_tool`, sem funções Python separadas. Outros plugins declaram a própria política de CodeAct em `codeact_eligible` nos resultados de descoberta. As permissões das ferramentas e as verificações da conta capturada continuam valendo. Se uma chamada exigir aprovação que não possa ser resolvida durante a própria chamada, use o fluxo normal de ferramentas. O CodeAct não salva um ponto de suspensão do Python nem repete automaticamente chamadas anteriores.

## Configure pela conversa

Um agente pode oferecer um cartão de configuração de conexão. A oferta por si só não recebe credenciais, cria conta nem abre uma sessão de configuração. Escolha uma conta existente ou **Adicionar outra conta**. Depois, abra a mesma janela de configuração disponível em Configurações. O formulário é exibido fora do histórico da conversa. Quando a conta está pronta, o cartão vira uma confirmação compacta com link **Gerenciar**.

Cartões de conversas comuns ficam visíveis fora das seções de trabalho recolhidas, inclusive ofertas feitas pelo CodeAct. O Bot publica o cartão de configuração intencionalmente na conversa normal e mantém recolhido o fluxo interno de ferramentas. Convidados com acesso compartilhado podem ver um cartão publicado dessa forma. Configurar a instância exige acesso completo à bancada.

Concluir a configuração atualiza os dados salvos. Para que o agente use a conexão, envie uma nova mensagem: a configuração não inicia uma execução nem repete operações bloqueadas.

## Altere, desative ou exclua conexões

A opção **Gerenciar** no menu da conta abre um resumo somente leitura, indicadores de credenciais salvas e configurações comuns. **Editar conexão** abre a janela de configuração separada. O menu da conta também oferece **Configurar novamente**. Use nomes diferentes para identificar as contas. Desativar uma conexão bloqueia novas operações e retém entradas externas pendentes. Gravações já feitas no serviço externo permanecem. Excluir uma conexão apaga suas credenciais privadas, o estado e as entradas pendentes. Um ID excluído não pode ser reutilizado.

Se a configuração ou outro navegador alterar os dados salvos, uma janela sem edições é atualizada automaticamente. Um rascunho editado é preservado e mostra um conflito; escolha **Recarregar configurações salvas** antes de salvar. Ao fechar uma janela com alterações pendentes, confirme se deseja descartá-las. Após uma mudança na conta, a configuração do GitHub reabre com os dados salvos atuais. Uma janela de configuração desatualizada rejeita ações. Escolha **Atualizar status** e depois **Começar de novo** para recarregá-la. Campos privados de configuração são limpos no envio. Se a resposta a uma ação for incerta, use **Atualizar status** antes de agir novamente. Após verificar o estado externo, repita a ação explicitamente se necessário. Sessões de configuração expiram e se encerram ao reiniciar o aplicativo; a configuração salva permanece.

Apenas um aplicativo WebUI controla o runtime do Bot e dos conectores para um mesmo diretório de dados. Outro aplicativo pode consultar o estado salvo, mas não pode operar as contas. Se faltar um plugin, a conexão fica indisponível e seus dados permanecem salvos.

## Regras de eventos e entrega ao Bot

Um plugin pode declarar eventos, condições e a opção **Entregar entrada externa ao Bot**. A tela de configurações apresenta as condições do plugin em campos estruturados. O próprio plugin decide o que corresponde à regra, sem uma linguagem de regras universal no host.

A coleta e a avaliação das regras são independentes da ativação ou da pausa do Bot. As entradas aceitas passam pela caixa de entrada compartilhada do Bot, que tem capacidade limitada. O Bot desligado ou em pausa, a falta de modelo e decisões humanas pendentes retêm a entrega. Alterar uma regra preserva os eventos correspondentes já retidos; desativá-la mantém os eventos na fila, e excluí-la os apaga. O provedor GitHub não declara fonte de eventos.

## Desenvolva um conector confiável

Importe o SDK público de `a13n_harness_ui.connectors`. Uma `Definition` fornece uma declaração segura, validadores Pydantic de configuração e condições e um contexto assíncrono que disponibiliza um `Controller`. O controlador fornece status, configuração opcional, capacidade nativa e captura, serviços e um produtor vinculado à geração da configuração. Registre definições explícitas com `HarnessUiIntegrations(connectors=(definition,))` ou publique uma fábrica sem argumentos no grupo de entry points Python `a13n_harness_ui.connectors`.

```toml
[project.entry-points."a13n_harness_ui.connectors"]
example = "example_connector:Example"
```

Use o contexto vinculado para credenciais privadas, estado com escopo, gravações atômicas de estado e entrada, e consulta tipada de serviços. Faça E/S externa antes da gravação breve. Inclua uma versão de codec no documento de estado do plugin. Ao reter um evento selecionado, grave a entrada e o cursor juntos. Se a gravação for rejeitada, preserve o cursor anterior. Respeite a versão de configuração capturada e a política configurada de entrega ao Bot.

O perfil de formulário aceita objetos, strings e senhas, booleanos, números, enums, campos anuláveis, listas e linhas, além de referências locais acíclicas. Use `writeOnly` nos campos secretos da configuração. Um schema de configuração com `readOnly: true` na raiz mantém o resumo da conta visível e delega as edições à janela de configuração. As indicações opcionais são `x-a13n-saved` (lista na raiz com caminhos JSON Pointer que identificam os campos secretos salvos), `x-a13n-null-label`, `x-a13n-selected-label`, `x-a13n-empty-label` e `x-a13n-add-label` (textos de exibição para campos). Essas indicações comunicam presença e texto da interface. Mantenha valores de credenciais fora de status, contexto, capturas, valores de configuração, logs e entradas visíveis ao modelo. Schemas fora desse perfil são marcados como indisponíveis.

Controladores mantêm os recursos compartilhados até o encerramento das execuções principais admitidas que os utilizam. Ferramentas nativas continuam sendo capacidades por execução. Mudanças de configuração reiniciam o produtor em segundo plano. As ações de configuração são explícitas e serializadas. Leituras observam o `Step` atual, e um worker opcional do fluxo conduz as esperas externas. Feche os recursos opcionais do fluxo após o cancelamento. Plugins de conectores rodam como código Python confiável no processo do host.

### Convenções da interface

Todos os conectores usam a mesma lista de contas e o mesmo formulário de configuração. Em `Declaration`, o campo opcional `brand="github"` seleciona uma marca conhecida. Para um serviço não registrado, `logo_url="https://example.com/logo.png"` fornece uma imagem pública. O frontend dispensa registro do provedor. Use uma URL estável e sem credenciais: o navegador a carrega sem referenciador. Se a imagem estiver ausente, for incompatível ou não carregar, aparece um ícone genérico. Use um nome curto e uma descrição concisa para o serviço.

`SetupAction(icon="save", ...)` declara uma indicação semântica. Os valores aceitos são `edit`, `test`, `save`, `continue`, `done`, `refresh`, `open_url` e `copy`. O host escolhe o ícone e o layout. Ações secundárias de envio `edit` e `test` recebem botões com ícones, dicas e rótulos acessíveis. Ações principais e de confirmação mantêm o texto. Indicações desconhecidas ou omitidas mantêm o texto, e ações para abrir URL ou copiar usam o ícone padrão do tipo. Defina o comportamento pela ação, sem depender do ícone, e mantenha a apresentação independente do ID da ação. Não coloque segredos em URLs de logotipo. Deixe visíveis as permissões, a diferença entre salvar e testar e as instruções de recuperação.

### Implemente um serviço com Remote MCP

Use uma subclasse de `a13n_harness_ui.connectors.remote_mcp.RemoteMcp` como base do controlador para reutilizar ferramentas nativas e acesso programático tipado. Combine-a com uma `Definition` responsável pelo nome, pelo modelo de configuração e pela preparação do serviço específico. Disponibilize o controlador em `open()`. Implemente `connection(configuration)` para retornar um `ResolvedMcpRecipe` seguro, ou `None` enquanto a conta estiver incompleta. Fixe em código o endpoint e a política de transporte do serviço. Referencie cabeçalhos privados com `McpPrivateValueSource` para manter os valores das credenciais fora da receita.

A biblioteca fornece captura MCP nativa, criação de capacidades, resolução de credenciais e validação da geração e do estado de ativação. Para OAuth com DCR, defina a configuração `oauth` da receita remota e use o serviço OAuth do aplicativo pelo contexto vinculado. Use uma ação de configuração `oauth` para os controles de autorização compartilhados. Linear e Notion são exemplos desse fluxo, que reaproveita armazenamento e renovação de tokens. O provedor pode selecionar ferramentas nativas na receita (`None` permite todas; uma tupla vazia não permite nenhuma) sem expor os controles do transporte MCP no frontend. Consulte a implementação do [Provedor GitHub](https://github.com/converge-ai-labs/agent-foundation/blob/main/packages/a13n-harness-ui/a13n_harness_ui/connectors/github.py).

O controlador também publica a versão 1 de um serviço tipado `mcp` sem exportar credenciais:

```python
from a13n_harness_ui.connectors.remote_mcp import RemoteMcpService

service = context.service(
    "connector-account-id", "mcp", api_version=1, expected_type=RemoteMcpService
)
tools = await service.list_tools()
```

O provedor verifica internamente o estado de ativação, a configuração atual e as ferramentas selecionadas. As ferramentas MCP disponíveis ao agente continuam usando o transporte nativo e o fluxo ToolSearch. Consulte o [Exemplo executável de conector](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/harness-ui-connectors) para ver declarações, configuração, avaliação de regras no plugin e registro atômico de entradas.
