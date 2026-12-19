---
title: Modelos y autenticación
description: Configura claves de API y suscripciones OAuth (Codex, ChatGPT, Grok y GitHub Copilot), ajusta el esfuerzo de razonamiento y gestiona el contexto en Harness UI.
---

Un **Modelo** es una conexión reutilizable con un proveedor y sus ajustes de solicitud (`models/*.yaml`). Un **Agente** elige un Modelo por ID y aporta instrucciones y herramientas. Las credenciales se guardan por separado del YAML.

## Crear y gestionar Modelos

Agrega un Modelo en **Settings → Models** de la WebUI o mediante la CLI:

```console
a13n-harness-ui add model
```

1. Elige un proveedor o protocolo de API, o una suscripción (ChatGPT, Codex, Grok o GitHub Copilot).
2. Conecta las credenciales: selecciona una clave guardada, ingresa una nueva, indica una variable de entorno o elige un grupo de cuentas de suscripción.
3. Selecciona un modelo sugerido o escribe el ID que usa el proveedor. Revisa los valores predeterminados de razonamiento, velocidad y presupuesto de contexto, y guarda.
4. Selecciona el Modelo en una conversación (`/model` en la TUI o al pie del cuadro de redacción en la WebUI) y envía un mensaje breve para comprobar la conexión.

En la WebUI, abre un Modelo y selecciona **Model defaults → Context** para configurar **Context budget** (presupuesto de tokens que Harness usa para gestionar el contexto), **Auto-compaction threshold** (90 % por defecto) y **Context reminder threshold** (65 % por defecto). Borra un umbral para restablecer su valor. El editor muestra cifras aproximadas de tokens cuando conoce la ventana de contexto.

En la TUI:

| Comando                           | Efecto                                                                    |
| --------------------------------- | ------------------------------------------------------------------------- |
| `/agent` o `/agent agent-primary` | Selecciona la configuración completa del Agente                           |
| `/model` o `/model model-primary` | Elige otro Modelo y lo recuerda para este Proyecto                        |
| `/model default`                  | Restablece el Modelo y borra la selección recordada del Proyecto          |
| `/thinking` / `/thinking default` | Consulta o restablece el esfuerzo de razonamiento de la próxima Ejecución |
| `/status`                         | Muestra el Agente, el Modelo activo y el uso                              |

## Ejemplo de Modelo de Codex

1. Inicia sesión con `a13n-harness-ui login codex`.
2. Guarda `models/codex.yaml` al lado del archivo raíz de configuración (`a13n-harness-ui config path`):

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

3. Ejecuta `a13n-harness-ui config validate`, selecciona `/model model-codex` y envía un mensaje de prueba.

Los Modelos con suscripción de Codex usan el modo de razonamiento predeterminado del proveedor. Harness UI oculta **Reasoning mode** y omite cualquier selección anterior de Pro o Standard al enviar o reintentar un mensaje. Puedes seguir ajustando el esfuerzo de razonamiento y la velocidad. La selección explícita del modo de razonamiento está disponible en los Modelos compatibles con la API OpenAI Responses.

## Referencia del archivo de Modelo

Cada archivo de Modelo requiere `schema_version: "1"`, `kind: model`, un ID único con prefijo `model-` y `name`:

| Campo                   | Valor predeterminado | Significado                                                                   |
| ----------------------- | -------------------- | ----------------------------------------------------------------------------- |
| `route`                 | Obligatorio          | Proveedor e ID del modelo (por ejemplo, `openai-responses:gpt-5`)             |
| `authentication`        | Obligatorio          | Origen de credenciales que corresponde a la ruta                              |
| `settings`              | `{}`                 | Parámetros de solicitud (razonamiento, `max_tokens`, `temperature`, etc.)     |
| `model_configuration`   | `{}`                 | Configuración de conexión (`base_url`, `session_affinity_header`)             |
| `model_characteristics` | `null`               | Presupuesto de contexto local, umbrales de compactación y política multimedia |

La autenticación con clave de API admite una variable de entorno o una clave guardada (`a13n-harness-ui auth key set key-primary`):

```yaml
authentication:
  kind: api_key
  env: OPENAI_API_KEY # or credential_ref: key-primary
```

