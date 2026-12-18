---
title: Modelos
description: Conecta proveedores de LLM en Service, registra modelos del espacio de trabajo, configura los valores predeterminados de razonamiento y contexto, establece precios personalizados por token y habilita el análisis de contenido multimedia.
---

Primero [conecta un proveedor de modelos](model-providers.md#model-providers) con las credenciales del proveedor. Luego registra los **modelos** del espacio de trabajo: los agentes los identifican por su `key` inmutable.

## Agrega un modelo

En Console, abre **Models → Add model**, elige un proveedor y selecciona un modelo del catálogo (o ingresa manualmente el ID que usa el proveedor). Revisa las capacidades, la configuración y los precios, y guarda el modelo.

Mediante la API (`POST /api/v1/models` requiere `write` en el espacio de trabajo y en el proveedor):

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

- Consulta los metadatos públicos con `GET /api/v1/model-catalog?provider=openai&model=gpt-5.5` para completar de antemano `characteristics`, `pricing` y `catalog_ref`.
- Actualiza un modelo con `PATCH /api/v1/models/{key}` e `If-Match` (`config` reemplaza el objeto completo. Para desactivar el modelo, usa `{"enabled": false}`).
- Declara en `config.characteristics` la compatibilidad nativa con entradas binarias (`image_understanding`, `video_understanding`, `audio_understanding`, `document_understanding`) y, si corresponde, los límites de `image_input` ([política compartida de imágenes](../a13n-harness/models.md#image-input-policy)).

Para usar la voz, elige una [API de modelos en tiempo real](model-providers.md#model-providers) al registrar el modelo. Luego selecciónalo como modelo principal del agente en una [llamada en tiempo real](realtime.md). Usa un modelo que no sea en tiempo real para las ejecuciones de texto habituales. La respuesta de disponibilidad indica si el modelo admite imágenes en tiempo real, según su perfil.

### Configuración avanzada de solicitudes

Establece los valores predeterminados del modelo en `config.settings` y los ajustes específicos de cada agente en `agent.config.model_settings` (por ejemplo, `openai_reasoning_effort`, `max_tokens`, `temperature`, `cache: "12h"`, `openai_store: false`, `extra_headers`, `extra_body`).

Orden de aplicación: configuración base de Service → `config.settings` del modelo → `model_settings` del agente (un ajuste de `model_settings` para una sola ejecución reemplaza el objeto `model_settings` del agente y se aplica sobre los valores predeterminados del modelo).

Service activa de forma predeterminada la caché automática de prompts para los modelos que admiten esta función en sus solicitudes. Para definir tiempos de retención independientes para Anthropic y OpenAI, agrega lo siguiente al archivo TOML de Service:

```toml
[providers.auto_prompt_cache]
anthropic = "5m"
openai = "12h"
```

También puedes especificar la misma política con `A13N_PROVIDERS__AUTO_PROMPT_CACHE='{"anthropic":"5m","openai":"12h"}'`. La opción de Anthropic se aplica a Anthropic Messages y a los modelos de Anthropic disponibles a través de OpenRouter y Bedrock. La de OpenAI se aplica a Responses y Chat Completions, incluidos los modelos de Azure que usan esas API. Las opciones que omitas heredan `default` (`true` si también lo omites). Usa `auto_prompt_cache = false` en `[providers]` para que Service deje de aplicar los valores predeterminados de forma global. Los ajustes explícitos de cada modelo y agente siguen vigentes. Consulta la [referencia de configuración](configuration-reference.md#providers) para conocer los valores disponibles.

Para dirigir las solicitudes de modo que aprovechen la caché de prompts a través de un gateway compatible que no sea en tiempo real, configura `config.session_affinity_header` en el proveedor del modelo.

## Análisis de contenido multimedia

Configura modelos alternativos que no sean en tiempo real para todo el espacio de trabajo. Se usan para procesar imágenes, audio o video cuando el modelo principal del agente activo no admite esa modalidad de forma nativa (**Workspace settings → Media understanding**, o `GET` + `PUT /api/v1/media-understanding-defaults` con `If-Match` y `{"image": "model-key", "video": null, "audio": null}`). El campo `media_understanding` del agente, si se configura explícitamente, tiene prioridad sobre los valores predeterminados del espacio de trabajo.

## Uso y precios

Service atribuye cada llamada a la `key` del modelo seleccionado en el espacio de trabajo. Esto incluye las llamadas de compactación, revisión de herramientas, análisis de contenido multimedia y subagentes. En el [registro de uso](inspect-runs.md#usage) se guarda una copia de los valores de `pricing` vigentes para el modelo en ese momento.

## Proveedores de modelos

<span id="chatgpt-subscription-provider"></span> <span id="self-hosted-callback"></span>

- [Referencia de proveedores de modelos](model-providers.md)
