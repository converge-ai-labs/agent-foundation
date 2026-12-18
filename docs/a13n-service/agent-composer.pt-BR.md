---
title: Agent Composer
description: Crie, teste e ajuste agentes por meio de conversas em linguagem natural, cartões seguros para inserir credenciais e ferramentas MCP da plataforma.
---

O **Agent Composer** é o recurso de criação de agentes por conversa integrado ao Service. Descreva em linguagem natural as responsabilidades do agente, as ferramentas de que ele precisa e as diretrizes que deve seguir. O Composer consulta os modelos e as ferramentas disponíveis no workspace, prepara uma proposta de configuração completa e pede aprovação antes de salvar as alterações como uma revisão imutável.

O Composer também configura provedores e agendamentos, analisa o uso e os custos registrados dos modelos, gerencia webhooks e credenciais de rede de saída dos ambientes e diagnostica execuções.

## Abra o Agent Composer

Abra **Ask Composer** abaixo do seletor de workspace para conversar sem sair da página atual. O campo de mensagem mostra a página ou o recurso que a próxima mensagem vai referenciar. Passe o cursor sobre o rótulo da referência ou selecione-o para ver quais campos serão enviados. Remova a referência para fazer uma pergunta geral ou selecione **Reference current page** depois de navegar para outra página. Use **Run options**, ao lado do botão de anexos, para alterar o modelo, as instruções ou o ambiente da próxima execução. A primeira mensagem inicia a conversa, e você pode ajustar as opções a cada nova mensagem. No próprio painel, você pode responder a perguntas, aprovar ou negar ações e preencher formulários privados de configuração. Quando todas as solicitações tiverem resposta, clique em **Submit responses** para continuar na mesma página. Ao reabrir o painel, você volta à mesma conversa.

No painel ou na tela completa de conversa com um agente, cole uma captura de tela no campo de mensagem. Uma miniatura aparece ao lado do nome do arquivo. Clique na miniatura ou no nome para ampliar a imagem. Você pode enviar só a imagem ou acrescentar uma pergunta antes de enviar.

Para usar o Composer, você precisa da permissão `write` no workspace e de pelo menos um modelo configurado e habilitado.

1. No Console, abra **Agents → Create with AI**.
2. Descreva o que você precisa. Por exemplo:
   > *"Crie um agente que revise pull requests do GitHub em busca de vulnerabilidades de segurança. Ele deve verificar os manifestos de dependências, conferir a validação das entradas e apontar a falta de verificações de autenticação. Use um modelo rápido que esteja disponível e me mostre as instruções antes de salvar."*
3. Revise a configuração proposta no cartão interativo.
4. Aprove a operação de gravação. Com a confirmação, o Composer salva a configuração como uma revisão inicial imutável.
5. Clique em **Try agent** para abrir uma thread de teste, enviar exemplos de entrada e conferir se o agente se comporta como esperado.
6. Para ajustar a configuração depois, abra o agente e selecione **Edit with AI**. O Composer carrega a revisão ativa, usa as configurações existentes como contexto e aplica as mudanças preservando os demais campos.

## Configure um provedor

Quando um agente precisa de um novo provedor de modelos, de uma conexão MCP externa ou de um ambiente na nuvem, o Composer orienta a configuração sem expor segredos:

1. Peça ao Composer para configurar um provedor. Por exemplo: *"Conecte uma conta da Anthropic para tarefas que exigem raciocínio mais elaborado."*
2. O Composer mostra um cartão privado de configuração do provedor (**Private Provider Card**) na própria conversa.
3. Digite a chave de API ou o token secreto no cartão e clique em **Save provider**.
4. O cartão criptografa e envia as credenciais diretamente ao endpoint de gerenciamento de provedores do Service. Os segredos ficam fora do contexto dos prompts do LLM, dos argumentos das ferramentas e do histórico da conversa.
5. Depois que a credencial é salva, o Composer recebe o ID do provedor recém-cadastrado e conclui a configuração do agente.

## Analise uso e custos

