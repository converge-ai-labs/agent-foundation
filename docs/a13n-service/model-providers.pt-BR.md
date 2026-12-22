---
title: Referência de provedores de modelos
description: Consulte a configuração para conectar OpenAI, Anthropic, Gemini, Bedrock, Vertex AI, Azure, Codex, ChatGPT e gateways personalizados no Service.
---

Depois de escolher como [configurar seus modelos](models.md), consulte as instruções específicas do provedor nesta referência.

## Provedores de modelos

1. Abra **Models → Add model**. Se o workspace estiver vazio, o formulário de conexão abre diretamente. Se já houver provedores, selecione um deles ou escolha **Connect a new provider**.
2. Escolha o tipo de provedor e preencha os dados de conexão. Insira as chaves de API nos campos reservados para credenciais.
3. Salve o provedor e siga para [Adicionar um modelo](models.md#add-a-model). Para gerenciar a conta depois, abra **Workspace settings → Providers**.

![Catálogo de provedores de modelos no Console](../../.github/assets/console-model-providers.webp)

O tipo de provedor determina quais APIs podem ser usadas para chamar o modelo. A primeira API de cada linha é a padrão:

| Tipo de provedor                                                   | APIs do modelo                                                                                                                |
| ------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------- |
| `openai`                                                           | `openai.responses`, `openai.chat_completions`, `openai.realtime`, `openai.live`, [`nexushub.live`](realtime.md#nexushub-live) |
| `azure_openai`                                                     | `openai.responses`, `openai.chat_completions`, `azure.realtime`                                                               |
| `anthropic`                                                        | `anthropic.messages`                                                                                                          |
| `google_gemini`                                                    | `google.generate_content`, `google.realtime`                                                                                  |
| `google_vertex`                                                    | `google.generate_content`                                                                                                     |
| `aws_bedrock`                                                      | `bedrock.converse`, `bedrock_mantle.responses`, `bedrock_mantle.chat_completions`                                             |
| `openrouter`                                                       | `openrouter.chat_completions`                                                                                                 |
| `fireworks`, `together`, `cerebras`, `sambanova`, `vercel`         | `openai.chat_completions`                                                                                                     |
| `xai`                                                              | `openai.chat_completions`, `xai.realtime`                                                                                     |
| `ollama`                                                           | `ollama.chat_completions`                                                                                                     |
| `alibaba_model_studio`, `deepseek`, `moonshot`, `minimax`, `zhipu` | `openai.chat_completions`                                                                                                     |
| `cloudflare_ai_gateway`                                            | `openai.chat_completions`                                                                                                     |
| `typesafe`                                                         | `typesafe.system_one`                                                                                                         |
| `openai_chatgpt`                                                   | `openai.responses`; siga o procedimento de autorização abaixo                                                                 |

Modelos em tempo real usam os endpoints oficiais. Para Azure OpenAI, defina `resource_endpoint` em `*.openai.azure.com`. Consulte as restrições de endpoints e cabeçalhos na [API em tempo real (alfa)](realtime.md#choose-a-provider-and-transport).

Clientes da API criam contas em `/api/v1/model-providers`. Use `GET /api/v1/provider-types/model` para consultar os esquemas de configuração, de credenciais e de parâmetros de requisição da implantação. A maioria dos tipos que usam chave de API aceita `credential: {"api_key": "..."}` e um `config.base_url` opcional. Consulte as [operações de provedores](resources.md#providers) para salvar, testar e trocar credenciais.

Para os provedores de Chat Completions a seguir, mantenha o ID completo do modelo no provedor e use o endpoint padrão, a menos que a sua conta exija outro:

| Tipo de provedor | Endpoint padrão                         | Canal do catálogo |
| ---------------- | --------------------------------------- | ----------------- |
| `fireworks`      | `https://api.fireworks.ai/inference/v1` | `fireworks-ai`    |
| `together`       | `https://api.together.xyz/v1`           | `togetherai`      |
| `cerebras`       | `https://api.cerebras.ai/v1`            | `cerebras`        |
| `sambanova`      | `https://api.sambanova.ai/v1`           | `sambanova`       |
| `vercel`         | `https://ai-gateway.vercel.sh/v1`       | `vercel`          |
| `xai`            | `https://api.x.ai/v1`                   | `xai`, `x-ai`     |

Por exemplo, Fireworks usa IDs como `accounts/fireworks/models/llama-v3p3-70b-instruct`, Together usa `meta-llama/Llama-3.3-70B-Instruct-Turbo` e Vercel usa IDs do gateway como `anthropic/claude-sonnet-4.6`. Escolha um ID disponível na sua conta. Esses endpoints atendem à API HTTP de Chat Completions, que não oferece Responses nem as ferramentas de busca nativas do servidor da xAI. Para Grok Voice, use `xai.realtime`. Com exceção da Vercel, todos oferecem um teste só de conexão. Como o catálogo público da Vercel não valida credenciais, confirme o acesso com uma requisição ao modelo.

Para **Google Vertex AI**, escolha a credencial de acordo com o método de acesso:

- **API key:** use para um gateway autenticado por chave de API ou para o Vertex Express Mode. Deixe **Project ID** e **Location** em branco. Para um gateway, defina **Base URL** como a origem, sem `/v1beta1` ou o caminho de um modelo. O SDK envia `x-goog-api-key` para `/v1beta1/publishers/google/models/...`.
- **Service account:** informe o objeto de credenciais da conta de serviço, sem aninhamento, e preencha os campos obrigatórios **Project ID** e **Location**. Trocar o tipo de credencial descarta os dados ainda não salvos no formulário.

Para **Cloudflare AI Gateway**, defina `account_id` como o ID de 32 caracteres da conta Cloudflare e salve o token de API em `api_key`. O token precisa da permissão **Account → Workers AI → Read**. No Cloudflare, configure as credenciais BYOK do alias padrão ou o faturamento unificado. Defina `gateway_id` para escolher o gateway ou omita o campo para usar os modelos de terceiros do gateway padrão. Use IDs completos como `openai/gpt-5.4` ou `anthropic/claude-sonnet-4.6`; os dois usam `openai.chat_completions`. Um `base_url` personalizado substitui o endpoint derivado da conta e deve terminar em `/ai`, sem `/v1`, caminho de método, parâmetros de consulta ou fragmento. Teste com uma requisição ao modelo: essa integração não oferece teste só de conexão, ferramentas nativas do servidor nem um catálogo separado do Workers AI. Consulte a [API REST unificada da Cloudflare](https://developers.cloudflare.com/ai-gateway/usage/rest-api/).

Se o gateway usa cabeçalhos para roteamento ou faturamento, adicione ao provedor até 32 **cabeçalhos adicionais de requisição**. Os valores são criptografados. As consultas expõem apenas `header_names`. Em um `PATCH` do provedor, informe um valor para definir o cabeçalho, passe `null` para removê-lo ou omita o campo para mantê-lo. Nomes de cabeçalhos de transporte, autenticação e protocolo são reservados. Guarde segredos nesses cabeçalhos criptografados. Os [cabeçalhos definidos por requisição](models.md#advanced-request-settings) ficam em configurações que podem ser consultadas.

## Provedor por assinatura do ChatGPT

Use `openai_chatgpt` para autorizar o uso do plano do ChatGPT em todo o workspace. A autorização fica armazenada no recurso do provedor.

1. Em **Workspace settings → Providers**, adicione um provedor **ChatGPT**. O fluxo padrão registra dinamicamente um cliente OAuth público e dispensa credenciais estáticas.
2. Selecione **Continue with ChatGPT** e abra o link de autorização. Durante o login, autorize o uso do plano do ChatGPT para que a conexão possa chamar os modelos.
3. Copie a URL de retorno completa da barra de endereços do navegador para **Complete callback URL** e selecione **Complete sign-in**. Copie a URL mesmo que não consiga acessar a página de loopback. Mantenha a URL em sigilo.
4. Adicione um modelo usando `openai.responses` e um slug de modelo disponível na conta. Escolha uma das opções exibidas para a conta ou informe um ID manualmente. Depois, envie uma mensagem de teste por meio de um agente.

O Service pode rodar remotamente: ele valida a URL de retorno colada e troca o código de autorização sem acessar a URL nem depender de o navegador alcançar o listener de loopback do servidor. Se a URL de retorno for inválida, corrija-a e tente novamente. Se o login falhar depois de iniciada a troca do código, inicie uma nova tentativa de autorização.

Para integrar pela API, use estas operações na sequência:

| Tarefa                     | Requisição sob `/api/v1/model-providers/{id}`                               | O que guardar ou consultar                                                                     |
| -------------------------- | --------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| Iniciar o login            | `POST /authorize` com `{}`                                                  | Abra `authorization_url` e guarde `attempt_id`                                                 |
| Concluir o login           | `POST /authorization/callback` com `attempt_id` e a `callback_url` completa | Estado da autorização                                                                          |
| Consultar o status         | `GET /authorization`                                                        | Estado sem credenciais e metadados da conta                                                    |
| Listar os modelos da conta | `GET /models`                                                               | `slug` e `display_name` dos modelos visíveis na conta (o acesso à inferência depende do plano) |
| Desconectar                | `DELETE /authorization`                                                     | Os tokens locais são removidos. Gerencie o acesso remoto nas configurações do ChatGPT          |

Um novo login reutiliza os metadados do registro anterior. Para descartar as informações guardadas sobre a conta, escolha **Use another ChatGPT account** ou envie `POST /authorize` com `{"new_registration": true}`. Se nenhum cliente estiver configurado, o Service cria um novo registro dinâmico. Se houver um cliente configurado explicitamente, ele é mantido. Credenciais do Codex não substituem essa autorização.

O provedor tem um endpoint fixo e armazena tokens e autorizações pendentes em seu próprio estado criptografado. As requisições sempre usam `store: false` e streaming. Um cliente que faz uma chamada sem streaming recebe o resultado após o Service coletar o stream. As requisições omitem temperatura, Top P e limites de tokens de saída. As demais configurações e ferramentas seguem o perfil oficial do ChatGPT; o comportamento dos modelos acessados por chave de API não se aplica automaticamente.

### Callback em implantações auto-hospedadas

Use um cliente público com `http://127.0.0.1:<port>/auth/callback`. O **OAuth client ID** e a configuração de callback de loopback definidos no editor do provedor têm precedência sobre os padrões da implantação. Campos em branco herdam esses padrões. Salve as alterações antes de reiniciar o login.

```sh
export A13N_PROVIDERS__CHATGPT_REDIRECT_URI="http://127.0.0.1:1456/auth/callback"
# Optional: reuse an issued public-client registration.
export A13N_PROVIDERS__CHATGPT_CLIENT_ID="issued-public-client"
```

Ao migrar de um cliente confidencial ou de um callback HTTPS hospedado, limpe a credencial antiga, configure um fluxo público de loopback e autorize novamente. Segredos do cliente e a antiga rota de callback hospedada não são compatíveis. Os tokens existentes de clientes públicos continuam legíveis. Após a atualização, reinicie os logins pendentes. Trocar o ID do cliente evita reutilizar as informações de conta guardadas por outro cliente.

O provedor oficial trata a expiração e renova as credenciais em caso de resposta 401. O Service salva o conjunto completo de credenciais substitutas e rejeita gravações desatualizadas após a desconexão ou a substituição das credenciais. Vários workers ainda podem tentar resgatar o mesmo token de renovação ao mesmo tempo. Monitore falhas de renovação durante o uso simultâneo da assinatura e autorize novamente quando necessário. Um provedor ativo pode manter tokens em cache após a desconexão local. Inferência, renovação e descoberta seguem os limites de transporte de modelos do Service. A troca do código de autorização usa o cliente oficial com endpoint fixo. Veja a integração compartilhada em [Autenticação de modelos](../a13n-harness/model-authentication.md).

## Provedor por assinatura do Google AI Plan

O [piloto do Ultra](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) do Google vai até 9 de janeiro de 2027 e se aplica a [sete aplicativos listados](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/). O Agent Foundation não está na lista. Use uma chave de API do Gemini, a menos que o Google tenha aprovado a implantação e o uso previsto no workspace. As perguntas frequentes do Google excluem aplicativos fora da lista, plugins não oficiais e proxies. Consulte os [critérios de elegibilidade do piloto, a cota e as implementações de referência](../a13n-harness/model-authentication.md#google-ai-plan-subscription).

Para uma integração aprovada, crie um provedor de modelos `google_ai_plan`. Informe as credenciais de registro do seu aplicativo em **Google OAuth client** ou deixe os dois campos em branco para usar o par configurado na implantação. As credenciais do provedor são criptografadas e têm precedência sobre `providers.google_ai_plan_client_id` e `providers.google_ai_plan_client_secret` (ou `A13N_GOOGLE_AI_PLAN_CLIENT_ID` e `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`). Salve, faça login com a conta pessoal Ultra elegível e cole a URL de loopback completa. Substituir ou limpar o par de credenciais desconecta a autorização. O Google exige reconexão a cada sete dias e após erros de renovação `invalid_grant` ou `invalid_dpop_proof`.

Abra **Request headers** para definir **User-Agent** (`config.user_agent`) ou configurar cabeçalhos adicionais (`extra_headers`). Se o agente de usuário não for definido, o Service usa `A13N_GOOGLE_AI_PLAN_USER_AGENT` e, na ausência desse valor, `agent-foundation/<version>`. O Service criptografa os valores dos cabeçalhos adicionais de cada provedor. Essas configurações se aplicam apenas a `google.interactions`. Os padrões do modelo e as requisições individuais não podem substituí-las.

Todos os aplicativos e modelos elegíveis compartilham uma cota mensal separada da cota do Antigravity. Aplicam-se os [termos de serviços não pagos](https://aistudio.google.com/docs/terms#unpaid-services): o Google pode registrar prompts, contexto de código, chamadas de ferramentas e respostas, e usá-los para aprimorar produtos e modelos. Mantenha código confidencial ou sujeito a regulamentação fora dessa integração. Para usar grounding com a Pesquisa Google, configure uma chave de API separada. O Service não recorre automaticamente à inferência paga.
