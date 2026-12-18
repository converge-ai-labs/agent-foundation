---
title: Modelos e autenticação
description: Configure chaves de API e assinaturas OAuth do Codex, ChatGPT, Grok e GitHub Copilot. Ajuste o esforço de raciocínio e a janela de contexto no Harness UI.
---

Um **modelo** é uma conexão reutilizável com um provedor, acompanhada de parâmetros de requisição (`models/*.yaml`). Um **agente** seleciona um modelo pelo ID e acrescenta instruções e ferramentas. As credenciais são armazenadas separadamente do YAML.

## Crie e gerencie modelos

Adicione um modelo em **Configurações → Modelos**, na WebUI, ou pela CLI:

```console
a13n-harness-ui add model
```

1. Escolha um provedor e protocolo de API ou uma assinatura (ChatGPT, Codex, Grok ou GitHub Copilot).
2. Conecte as credenciais: escolha uma chave salva, adicione uma nova chave, faça referência a uma variável de ambiente ou escolha um grupo de contas de assinatura.
3. Escolha um modelo sugerido ou informe o ID do modelo no provedor, revise os padrões de raciocínio, velocidade e limite de contexto e salve.
4. Selecione o modelo em uma conversa (`/model` na TUI ou rodapé do campo de mensagem da WebUI) e envie uma mensagem curta para verificar a conexão.

Na WebUI, abra um modelo e selecione **Padrões do modelo → Contexto**. Defina o **Limite de contexto** (quantidade de tokens de trabalho que o Harness usa para gerenciar o contexto), o **Limiar de compactação automática** (90% por padrão) e o **Limiar de lembrete de contexto** (65% por padrão). Limpe qualquer um dos limiares para restaurar seu valor padrão. O editor mostra a contagem aproximada de tokens quando conhece o tamanho da janela de contexto.

Na TUI:

| Comando                            | Efeito                                                                 |
| ---------------------------------- | ---------------------------------------------------------------------- |
| `/agent` ou `/agent agent-primary` | Seleciona toda a configuração do agente                                |
| `/model` ou `/model model-primary` | Altera o modelo e lembra a escolha no projeto                          |
| `/model default`                   | Remove a seleção explícita de modelo e a escolha lembrada pelo projeto |
| `/thinking` / `/thinking default`  | Consulta ou redefine o esforço de raciocínio para a próxima execução   |
| `/status`                          | Mostra agente e modelo ativos e o uso                                  |

## Exemplo de modelo Codex

1. Entre com `a13n-harness-ui login codex`.
2. Salve `models/codex.yaml` no diretório da configuração principal (`a13n-harness-ui config path`):

```yaml title="models/codex.yaml"
schema_version: "1"
kind: model
id: model-codex
name: Codex
route: openai-codex:gpt-6.2-sol
authentication:
  kind: codex_subscription
settings:
  openai_reasoning_effort: high
  openai_reasoning_summary: detailed
  openai_store: false
model_characteristics:
  context_window_tokens: 350000
  proactive_context_management_threshold: 0.65
  compact_threshold: 0.90
```

3. Execute `a13n-harness-ui config validate`, selecione `/model model-codex` e teste com uma mensagem.

Modelos com assinatura Codex usam o modo de raciocínio padrão do provedor. O Harness UI oculta **Modo de raciocínio** e ignora seleções anteriores de Pro ou Padrão ao enviar ou tentar novamente. O esforço de raciocínio e a velocidade ainda podem ser ajustados. A seleção explícita do modo de raciocínio está disponível em modelos compatíveis do OpenAI Responses.

## Referência do arquivo de modelo

Cada arquivo de modelo exige `schema_version: "1"`, `kind: model`, um ID exclusivo com prefixo `model-` e `name`:

| Campo                   | Padrão      | Finalidade                                                              |
| ----------------------- | ----------- | ----------------------------------------------------------------------- |
| `route`                 | Obrigatório | Provedor e ID do modelo (por exemplo, `openai-responses:gpt-5`)         |
| `authentication`        | Obrigatório | Origem da credencial, compatível com a rota                             |
| `settings`              | `{}`        | Parâmetros da requisição (raciocínio, `max_tokens`, `temperature` etc.) |
| `model_configuration`   | `{}`        | Configuração da conexão (`base_url`, `session_affinity_header`)         |
| `model_characteristics` | `null`      | Limite de contexto local, limiares de compactação e política de mídia   |