La autenticación con suscripciones usa `chatgpt_subscription`, `codex_subscription`, `grok_subscription` o `copilot_subscription` (con `group` opcional para Codex y Grok).

### Política de contexto y modalidades de entrada

Configura los presupuestos locales y las capacidades multimedia en `model_characteristics`:

| Campo                                    | Valor predeterminado    | Significado                                                                                                                          |
| ---------------------------------------- | ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `context_window_tokens`                  | `null`                  | Presupuesto de contexto local de trabajo                                                                                             |
| `proactive_context_management_threshold` | `0.65`                  | Fracción de contexto para avisos tras recibir resultados de herramientas; `null` los desactiva                                       |
| `compact_threshold`                      | `0.90`                  | Fracción que activa la compactación                                                                                                  |
| `capabilities`                           | `[]`                    | Tipos de entrada binaria: `image_understanding`, `audio_understanding`, `video_understanding`, `document_understanding`              |
| `image_input`                            | Valores predeterminados | Límites de imagen (`max_images`, `image_retention_ratio`, `max_image_bytes`, `support_gif`); `null` desactiva la entrada de imágenes |
| `video_input.max_video_bytes`            | `10485760`              | Presupuesto de video en base64 por video y por solicitud                                                                             |
| `audio_input.max_audio_bytes`            | `10485760`              | Presupuesto de audio en base64 por archivo y por solicitud                                                                           |

## Ajustes nativos de solicitud y conexión

Abre **Settings → Models → Prompt caching** para establecer el valor de la instancia y elegir por separado la retención de Anthropic y OpenAI. Usa **Follow default** para heredar el ajuste de la instancia, u **Off** para dejar de agregar valores predeterminados para ese proveedor. La configuración equivalente en `a13n-harness-ui.yaml` es:

```yaml
auto_prompt_cache:
  anthropic: 5m
  openai: 12h
```

El valor inicial es **Provider default** (`true`). Usa `auto_prompt_cache: false` para dejar de agregar valores predeterminados a todos los modelos. Anthropic abarca las rutas Anthropic Messages y Claude en OpenRouter. OpenAI abarca las API OpenAI Responses y Chat Completions. Las opciones de retención dependen del modelo y de la API.

Abre **Model defaults → Prompt caching** de un Modelo para reemplazar la política de la instancia. **Automatic** la hereda; **Disabled** escribe `cache: false`. La ruta determina las opciones de retención. El editor muestra **Custom** si el YAML contiene una política distinta. Si eliges otro modo, solo se reemplaza la configuración de caché del Modelo. Para la caché por bloque de Anthropic, tienen prioridad los valores explícitos. El adaptador del proveedor puede aumentar la retención de un punto de corte anterior para igualar la de uno posterior.

Usa `settings` para los parámetros del proveedor (`max_tokens`, `temperature`, `thinking`, `openai_reasoning_effort`, `anthropic_thinking`, `google_thinking_config`, `service_tier`, `openai_transport: websocket|http`, `extra_headers`, `extra_body`).

En las conexiones de OpenAI o Codex, abre **Model defaults → Service speed** para elegir **Provider default** (omite `openai_service_tier` y `service_tier`), **Standard** (`openai_service_tier: default`) o **Fast - priority usage** (`openai_service_tier: priority`). Las solicitudes con suscripción de Codex omiten `auto` en el nivel superior para usar el valor predeterminado del proveedor. Conservan los niveles explícitos como `default` y `priority`, así como los valores directos de `extra_body.service_tier`.

Usa `model_configuration.base_url` para endpoints HTTP con clave de API o gateways personalizados (por ejemplo, `route: google-cloud:<model-id>` con `base_url: https://gateway.example.com`). Las rutas de suscripción y `xai:` nativo con gRPC no admiten un `base_url` personalizado.

## Inicio de sesión con suscripciones y claves de API

