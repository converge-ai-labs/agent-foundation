---
title: Referencia de proveedores de modelos
description: Referencia completa para configurar conexiones con OpenAI, Anthropic, Gemini, Bedrock, Vertex AI, Azure, Codex, ChatGPT y gateways personalizados en Service.
---

Consulta esta referencia para configurar tu proveedor después de elegir [cómo trabajar con modelos](models.md).

## Proveedores de modelos

1. Abre **Models → Add model**. Si el espacio de trabajo no tiene proveedores, se abre directamente el formulario de conexión. Si ya hay alguno, selecciónalo o elige **Connect a new provider**.
2. Elige el tipo de proveedor e ingresa los datos de conexión. Usa los campos de credenciales para las claves de API.
3. Guarda el proveedor y sigue los pasos de [Agregar un modelo](models.md#add-a-model). Para administrar la cuenta más adelante, abre **Workspace settings → Providers**.

![Catálogo de proveedores de modelos en Console](../../.github/assets/console-model-providers.webp)

El tipo de proveedor determina con qué API puedes invocar el modelo. La primera API de cada fila es la predeterminada:

| Tipo de proveedor                                                  | API de modelos                                                                                                                |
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
| `openai_chatgpt`                                                   | `openai.responses`; autoriza la conexión como se describe más adelante                                                        |

Los modelos Realtime usan los endpoints oficiales. Para Azure OpenAI, define `resource_endpoint` en el dominio `*.openai.azure.com`. Consulta la [API Realtime (alfa)](realtime.md#choose-a-provider-and-transport) para conocer las restricciones de endpoints y encabezados.

Los clientes de la API crean cuentas en `/api/v1/model-providers`. Consulta `GET /api/v1/provider-types/model` para obtener los esquemas de configuración, credenciales y parámetros de solicitud del despliegue. La mayoría de los tipos de proveedor con clave de API aceptan `credential: {"api_key": "..."}` y un `config.base_url` opcional. En [Operaciones con proveedores](resources.md#providers) se explica cómo guardar, probar y rotar las credenciales.

Para estos proveedores de Chat Completions, conserva el ID completo del modelo en el proveedor y usa el endpoint predeterminado, salvo que tu cuenta requiera otro:

| Tipo de proveedor | Endpoint predeterminado                 | Canal del catálogo |
| ----------------- | --------------------------------------- | ------------------ |
| `fireworks`       | `https://api.fireworks.ai/inference/v1` | `fireworks-ai`     |
| `together`        | `https://api.together.xyz/v1`           | `togetherai`       |
| `cerebras`        | `https://api.cerebras.ai/v1`            | `cerebras`         |
| `sambanova`       | `https://api.sambanova.ai/v1`           | `sambanova`        |
| `vercel`          | `https://ai-gateway.vercel.sh/v1`       | `vercel`           |
| `xai`             | `https://api.x.ai/v1`                   | `xai`, `x-ai`      |

Por ejemplo, Fireworks usa ID como `accounts/fireworks/models/llama-v3p3-70b-instruct`, Together usa `meta-llama/Llama-3.3-70B-Instruct-Turbo` y Vercel usa ID de gateway como `anthropic/claude-sonnet-4.6`. Elige un ID disponible para tu cuenta. Estos endpoints corresponden a Chat Completions por HTTP. Esa API no ofrece Responses ni las herramientas de búsqueda nativas del servidor de xAI. Usa `xai.realtime` para Grok Voice. Todos estos proveedores, salvo Vercel, ofrecen una prueba que comprueba solo la conexión. La lista pública de modelos de Vercel no permite validar las credenciales, así que verifica el acceso con una solicitud al modelo.

Para **Google Vertex AI**, elige la credencial que corresponda a tu método de acceso:

- **API key:** usa esta opción para un gateway con clave de API o para Vertex Express Mode. Deja Project ID y Location en blanco. Si usas un gateway, ingresa su origen en Base URL sin añadir `/v1beta1` ni la ruta de un modelo. El SDK envía `x-goog-api-key` a `/v1beta1/publishers/google/models/...`.
- **Service account:** ingresa el objeto de credenciales de la cuenta de servicio sin anidar, junto con los campos obligatorios Project ID y Location. Al cambiar de tipo de credencial, se descarta lo que ya ingresaste en el formulario.

Para **Cloudflare AI Gateway**, ingresa el ID de 32 caracteres de tu cuenta de Cloudflare en `account_id` y guarda el token de API en `api_key`. El token requiere el permiso **Account → Workers AI → Read**. Configura en Cloudflare las credenciales BYOK del alias predeterminado o la facturación unificada. Define `gateway_id` para elegir un gateway, u omítelo para usar los modelos de terceros del gateway predeterminado. Usa ID completos como `openai/gpt-5.4` o `anthropic/claude-sonnet-4.6`; ambos usan `openai.chat_completions`. Un `base_url` personalizado sustituye el endpoint derivado de la cuenta y debe terminar en `/ai`, sin `/v1`, ruta de método, cadena de consulta ni fragmento. Verifica el acceso con una solicitud al modelo. Esta integración no ofrece una prueba exclusiva de conexión, herramientas nativas del servidor ni un catálogo separado de Workers AI. Consulta la [API REST unificada de Cloudflare](https://developers.cloudflare.com/ai-gateway/usage/rest-api/).

Si el gateway enruta o factura según los encabezados, agrega hasta 32 **encabezados adicionales de solicitud** al proveedor. Los valores se cifran; las consultas solo devuelven `header_names`. En una solicitud `PATCH` al proveedor, un valor establece el encabezado correspondiente, `null` lo elimina y, si lo omites, se conserva. Los nombres de encabezados usados para el transporte, la autenticación y el protocolo están reservados. Usa estos encabezados cifrados para los secretos. Los [encabezados de cada solicitud](models.md#advanced-request-settings) forman parte de la configuración que se puede leer.

## Proveedor de suscripción a ChatGPT

Usa `openai_chatgpt` para autorizar el uso del plan de ChatGPT en todo el espacio de trabajo. La autorización se guarda en el recurso del proveedor.

1. En **Workspace settings → Providers**, agrega un proveedor **ChatGPT**. El flujo predeterminado registra dinámicamente un cliente OAuth público y no requiere una credencial estática.
2. Selecciona **Continue with ChatGPT** y abre el enlace de autorización. Al iniciar sesión, autoriza el uso del plan de ChatGPT para que la conexión pueda invocar modelos.
3. Copia la URL de retorno completa de la barra de direcciones del navegador y pégala en **Complete callback URL**. Después, selecciona **Complete sign-in**. Cópiala aunque no se pueda acceder a la página de loopback. Mantén la URL en privado.
4. Agrega un modelo con `openai.responses` y el slug de un modelo de tu cuenta. Selecciona uno de los modelos visibles para tu cuenta o ingresa un ID manualmente. Luego, envía un mensaje de prueba a través de un agente.

Service puede ejecutarse de forma remota: valida la URL de retorno que pegaste e intercambia el código sin hacer una solicitud a esa URL ni exigir que el navegador pueda conectarse a la dirección de loopback del servidor. Si ingresaste una URL de retorno no válida, puedes corregirla y volver a intentarlo. Una vez iniciado el intercambio del código, si el inicio de sesión falla, debes iniciar otro intento de autorización.

Para una integración con la API, usa estas operaciones en orden:

| Tarea                           | Solicitud bajo `/api/v1/model-providers/{id}`                                | Qué conservar o consultar                                                                                     |
| ------------------------------- | ---------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| Iniciar sesión                  | `POST /authorize` con `{}`                                                   | Abre `authorization_url` y conserva `attempt_id`                                                              |
| Completar el inicio de sesión   | `POST /authorization/callback` con `attempt_id` y el `callback_url` completo | Estado de la autorización                                                                                     |
| Consultar el estado             | `GET /authorization`                                                         | Estado sin credenciales y metadatos de la cuenta                                                              |
| Listar los modelos de la cuenta | `GET /models`                                                                | `slug` y `display_name` visibles para la cuenta (el acceso a la inferencia depende de lo que incluya el plan) |
| Desconectar                     | `DELETE /authorization`                                                      | Se eliminan los tokens locales. Gestiona el acceso remoto en la configuración de ChatGPT                      |

Al volver a iniciar sesión, se reutilizan los metadatos de registro. Si seleccionas **Use another ChatGPT account** o envías `POST /authorize` con `{"new_registration": true}`, se omiten las sugerencias de cuenta guardadas. Si no hay ningún cliente configurado, se crea un registro dinámico nuevo. Si hay un cliente configurado explícitamente, se conserva. Las credenciales de Codex no sustituyen esta autorización.

Este proveedor usa un endpoint fijo y guarda los tokens y las autorizaciones pendientes en un estado cifrado propio del proveedor. Las solicitudes siempre usan `store: false` y una respuesta en streaming. Si el cliente no pide streaming, recibe la respuesta completa tras recopilar el flujo. Se omiten la temperatura, Top P y los límites de tokens de salida. El resto de la configuración y las herramientas se rigen por el perfil oficial de ChatGPT, así que el comportamiento de los modelos con clave de API no se traslada automáticamente.

### URL de retorno en despliegues autohospedados

Usa un cliente público con `http://127.0.0.1:<port>/auth/callback`. El campo **OAuth client ID** y la configuración de la URL de retorno de loopback del editor de proveedores tienen prioridad sobre los valores predeterminados del despliegue. Si dejas los campos en blanco, heredan esos valores. Guarda los cambios antes de iniciar sesión de nuevo.

```sh
export A13N_PROVIDERS__CHATGPT_REDIRECT_URI="http://127.0.0.1:1456/auth/callback"
# Optional: reuse an issued public-client registration.
export A13N_PROVIDERS__CHATGPT_CLIENT_ID="issued-public-client"
```

Si migras desde un cliente confidencial o desde una URL de retorno HTTPS alojada, elimina la credencial anterior, configura un flujo público de loopback y vuelve a autorizar. No se admiten los secretos de cliente ni la antigua ruta de retorno alojada. Los tokens de los clientes públicos existentes se pueden seguir leyendo; reinicia los intentos de inicio de sesión pendientes después de actualizar. Cambiar el ID de cliente evita que se reutilicen las sugerencias de cuenta guardadas por otro cliente.

El proveedor oficial gestiona la caducidad y la renovación ante una respuesta 401. Service guarda las credenciales de reemplazo completas y rechaza los intentos de guardar credenciales obsoletas después de una desconexión o un reemplazo. Varios workers aún pueden intentar usar el mismo token de renovación al mismo tiempo. Supervisa los errores de renovación durante el uso simultáneo de la suscripción y vuelve a autorizar cuando sea necesario. Un proveedor activo puede conservar tokens en caché después de una desconexión local. La inferencia, la renovación y la consulta de modelos se rigen por los límites de transporte de modelos de Service. El intercambio del código de autorización usa el cliente oficial con endpoint fijo. Consulta [Autenticación de modelos](../a13n-harness/model-authentication.md) para conocer la integración compartida.

## Proveedor de suscripción a Google AI Plan

El [programa piloto de Ultra](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) de Google está vigente hasta el 9 de enero de 2027 para [siete aplicaciones incluidas en la lista](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/). Agent Foundation no figura en ella. Usa una clave de API de Gemini a menos que Google haya aprobado tanto el despliegue como el uso previsto en el espacio de trabajo. Las preguntas frecuentes de Google excluyen las aplicaciones que no están en la lista, los complementos no oficiales y los proxies. Consulta los [requisitos de participación, la cuota y las implementaciones de referencia del programa piloto](../a13n-harness/model-authentication.md#google-ai-plan-subscription).

Para una integración aprobada, crea un proveedor de modelos `google_ai_plan`. Ingresa los datos de registro de tu aplicación en **Google OAuth client** o deja ambos campos en blanco para usar los del despliegue. Las credenciales del proveedor se cifran y tienen prioridad sobre `providers.google_ai_plan_client_id` y `providers.google_ai_plan_client_secret` (o `A13N_GOOGLE_AI_PLAN_CLIENT_ID` y `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`). Guarda los cambios, inicia sesión con la cuenta personal de Ultra que cumpla los requisitos y pega la URL de loopback completa. Si sustituyes o eliminas ese par de credenciales, se desvincula la autorización. Google exige volver a conectar la cuenta cada siete días y después de un error `invalid_grant` o `invalid_dpop_proof` al renovar las credenciales.

Abre **Request headers** para establecer **User-Agent** (`config.user_agent`) o configurar encabezados adicionales (`extra_headers`). Si no defines el agente de usuario, se usa `A13N_GOOGLE_AI_PLAN_USER_AGENT` o, si tampoco está definido, `agent-foundation/<version>`. Service cifra los valores de los encabezados adicionales de cada proveedor. Estos ajustes solo se aplican a `google.interactions`. Ni los valores predeterminados del modelo ni las solicitudes individuales pueden modificarlos.

Todas las aplicaciones y los modelos elegibles comparten una cuota mensual independiente de Antigravity. Se aplican las [condiciones de los servicios gratuitos](https://aistudio.google.com/docs/terms#unpaid-services): Google puede registrar los prompts, el contexto de código, las llamadas a herramientas y las respuestas, y usarlos para mejorar sus productos y modelos. No uses esta vía para código confidencial o sujeto a regulación. Para fundamentar las respuestas con Google Search, configura una clave de API por separado. Service no cambia automáticamente a la inferencia de pago.