Para autenticar por chave de API, use uma variável de ambiente ou uma chave salva (`a13n-harness-ui auth key set key-primary`):

```yaml
authentication:
  kind: api_key
  env: OPENAI_API_KEY # or credential_ref: key-primary
```

Para autenticar por assinatura, use `chatgpt_subscription`, `codex_subscription`, `grok_subscription` ou `copilot_subscription`. Para Codex e Grok, `group` é opcional.

### Política de contexto e modalidades

Defina os limites locais e a compatibilidade com mídias em `model_characteristics`:

| Campo                                    | Padrão         | Significado                                                                                                             |
| ---------------------------------------- | -------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `context_window_tokens`                  | `null`         | Limite de trabalho para o contexto local                                                                                |
| `proactive_context_management_threshold` | `0.65`         | Fração do contexto que aciona lembretes após resultados de ferramentas; `null` desativa esses lembretes                 |
| `compact_threshold`                      | `0.90`         | Fração do contexto que aciona a compactação                                                                             |
| `capabilities`                           | `[]`           | Tipos de entrada binária: `image_understanding`, `audio_understanding`, `video_understanding`, `document_understanding` |
| `image_input`                            | Valores padrão | Limites de imagem (`max_images`, `image_retention_ratio`, `max_image_bytes`, `support_gif`); `null` desativa            |
| `video_input.max_video_bytes`            | `10485760`     | Limite de vídeo codificado em base64 por vídeo e por requisição                                                         |
| `audio_input.max_audio_bytes`            | `10485760`     | Limite de áudio codificado em base64 por arquivo e por requisição                                                       |

## Parâmetros nativos de requisição e conexão

Abra **Configurações → Modelos → Cache de prompts** para definir o padrão da instância e escolher tempos de retenção independentes para Anthropic e OpenAI. Use **Seguir padrão** para herdar a configuração da instância ou **Desativado** para deixar de adicionar padrões ao provedor. A configuração equivalente em `a13n-harness-ui.yaml` é:

```yaml
auto_prompt_cache:
  anthropic: 5m
  openai: 12h
```

A opção padrão é **Padrão do provedor** (`true`). Defina `auto_prompt_cache: false` para deixar de aplicar padrões de cache a todos os modelos. A opção Anthropic abrange rotas Anthropic Messages e Claude via OpenRouter; a opção OpenAI abrange as APIs OpenAI Responses e Chat Completions. A retenção disponível depende do modelo e da API.

Para substituir a política da instância, abra **Padrões do modelo → Cache de prompts** no modelo. **Automático** herda a política; **Desativado** grava `cache: false`. A rota determina as opções de retenção. O editor mostra **Personalizado** quando o YAML contém uma política fora dessas opções. Ao escolher outro modo, só as configurações de cache do modelo mudam. No cache por blocos da Anthropic, os valores definidos nos blocos têm precedência. O adaptador do provedor pode aumentar a retenção de um ponto de corte anterior para igualá-la à de um ponto posterior.

Use `settings` para parâmetros do provedor (`max_tokens`, `temperature`, `thinking`, `openai_reasoning_effort`, `anthropic_thinking`, `google_thinking_config`, `service_tier`, `openai_transport: websocket|http`, `extra_headers`, `extra_body`).

Em conexões OpenAI ou Codex, abra **Padrões do modelo → Velocidade do serviço** e escolha **Padrão do provedor** (omite `openai_service_tier` e `service_tier`), **Padrão** (`openai_service_tier: default`) ou **Rápido — uso prioritário** (`openai_service_tier: priority`). Requisições de assinatura Codex omitem `auto` no nível superior para usar o padrão do provedor. Os níveis explícitos, como `default` e `priority`, e as substituições diretas via `extra_body.service_tier` são preservados.

Use `model_configuration.base_url` para endpoints HTTP com chave de API ou gateways personalizados (por exemplo, `route: google-cloud:<model-id>` com `base_url: https://gateway.example.com`). Rotas por assinatura e o gRPC nativo de `xai:` não aceitam `base_url` personalizada.

## Login por assinatura e chaves de API