Abra **Usage**, escolha o intervalo de tempo, aplique os filtros de membro ou agente que quiser e selecione **Ask Composer**. A conversa começa com os filtros selecionados e o fuso horário do navegador. Peça totais, detalhamento por modelo ou agente, sessões de maior custo, uso de contexto ou latência das solicitações. As estatísticas por membro exigem permissão de administrador do workspace. O Composer informa os custos registrados de tokens dos modelos em USD e a contagem de solicitações sem preço registrado. Cada fornecedor cobra à parte suas próprias faturas e os custos de computação do sandbox.

## Configure webhooks e credenciais

Selecione **Ask Composer** em **Settings → Webhooks** ou **Credentials**, inclusive nas páginas de detalhes. Para consultar ou alterar webhooks, você precisa ser administrador do workspace. Para configurar credenciais, você precisa da permissão `write`; para usar a conversa, também precisa de `run`.

- Webhooks: consulte assinaturas e entregas, altere filtros de eventos ou endpoints, habilite, desabilite ou exclua assinaturas e tente novamente as entregas que esgotaram as tentativas. A criação e a troca da chave de assinatura usam um cartão privado. Ao criar um webhook, salve no seu receptor a chave exibida e selecione **I saved the secret**. Verifique `webhook-signature` e elimine duplicatas por `webhook-id`. As entregas já enfileiradas mantêm o endpoint e a chave originais.
- Credenciais de ambiente: use um cartão privado para criar credenciais, editar metadados, rotacionar, revogar e solicitar sincronização. Os domínios permitidos ficam fixos após a criação. Se um app gerencia a credencial, faça a alteração pelo próprio app. A revogação no Service é permanente; para revogar o token na origem, use o provedor que o emitiu.

Os tokens e as chaves de assinatura vão direto do cartão para as APIs existentes do Service. Apenas o status, os IDs dos recursos e as versões retornam ao Composer. Depois de salvar uma credencial, consulte **Session application** para acompanhar a aplicação: as sessões ativas são atualizadas de forma assíncrona, e as ociosas, no próximo uso.

Em caso de conflito, consulte o recurso novamente e gere outra proposta. Se o resultado de uma gravação for incerto, consulte a página do recurso antes de solicitar outra gravação. Enviar ou reenviar a resposta após uma gravação confirmada não repete a ação enquanto o mesmo cartão estiver aberto. Depois de recarregar a página, confira o estado do recurso antes de repetir uma criação.

## O que o Composer pode fazer

O Composer usa ferramentas MCP autenticadas da plataforma, dentro das permissões que você tem no workspace:

| Área                       | Operações do Composer                                                                                                                 |
| :------------------------- | :------------------------------------------------------------------------------------------------------------------------------------ |
| **Agentes**                | Criar, consultar e renomear agentes, atribuir rótulos, publicar revisões e definir a revisão padrão                                   |
| **Modelos**                | Descobrir modelos existentes, cadastrar provedores de modelos e ajustar a temperatura ou os limites de tokens                         |
| **Conexões**               | Descobrir e testar servidores MCP remotos, selecionar ferramentas e verificar o estado das conexões                                   |
| **Skills**                 | Importar e validar repositórios públicos de skills no GitHub ou pacotes de skills enviados                                            |
| **Templates de ambiente**  | Criar e configurar templates Docker ou de contêineres de sandbox para executar código de forma isolada                                |
| **Agendamentos**           | Montar expressões cron, configurar fusos horários, prever os próximos horários de execução e testar gatilhos                          |
| **Diagnóstico e execução** | Consultar threads de uma sessão, examinar dados brutos das tentativas de execução, analisar stack traces de erros e registrar achados |

Toda operação de gravação, como criar agentes, atualizar modelos ou salvar agendamentos, exige aprovação humana explícita por meio de um cartão antes de gravar as alterações no banco de dados.

## Prepare o Composer pela API

Para acionar o Composer por código, use uma chave de API do workspace com a API HTTP do Service:

```bash
curl --fail-with-body -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/agent-composer" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -o composer.json

jq '{id, source, preset_kind, default_revision_id}' composer.json
```

