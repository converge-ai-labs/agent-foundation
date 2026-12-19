---
title: Autenticación de modelos y clientes HTTP
sidebarTitle: Autenticación y clientes HTTP
description: Integra flujos OAuth de suscripción (Codex, ChatGPT, Grok y GitHub Copilot), coordina la renovación de credenciales y gestiona el ciclo de vida de clientes HTTP propios.
---

Usa esta guía para integrar el inicio de sesión OAuth de suscripciones y clientes HTTP de modelo personalizados en tu host. Para usar el inicio de sesión local ya preparado en la CLI o WebUI, consulta [Modelos y autenticación en Harness UI](../a13n-harness-ui/models-and-authentication.md).

Guarda los tokens de acceso, actualización e identidad en almacenamiento controlado por el host, fuera de `AgentSpec`, `HarnessState` y los atributos de trazas. Devuelve modelos autenticados desde el [resolvedor de cada ejecución](models.md#model-selection).

## OAuth de Codex y `CodexRequestModel`

Usa `CodexLoginFlow` para una devolución de llamada local o `CodexDeviceAuthorizationFlow` para un código de dispositivo sin interfaz. Después, construye `CodexRequestModel` con un `OpenAICodexCredentialSource`:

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

Pasa el `thread_id` original. Harness deriva automáticamente la [afinidad de sesión mediante UUID v5](models.md#model-request-affinity). Configura `openai_transport="websocket"` en los ajustes del modelo para habilitar el transporte WebSocket de Responses con respaldo por HTTP.

## Suscripciones de Grok, GitHub Copilot y ChatGPT

- **Grok (`a13n_harness.providers.model.oauth`):** Autentica con `GrokOAuthFlow.discover(...)` o `GrokDeviceAuthorizationFlow.start(...)`. Envuelve tu almacén `load`/`save` en `ProcessGrokCredentialSource(store)`, o implementa `load`/`rotate` atómicos entre procesos. Construye `build_grok_model(model_name, credential_source=source)`.
- **GitHub Copilot:** Ejecuta `GitHubCopilotOAuthFlow` (consulta [Inicio de sesión con Copilot](../a13n-harness-ui/models-and-authentication.md#github-copilot-subscription)), convierte una vez la concesión con `CopilotCredentials.issued(grant, account_id=..., client_id=...)`, envuélvela en `ProcessCopilotCredentialSource` e invoca `build_copilot_model(model_name, credential_source=source)`.
- **ChatGPT:** Ejecuta `OpenAIChatGPTOAuthFlow(app_name=..., host_id=..., redirect_uri="http://127.0.0.1:1456/auth/callback")` y pasa `OpenAIChatGPTProvider(credential_source=source)` a `OpenAIResponsesModel`.

| Excepción pública de autenticación | Significado                                                              |
| ---------------------------------- | ------------------------------------------------------------------------ |
| `ModelAuthenticationError`         | El proveedor rechazó la autenticación; se puede mostrar en la interfaz   |
| `CredentialRefreshError`           | La concesión de actualización fue rechazada o venció                     |
| `DeviceAuthorizationError`         | El flujo de dispositivo terminó como `expired`, `denied` o `unsupported` |
| `CredentialPersistenceError`       | No se pudieron guardar las credenciales rotadas antes de usarlas         |

## Suscripción a Google AI Plan

La [guía de AI Studio](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) y el [anuncio del 9 de diciembre](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/) de Google describen un piloto de 30 días, hasta el 9 de enero de 2027, para Amp, Vercel fx, Nous Research Hermes Agent, Stencil Labs omp, OpenClaw, OpenCode y Earendil Pi. Las [preguntas frecuentes de Google](https://aistudio.google.com/docs/google-ai-plan-in-other-apps#faq-unlisted-apps) solo permiten las aplicaciones enumeradas y excluyen los plugins y proxies no oficiales. Agent Foundation no figura en la lista. Usa una clave de API de Gemini salvo que Google haya aprobado el registro y el uso de tu propia aplicación.

- **Requisitos:** Usa una cuenta personal `@gmail.com` que pague Google AI Ultra como titular individual o administrador de un plan familiar, con edad verificada de al menos 18 años y en una región donde estén disponibles Ultra y la API de Gemini. Quedan excluidos los miembros que reciben el plan familiar compartido y los planes Pro, Plus, Workspace, Education y Ultra for Business. Un miembro de la familia que no paga el plan familiar puede quedar bloqueado aunque tenga una suscripción Ultra independiente.
- **Cuota:** Las aplicaciones y modelos admitidos consumen una misma cuota mensual, independiente de Antigravity, la app de Gemini y AI Studio. Cambiar de modelo no restablece una cuota agotada. Si alcanzas un límite temporal de un minuto, puedes reintentar tras 15–60 segundos. El agotamiento de cuota y las funciones no compatibles, como el uso de Google Search para fundamentar respuestas, son errores terminales. Configura un proveedor separado con clave de API cuando sea necesario. No hay respaldo automático de pago.
- **Datos:** Se aplican las [condiciones de los servicios sin costo](https://aistudio.google.com/docs/terms#unpaid-services). Google puede registrar prompts, contexto de código, llamadas a herramientas y respuestas, y usarlos para mejorar sus productos y modelos. Mantén el código confidencial y sujeto a regulación fuera de esta ruta.

Para una integración aprobada por Google, configura el registro con `GoogleAIPlanClient.configured(client_id, client_secret)` o `GoogleAIPlanClient.from_environment()` (`A13N_GOOGLE_AI_PLAN_CLIENT_ID` y `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`). Vincula `GoogleAIPlanCredentialSource` a la cuenta verificada y guarda la clave DPoP y la concesión en almacenamiento privado del equipo en el que iniciaste sesión. Google requiere volver a conectar la cuenta cada siete días. Los errores `invalid_grant` o `invalid_dpop_proof` durante la actualización también requieren iniciar sesión otra vez en ese equipo. Si el consentimiento quedó incompleto, aprueba el permiso de Gemini.

Configura la inferencia mediante `GoogleAIPlanProvider(..., user_agent=..., headers=...)` o usa `configuration.user_agent` y `extra_headers` al construir desde la definición del proveedor. Si no se especifican, los valores pueden heredarse de `A13N_GOOGLE_AI_PLAN_USER_AGENT` y `A13N_GOOGLE_AI_PLAN_EXTRA_HEADERS` (un objeto JSON de nombres de encabezados con valores de cadena). Un mapa de encabezados explícitamente vacío impide usar los encabezados de respaldo. El agente de usuario predeterminado es `agent-foundation/<version>`. Estos ajustes solo afectan a la inferencia y ni el modelo ni el contexto de solicitud pueden modificarlos. Harness añade por su cuenta los encabezados de autorización, protocolo y enrutamiento.

### Referencias de implementación del piloto

El código de estas versiones muestra las identidades de aplicación y el manejo de encabezados de las seis aplicaciones de código abierto del piloto. Sirve como referencia de implementación; los requisitos de registro los define Google. Google incluye Amp en su lista, pero no se encontró código público de su integración.

| Aplicación                                                                                                                                              | Registro OAuth                                                                                                                                   | Encabezados de inferencia                                                                                                                          | `User-Agent` predeterminado                    |
| ------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------- |
| OpenClaw `v2026.12.7`                                                                                                                                   | [Código](https://github.com/openclaw/openclaw/blob/v2026.12.7/extensions/google/plan-oauth.ts#L43-L53)                                           | [Código](https://github.com/openclaw/openclaw/blob/v2026.12.7/packages/ai/src/providers/google-interactions-request.ts#L32-L46)                    | `openclaw/<version>`                           |
| Pi `v1.9.0`                                                                                                                                             | [Código](https://github.com/earendil-works/pi/blob/v1.9.0/packages/coding-agent/src/core/client-identity.ts#L4-L25)                              | [Código](https://github.com/earendil-works/pi/blob/v1.9.0/packages/ai/src/utils/identity.ts#L61-L82)                                               | `pi/<version> (<platform>; <runtime>; <arch>)` |
| OpenCode `v2.5.1`                                                                                                                                       | [Código](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L26-L32)                          | [Código](https://github.com/anomalyco/opencode/blob/v2.5.1/packages/core/src/plugin/provider/google-ai-plan.ts#L175-L190)                          | `opencode/<semver>`                            |
| Vercel fx `v0.0.20`                                                                                                                                     | [Código](https://github.com/vercel-labs/fx/blob/v0.0.20/src/core/auth/google_oauth.zig#L51-L66)                                                  | [Código](https://github.com/vercel-labs/fx/blob/v0.0.20/src/gateway/google_gemini.zig#L1959-L1979)                                                 | `fx/<app_version>`                             |
| Nous Hermes `v1.0.0` ([revisión fijada del plugin oficial](https://github.com/NousResearch/hermes-agent/blob/v1.0.0/plugin-catalog/google.yaml#L1-L13)) | [Código](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_auth.py#L205-L237) | [Código](https://github.com/NousResearch/hermes-official-plugins/blob/436d7be866a2fafa046a1c14e97ac1474bb7f767/google/account_client.py#L235-L244) | `hermes-agent/<base_version>`                  |
| Stencil omp `v19.4.10`                                                                                                                                  | [Código](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/registry/oauth/google-ai-ultra.ts#L38-L47)                            | [Código](https://github.com/can1357/oh-my-pi/blob/v19.4.10/packages/ai/src/providers/google-interactions.ts#L812-L842)                             | `omp/<semver>`                                 |

## Administrar un cliente HTTP de modelo y sus niveles de reintento

Usa `create_model_http_client()` para administrar tu propio `httpx2.AsyncClient` con tiempos de espera acotados y reintentos de transporte (`429, 502, 503, 504`):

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

Consulta [Proxies HTTP salientes](models.md#outbound-http-proxies) y [Verificación TLS](models.md#outbound-tls-verification) para configurar la red. Coordina los presupuestos de reintento de transporte HTTP (`ModelHttpRetryConfig`), validación del bucle de agente (`AgentSpec.retries`) y recuperación de flujos interrumpidos (`ModelRecoveryPolicy`) para que un solo fallo no multiplique los reintentos entre capas.
