---
title: Modelos
description: Conecte provedores de LLM ao Service, cadastre modelos no workspace, ajuste os padrões de raciocínio e contexto, defina preços personalizados por token e habilite a análise de mídia.
---

Primeiro, [conecte um provedor de modelos](model-providers.md#model-providers) com as credenciais do provedor. Depois, cadastre os **modelos** no workspace. Os agentes referenciam cada modelo pela sua `key` imutável.

## Adicione um modelo

No Console, abra **Models → Add model**, escolha um provedor, selecione um modelo do catálogo (ou informe manualmente o ID usado pelo provedor), revise os recursos, as configurações e os preços e salve.

Pela API (`POST /api/v1/models`, requer a permissão `write` no workspace e no provedor):

```json
{
  "provider_id": "mprov_...",
  "key": "local-llama",
  "name": "Llama (local)",
  "config": {
    "model_name": "llama3.3",
    "model_api": "ollama.chat_completions",
    "characteristics": {"context_window_tokens": 131072},
    "settings": {"max_tokens": 4096}
  }
}
```

- Consulte os metadados públicos com `GET /api/v1/model-catalog?provider=openai&model=gpt-5.5` para preencher `characteristics`, `pricing` e `catalog_ref`.
- Atualize um modelo com `PATCH /api/v1/models/{key}` e `If-Match` (`config` substitui o objeto inteiro; para desativar o modelo, use `{"enabled": false}`).
- Em `config.characteristics`, declare o suporte nativo a entradas binárias (`image_understanding`, `video_understanding`, `audio_understanding`, `document_understanding`) e, se necessário, os limites de `image_input` (veja a [política de entrada de imagens](../a13n-harness/models.md#image-input-policy)).

Para usar voz, escolha uma [API de modelos em tempo real](model-providers.md#model-providers) ao cadastrar o modelo. Depois, selecione-o como modelo principal do agente em uma [chamada em tempo real](realtime.md). Para execuções comuns de texto, use um modelo que não seja em tempo real. Consulte a resposta de disponibilidade para saber se o modelo aceita imagens: o suporte depende do perfil do modelo em tempo real.

### Configurações avançadas de requisição

Defina os padrões do modelo em `config.settings` e os ajustes específicos do agente em `agent.config.model_settings` (por exemplo, `openai_reasoning_effort`, `max_tokens`, `temperature`, `cache: "12h"`, `openai_store: false`, `extra_headers`, `extra_body`).

Ordem de precedência: padrões do Service → `config.settings` do modelo → `model_settings` do agente. Se você passar `model_settings` em uma execução, o objeto inteiro substitui o `model_settings` do agente e é aplicado sobre os padrões do modelo.

Por padrão, o Service ativa o cache automático de prompts nos modelos compatíveis. Para definir tempos de retenção separados para Anthropic e OpenAI, adicione o seguinte ao TOML do Service:

```toml
[providers.auto_prompt_cache]
anthropic = "5m"
openai = "12h"
```

Você também pode definir a mesma política com `A13N_PROVIDERS__AUTO_PROMPT_CACHE='{"anthropic":"5m","openai":"12h"}'`. A opção da Anthropic vale para Anthropic Messages e para modelos da Anthropic acessados pelo OpenRouter ou Bedrock. A opção da OpenAI vale para Responses e Chat Completions, incluindo modelos do Azure que usam essas APIs. Opções omitidas herdam `default` (`true` se `default` também for omitido). Use `auto_prompt_cache = false` em `[providers]` para desativar os padrões globais de cache; as configurações explícitas dos modelos e agentes continuam valendo. Consulte os valores disponíveis na [referência de configuração](configuration-reference.md#providers).

Para rotear requisições com cache de prompts por um gateway compatível fora do modo em tempo real, defina `config.session_affinity_header` no provedor de modelos.

## Análise de mídia

Configure modelos de reserva no workspace para lidar com imagens, áudio ou vídeo quando o modelo principal do agente não tiver suporte nativo à modalidade. Os modelos de reserva não podem ser em tempo real. Use **Workspace settings → Media understanding** ou `GET` + `PUT /api/v1/media-understanding-defaults` com `If-Match` e `{"image": "model-key", "video": null, "audio": null}`. Quando definido no agente, `media_understanding` tem precedência sobre os padrões do workspace.

## Uso e preços

O Service atribui cada chamada (inclusive as de compactação, revisão de ferramentas, análise de mídia e subagentes) à `key` do modelo escolhido no workspace e registra uma cópia dos valores de `pricing` no [registro de uso](inspect-runs.md#usage).

## Provedores de modelos

<span id="chatgpt-subscription-provider"></span> <span id="self-hosted-callback"></span>

- [Referência de provedores de modelos](model-providers.md)
