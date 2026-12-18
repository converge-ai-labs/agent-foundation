---
title: Autenticação de modelos e clientes HTTP
sidebarTitle: Autenticação e clientes HTTP
description: Integre fluxos OAuth de assinaturas do Codex, ChatGPT, Grok e GitHub Copilot, coordene a renovação de credenciais e gerencie clientes HTTP personalizados.
---

Use este guia para integrar ao seu Host o login OAuth de assinaturas e clientes HTTP personalizados para modelos. Para usar o login já disponível na CLI ou na WebUI locais, veja [Modelos e autenticação no Harness UI](../a13n-harness-ui/models-and-authentication.md).

Guarde tokens de acesso, de renovação e de identidade no armazenamento privado do Host. Mantenha-os fora de `AgentSpec`, `HarnessState` e dos atributos de rastreamento. Retorne modelos autenticados pelo [resolvedor da execução](models.md#model-selection).

## OAuth do Codex e `CodexRequestModel`

Use `CodexLoginFlow` para um callback local ou `CodexDeviceAuthorizationFlow` para um código de dispositivo sem interface gráfica. Em seguida, construa `CodexRequestModel` com `OpenAICodexCredentialSource`:

```python
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.models.codex import CodexRequestModel
from a13n_harness.providers.model.oauth import CodexDeviceAuthorizationFlow


async def device_login(show_device_code, publish_login):
    auth = await CodexDeviceAuthorizationFlow.start()
    await show_device_code(auth.verification_uri, auth.user_code)
    await publish_login(await auth.wait_for_login())


async def run_codex(prompt: str, *, model_name: str, source) -> str:
    async def resolve(context, model_id):
        return CodexRequestModel(
            model_name,
            credential_source=source,
            thread_id=context.deps.thread_id,
        )

    executable = HarnessBuilder().build(AgentSpec(model="logical:codex"), output_type=str)
    result = await executable.run(prompt, bindings=RunBindings.embedded(model_resolver=resolve))
    return result.output_or_raise()
```

Passe o `thread_id` bruto: o Harness gera automaticamente um [UUID v5 para afinidade de sessão](models.md#model-request-affinity). Defina `openai_transport="websocket"` nas configurações do modelo para habilitar o transporte WebSocket da API Responses com fallback para HTTP.

## Assinaturas do Grok, GitHub Copilot e ChatGPT

- **Grok (`a13n_harness.providers.model.oauth`):** autentique com `GrokOAuthFlow.discover(...)` ou `GrokDeviceAuthorizationFlow.start(...)`. Envolva seu armazenamento `load`/`save` em `ProcessGrokCredentialSource(store)` ou implemente `load`/`rotate` atômicos entre processos. Em seguida, chame `build_grok_model(model_name, credential_source=source)`.
- **GitHub Copilot:** execute `GitHubCopilotOAuthFlow` (veja [Login do Copilot](../a13n-harness-ui/models-and-authentication.md#github-copilot-subscription)), converta a concessão uma vez com `CopilotCredentials.issued(grant, account_id=..., client_id=...)`, envolva a credencial em `ProcessCopilotCredentialSource` e chame `build_copilot_model(model_name, credential_source=source)`.
- **ChatGPT:** execute `OpenAIChatGPTOAuthFlow(app_name=..., host_id=..., redirect_uri="http://127.0.0.1:1456/auth/callback")` e passe `OpenAIChatGPTProvider(credential_source=source)` a `OpenAIResponsesModel`.

| Exceção pública de autenticação | Significado                                                                   |
| ------------------------------- | ----------------------------------------------------------------------------- |
| `ModelAuthenticationError`      | O provedor rejeitou a autenticação (a mensagem pode ser exibida na interface) |
| `CredentialRefreshError`        | A concessão de renovação foi rejeitada ou expirou                             |
| `DeviceAuthorizationError`      | O fluxo de dispositivo terminou como `expired`, `denied` ou `unsupported`     |
| `CredentialPersistenceError`    | Não foi possível persistir as credenciais rotacionadas antes do uso           |

## Assinatura do Google AI Plan

O [guia do AI Studio](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) e o [anúncio de 9 de dezembro](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/) do Google descrevem um piloto de 30 dias, até 9 de janeiro de 2027, para Amp, Vercel fx, Nous Research Hermes Agent, Stencil Labs omp, OpenClaw, OpenCode e Earendil Pi. As [perguntas frequentes do Google](https://aistudio.google.com/docs/google-ai-plan-in-other-apps#faq-unlisted-apps) restringem o piloto aos apps listados e excluem plugins e proxies não oficiais. O Agent Foundation está fora da lista. Use uma chave da API Gemini, a menos que o Google tenha aprovado o registro e o uso da sua própria aplicação.

- **Elegibilidade:** use uma conta pessoal `@gmail.com` que pague pelo Google AI Ultra como titular individual ou administrador de um plano familiar, com idade verificada de pelo menos 18 anos e em uma região com suporte ao Ultra e à API Gemini. Membros que recebem o benefício por compartilhamento familiar e assinaturas Pro, Plus, Workspace, Education e Ultra for Business não são elegíveis. Um membro da família que não paga pelo plano compartilhado ainda pode sofrer bloqueio mesmo com outra assinatura Ultra.
- **Cota:** apps e modelos elegíveis compartilham uma única franquia mensal, separada do Antigravity, do app Gemini e do AI Studio. Trocar de modelo não repõe uma franquia esgotada. Depois de atingir o limite de rajada de um minuto, aguarde de 15 a 60 segundos e tente novamente. Cota zerada e recursos incompatíveis, como fundamentação com a Pesquisa Google, resultam em falhas terminais. Configure um provedor separado com chave de API se precisar de uma alternativa paga; ela não é acionada automaticamente.
- **Dados:** aplicam-se os [termos de serviços não pagos](https://aistudio.google.com/docs/terms#unpaid-services). O Google pode registrar prompts, contexto de código, chamadas de ferramentas e respostas e usar esses dados para melhorar seus produtos e modelos. Mantenha código confidencial ou sujeito a regulação fora dessa rota.

Para uma integração aprovada pelo Google, carregue o registro com `GoogleAIPlanClient.configured(client_id, client_secret)` ou `GoogleAIPlanClient.from_environment()` (`A13N_GOOGLE_AI_PLAN_CLIENT_ID` e `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`). Vincule `GoogleAIPlanCredentialSource` à conta verificada e guarde a chave DPoP e a concessão em armazenamento privado na máquina em que o login foi feito. O Google exige reconexão a cada sete dias. Se a renovação retornar `invalid_grant` ou `invalid_dpop_proof`, faça login novamente nessa máquina. Se o consentimento estiver incompleto, aprove a permissão do Gemini.

Configure a inferência com `GoogleAIPlanProvider(..., user_agent=..., headers=...)` ou use `configuration.user_agent` e `extra_headers` ao construir a partir da definição do provedor. Campos não preenchidos podem herdar `A13N_GOOGLE_AI_PLAN_USER_AGENT` e `A13N_GOOGLE_AI_PLAN_EXTRA_HEADERS` (um objeto JSON que associa nomes de cabeçalhos a strings). Um mapa de cabeçalhos explicitamente vazio desativa essa herança para os cabeçalhos. O agente do usuário padrão é `agent-foundation/<version>`. As configurações só valem para inferência; modelos e contextos de requisição não podem alterá-las. O Harness define os cabeçalhos de autorização, protocolo e roteamento.

### Referências de implementação do piloto

O código das versões abaixo registra as identidades e o uso de cabeçalhos pelos seis apps de código aberto do piloto. Use-o como referência de implementação. Os requisitos de registro são definidos pelo Google. O Amp consta na lista do Google, mas não foi encontrado código-fonte público para sua integração.

| App                                                                                                                                                  | Registro OAuth                                                                                                                                   | Cabeçalhos de inferência                                                                                                                           | `User-Agent` padrão                            |
| ---------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------- |
| OpenClaw `v2026.12.7`                                                                                                                                | [Código](https://github.com/openclaw/openclaw/blob/v2026.12.7/extensions/google/plan-oauth.ts#L43-L53)                                           | [Código](https://github.com/openclaw/openclaw/blob/v2026.12.7/packages/ai/src/providers/google-interactions-request.ts#L32-L46)                    | `openclaw/<version>`                           |
| Pi `v1.9.0`                                                                                                                                          | [Código](https://github.com/earendil-works/pi/blob/v1.9.0/packages/coding-agent/src/core/client-identity.ts#L4-L25)                              | [Código](https://github.com/earendil-works/pi/blob/v1.9.0/packages/ai/src/utils/identity.ts#L61-L82)                                               | `pi/<version> (<platform>; <runtime>; <arch>)` |
| OpenCode `v2.5.1`                                                                                                                                    | [Código](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L26-L32)                          | [Código](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L175-L190)                          | `opencode/<semver>`                            |
| Vercel fx `v0.0.20`                                                                                                                                  | [Código](https://github.com/vercel-labs/fx/blob/v0.0.20/src/core/auth/google_oauth.zig#L51-L66)                                                  | [Código](https://github.com/vercel-labs/fx/blob/v0.0.20/src/gateway/google_gemini.zig#L1959-L1979)                                                 | `fx/<app_version>`                             |
| Nous Hermes `v1.0.0` ([versão fixada do plugin oficial](https://github.com/NousResearch/hermes-agent/blob/v1.0.0/plugin-catalog/google.yaml#L1-L13)) | [Código](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_auth.py#L205-L237) | [Código](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_client.py#L235-L244) | `hermes-agent/<base_version>`                  |
| Stencil omp `v19.4.10`                                                                                                                               | [Código](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/registry/oauth/google-ai-ultra.ts#L38-L47)                            | [Código](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/providers/google-interactions.ts#L812-L842)                             | `omp/<semver>`                                 |

## Gerencie um cliente HTTP de modelo e as camadas de novas tentativas

Use `create_model_http_client()` para gerenciar um `httpx2.AsyncClient` com timeouts definidos e novas tentativas de transporte para `429, 502, 503, 504`:

```python
from a13n_harness.models import ModelHttpRetryConfig, create_model_http_client

async with create_model_http_client(
    timeout=120,
    connect=5,
    retry=ModelHttpRetryConfig(attempts=3, max_wait_seconds=30.0),
) as client:
    # Construct your native Provider with client and await the Run inside this scope.
    ...
```

Para o roteamento de rede, veja [Proxies HTTP de saída](models.md#outbound-http-proxies) e [Verificação TLS](models.md#outbound-tls-verification). Ajuste em conjunto os limites de novas tentativas do transporte HTTP (`ModelHttpRetryConfig`), da validação no loop do agente (`AgentSpec.retries`) e da recuperação de fluxos interrompidos (`ModelRecoveryPolicy`). Assim, uma única falha não multiplica tentativas entre camadas.