| Proveedor      | Comando de inicio de sesión             | Notas                                                                               |
| -------------- | --------------------------------------- | ----------------------------------------------------------------------------------- |
| Claves de API  | `a13n-harness-ui auth key set <key-id>` | Se guardan en el almacén local de claves y se referencian mediante `credential_ref` |
| Codex / Grok   | `a13n-harness-ui login codex` / `grok`  | OAuth en el navegador; admite grupos de cuentas con nombre                          |
| ChatGPT        | `a13n-harness-ui login chatgpt`         | OAuth con URL de retorno que se pega manualmente                                    |
| GitHub Copilot | `a13n-harness-ui login copilot`         | Autorización del dispositivo con el ID público de la aplicación de Copilot          |

En **Settings → Accounts → Subscription accounts**, elige **Sign in again** si Codex rechazó la autorización. Si el único error fue al actualizar los datos de consumo, usa **Retry refresh**. La tarjeta indica cuándo se obtuvo por última vez la cuota guardada.

Al dirigir solicitudes, Harness UI omite las cuentas que requieren volver a iniciar sesión. Si importaste el inicio de sesión de una CLI, inicia sesión aquí para crear una sesión independiente de Harness UI y mantener intacta la de la CLI.

### Suscripción de GitHub Copilot

Ejecuta `a13n-harness-ui login copilot`, abre la URL de verificación de GitHub que aparece e ingresa el código de dispositivo. Puedes usar el flujo sin registrar tu propia aplicación OAuth. Configura `route: github-copilot:<model-id>` con `authentication: {kind: copilot_subscription}`.

### Suscripción de Google AI Plan

Google limita la [prueba piloto de Ultra](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) a las aplicaciones de su lista hasta el 9 de enero de 2027 (consulta el [anuncio](https://blog.google/innovation-and-ai/technology/developers-tools/google-ai-ultra-eligible-coding-agents/)). Agent Foundation no figura en la lista. Para usar Gemini sin que Google apruebe tu aplicación, configura una clave de API de Gemini. Consulta [Requisitos, cuota e implementaciones de referencia](../a13n-harness/model-authentication.md#google-ai-plan-subscription).

Si tu integración está aprobada, abre **Settings → Accounts & keys → Subscription accounts**. Abre la cuenta de Google AI Plan, elige **Configure** y guarda el par de credenciales del cliente OAuth aprobado para tu aplicación. Selecciona **Connect account** e inicia sesión con la cuenta personal de Ultra que cumple los requisitos. Si el equipo anfitrión es remoto, usa la devolución de llamada manual y pega la URL de bucle local completa del navegador. **Clear saved client** restablece el par de credenciales del despliegue (`A13N_GOOGLE_AI_PLAN_CLIENT_ID` y `A13N_GOOGLE_AI_PLAN_CLIENT_SECRET`). Vuelve a conectar cada siete días o cuando Google rechace la autorización con `invalid_grant` o `invalid_dpop_proof`.

En **Configure → Request headers**, puedes definir `User-Agent` y agregar, editar o eliminar encabezados individuales. Deja el valor de un encabezado existente en blanco para conservarlo. Elige **Reset headers** y luego **Save** para volver a los valores predeterminados del despliegue. Los valores guardados permanecen en el almacén privado del anfitrión y no se muestran. Cambiar encabezados conserva el inicio de sesión.

La cuota mensual se comparte entre las aplicaciones y los modelos elegibles y es independiente de Antigravity. Se aplican las [condiciones de los servicios no remunerados](https://aistudio.google.com/docs/terms#unpaid-services) de Google. Es posible que Google registre las solicitudes, el contexto de código, las llamadas a herramientas y las respuestas, y que los use para mejorar productos y modelos. Evita usar código confidencial o regulado. Si el servicio no está disponible, Harness UI no cambia automáticamente a una clave de API de Gemini de pago.

### Ubicación del almacén de cuentas

Las credenciales y los grupos de suscripción (`subscription_groups/*.yaml`) se guardan en el directorio de estado de Harness UI (`~/.a13n-harness-ui/` por defecto), con permisos de archivo exclusivos para el propietario. Mantén las claves de API y los tokens de OAuth fuera de los archivos YAML.

### Valores predeterminados para comprensión multimedia

Si el Modelo activo no puede leer imágenes, audio o video de forma nativa, configura los IDs de Modelos alternativos en **Settings → Models** (o `/model defaults` en la TUI), en `media_understanding.image`, `.audio` y `.video` de `a13n-harness-ui.yaml`.