| Provedor       | Comando                                 | Observações                                                                    |
| -------------- | --------------------------------------- | ------------------------------------------------------------------------------ |
| Chaves de API  | `a13n-harness-ui auth key set <key-id>` | Guardadas no armazenamento local de chaves; referenciadas por `credential_ref` |
| Codex / Grok   | `a13n-harness-ui login codex` / `grok`  | OAuth no navegador; aceita grupos de contas nomeados                           |
| ChatGPT        | `a13n-harness-ui login chatgpt`         | Fluxo OAuth com colagem da URL de callback                                     |
| GitHub Copilot | `a13n-harness-ui login copilot`         | Autorização de dispositivo com o ID público do aplicativo Copilot              |

Em **Configurações → Contas → Contas de assinatura**, escolha **Entrar novamente** quando o Codex rejeitar a autorização. Se apenas a atualização do uso falhou, escolha **Tentar atualizar novamente**. O cartão mostra quando a cota salva foi consultada pela última vez.

Ao rotear requisições, o Harness UI ignora contas que exigem nova autenticação. Se você importou o login de uma CLI, entre pelo Harness UI para criar uma sessão independente e preservar o login da CLI.

### Assinatura GitHub Copilot

Execute `a13n-harness-ui login copilot`, abra a URL de verificação do GitHub exibida e digite o código do dispositivo. O fluxo dispensa o registro de um aplicativo OAuth próprio. Use `route: github-copilot:<model-id>` com `authentication: {kind: copilot_subscription}`.

### Assinatura Google AI Plan

O Google limita o [Piloto Ultra](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) aos aplicativos da lista até 9 de janeiro de 2027 (veja o [Anúncio](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/)). O Agent Foundation não consta da lista. Para usar Gemini sem aprovação prévia do Google para seu aplicativo, configure uma chave de API Gemini. Consulte [Elegibilidade do piloto, cotas e implementações de referência](../a13n-harness/model-authentication.md#google-ai-plan-subscription).

Para uma integração aprovada, abra **Configurações → Contas e chaves → Contas de assinatura**. Abra a conta Google AI Plan, escolha **Configurar** e salve o par de credenciais OAuth aprovado para seu aplicativo. Selecione **Conectar conta** e entre como assinante Ultra pessoal elegível. Se o host for remoto, use o callback manual e cole a URL de loopback completa do navegador. **Limpar cliente salvo** volta a usar o par da implantação (`A13N_GOOGLE_AI_PLAN_CLIENT_ID` e `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`). Reconecte a cada sete dias ou quando o Google rejeitar a autorização com `invalid_grant` ou `invalid_dpop_proof`.

Em **Configurar → Cabeçalhos da requisição**, você pode definir `User-Agent` e adicionar, editar ou remover cabeçalhos individuais. Para manter o valor atual de um cabeçalho, deixe o campo vazio. Para restaurar os padrões da implantação, escolha **Redefinir cabeçalhos** e depois **Salvar**. Os valores salvos ficam no armazenamento privado do host e não são exibidos. Alterar os cabeçalhos mantém a conta conectada.

A cota mensal é compartilhada entre aplicativos e modelos elegíveis e é independente do Antigravity. Aplicam-se os [Termos de serviços não pagos](https://aistudio.google.com/docs/terms#unpaid-services) do Google. Prompts, contexto de código, chamadas de ferramentas e respostas podem ser registrados e usados para melhorar produtos e modelos. Evite código confidencial ou sujeito a regulação. O Harness UI não troca automaticamente para uma chave de API Gemini paga.

### Onde as contas são armazenadas

Credenciais e grupos de assinatura (`subscription_groups/*.yaml`) ficam no diretório de estado do Harness UI (`~/.a13n-harness-ui/` por padrão), com permissões de arquivo limitadas ao proprietário. Mantenha chaves de API e tokens OAuth brutos fora dos arquivos YAML.

### Padrões de análise de mídia

Se o modelo ativo não aceitar imagens, áudio ou vídeo nativamente, configure os IDs dos modelos alternativos em **Configurações → Modelos** ou com `/model defaults` na TUI. No `a13n-harness-ui.yaml`, as opções correspondentes são `media_understanding.image`, `.audio` e `.video`.