A resposta contém um objeto de agente com `preset_kind: "composer"` e um `id` atribuído. Use a API padrão `/api/v1/sessions` para enviar mensagens a esse agente e criar agentes em pipelines automatizados.

## Escolha o modelo do Composer

Na primeira inicialização do Composer, o Service escolhe um modelo do workspace:

1. Primeiro, procura entre os modelos configurados aqueles que constam da lista de preferências da implantação, como modelos de ponta voltados a raciocínio.
2. Se nenhum corresponder à lista, seleciona o primeiro modelo habilitado no workspace.

Se o workspace ainda não tiver modelos configurados, a inicialização retorna `409 conflict`. Adicione um modelo antes de tentar novamente.

## Regras do agente integrado

O Composer é um agente integrado e versionado. Você pode personalizar seus parâmetros de operação:

- Na página de configurações do agente Composer, ajuste o esforço de raciocínio, a temperatura ou os limites máximos de tokens.
- Para dar a todo o workspace um ambiente padrão, salve uma instância compartilhada ou um template nas configurações do Composer. Uma thread sem montagem primária usa esse padrão. O Composer pode ler arquivos do projeto, inclusive `AGENTS.md`. Para pular esse ambiente em uma execução, selecione **No primary environment** em **Run options**.
- Em **Environment preparation**, escolha quando o Composer deve preparar o ambiente. Expanda **Default Session configuration** para definir opções como o acesso de rede de saída das novas vinculações de ambiente primário. As vinculações existentes mantêm as configurações salvas.
- Adicione **Supplemental Instructions** no editor de configuração para aplicar padrões da organização. Por exemplo: *"Use sempre snake_case nos identificadores de ferramentas."*
- Na execução, as regras complementares são combinadas com as orientações oficiais do sistema.
- Se precisar editar as instruções sem restrições e manter o ambiente auditável, duplique o Composer como um agente personalizado do workspace.

## Use as ferramentas nos seus próprios agentes

Você pode vincular as ferramentas MCP da plataforma usadas pelo Composer a agentes personalizados e criar meta-agentes internos especializados, como bots de monitoramento com recuperação automática ou agentes de auditoria do workspace:

1. Abra a configuração do agente e expanda **Advanced / Platform Features**.
2. Habilite os conjuntos de ferramentas necessários, como `agents`, `models`, `schedules` ou `execution`.
3. Vincule a skill integrada `platform-operations` para fornecer ao agente as orientações operacionais padrão.
4. Habilite as ferramentas básicas de consulta de arquivos (`view`, `ls`, `glob`) para que o agente possa ler os schemas operacionais:

```json title="agent_config.json"
{
  "toolsets": {
    "agents": {
      "enabled": true,
      "tools": {
        "archive_agent": { "enabled": false }
      }
    },
    "models": { "enabled": true },
    "execution": { "enabled": true }
  },
  "builtin_skills": ["platform-operations"]
}
```

As chamadas às ferramentas da plataforma ficam dentro dos limites de segurança do solicitante ativo, mantendo o isolamento entre tenants.

### Modo de coordenadas no Computer Use

Se o agente personalizado combinar automação de desktop (Computer Use) com operações da plataforma, escolha nas configurações do ambiente se as coordenadas devem usar porcentagens normalizadas ou valores absolutos em pixels.

## Como o Console prepara o Composer

Antes do primeiro envio em uma nova conversa sem revisão fixada do Composer, o Console prepara a configuração predefinida se o usuário atual tiver a permissão `write`. Uma atualização da definição cria uma revisão candidata e preserva a revisão padrão selecionada, as configurações do modelo e as instruções complementares. Selecione explicitamente a nova revisão para usar as ferramentas adicionadas. As conversas existentes e a retomada de chamadas pendentes mantêm a configuração aceita.

Implante Control, Worker e Console em conjunto antes de preparar a nova definição. Os conjuntos `usage`, `subscriptions` e `egress_credentials` vêm habilitados na nova revisão candidata do Composer e desabilitados por padrão nos demais agentes. A atualização dispensa migração de banco de dados e preenchimento retroativo de dados. Binários mais antigos podem não reconhecer as novas chaves dos conjuntos de ferramentas.
