---
title: Modelos
description: Configura el enrutamiento de modelos, los resolvedores dinámicos por ejecución, los presupuestos de contexto, las políticas de imágenes y la afinidad de sesión del gateway en Harness.
---

Elige cómo resolverá Harness cada modelo según los límites de tu aplicación:

| Necesidad                                                             | Configuración                                                               |
| --------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| Ruta fija del proveedor                                               | `AgentSpec(model="openai-responses:gpt-5")`                                 |
| Cliente nativo concreto o `TestModel` sin conexión                    | `HarnessBuilder().build(..., model=native_model)` (`AgentSpec.model=None`)  |
| Selección de tenant, cuenta o credencial OAuth por ejecución          | Cadena lógica en `AgentSpec.model` y un `RunBindings.model_resolver` nuevo  |
| Fábrica de gateway personalizada y compartida por el grafo de agentes | `HarnessBuilder(gateway_provider_factory=...)` con `gateway@provider:model` |

## Seleccionar un modelo

Mantén el `HarnessState` portable libre de credenciales. Usa un ID lógico en `AgentSpec.model` y resuelve un `Model` nativo de Pydantic AI por ejecución:

```python title="models_demo.py"
import asyncio
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from pydantic_ai.models.function import FunctionModel


async def respond(messages, info):
    yield "Route selected"


async def resolve(context, model_id):
    assert model_id == "logical:support"
    return FunctionModel(stream_function=respond)


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(model="logical:support"), output_type=str
    )
    result = await executable.run(
        "First question", bindings=RunBindings.embedded(model_resolver=resolve)
    )
    print(result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

Usa `infer_model("openai-responses:gpt-5", provider_factory=..., patches=...)` para construir o modificar modelos nativos de manera síncrona. Usa `get_official_model_catalog()` de `a13n_harness.model_catalog` para consultar las características oficiales de contexto de los modelos.

## Características del modelo y alias de configuración

Establece `AgentSpec.model_characteristics` (`HarnessModelCharacteristics`) para los presupuestos locales de contexto y `AgentSpec.model_settings` para los parámetros de solicitud que se envían al proveedor. También puedes resolver configuraciones predefinidas con nombre mediante `resolve_model_characteristics` y `resolve_model_settings`:

```python
from a13n_harness import AgentSpec, HarnessModelCharacteristics
from a13n_harness.models import resolve_model_characteristics, resolve_model_settings
from pydantic_ai.settings import ModelSettings

model = "anthropic:claude-sonnet-5"
spec = AgentSpec(
    model=model,
    model_characteristics=resolve_model_characteristics(
        model,
        aliases=("anthropic:context-1m",),  # context-200k | context-400k | context-1m
        overrides=HarnessModelCharacteristics(compact_threshold=0.85),
    ),
    model_settings=resolve_model_settings(
        model,
        aliases=("anthropic:interleaved-thinking", "anthropic:max-output-128k"),
        overrides=ModelSettings(temperature=0.2),
    ),
)
```

### Política de entrada de imágenes

Configura `HarnessModelCharacteristics.image_input` con `ImageInputPolicy`, o usa `None` para desactivar la preparación de imágenes al enviar solicitudes (consulta [Filtros](context.md#filters)):

| Campo                                                                  | Predeterminado        | Significado                                                                   |
| ---------------------------------------------------------------------- | --------------------- | ----------------------------------------------------------------------------- |
| `support_gif`                                                          | `true`                | Permite GIF binarios (`false` los sustituye por texto explicativo)            |
| `max_images` / `image_retention_ratio`                                 | `20` / `0.6`          | Máximo de imágenes por solicitud y fracción que se conserva al superarlo      |
| `max_image_bytes` / `max_image_dimension`                              | `5242880` / `8000`    | Tope por imagen en bytes base64 (5 MiB) y dimensión máxima en píxeles por eje |
| `split_large_images` (`image_split_max_height`, `image_split_overlap`) | `true` (`4096`, `50`) | Divide las imágenes altas antes de comprimirlas                               |

## Afinidad de solicitudes al modelo

Configura encabezados de sesión de gateway y la inyección automática de `openai_prompt_cache_key`. La inyección se habilita por defecto para modelos `gpt-<digit>*` y `openai/gpt-<digit>*`, y se puede activar o desactivar con `A13N_HARNESS_MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED`:

```python
from a13n_harness import HarnessBuilder

builder = HarnessBuilder(
    session_affinity_header="x-litellm-session-id",
    openai_prompt_cache_key_enabled=True,
)
```

Harness rellena ambos a partir de un UUID v5 determinista derivado de `thread_id` (`derive_model_affinity_id` en `a13n_harness.model_affinity`).

## Proxies HTTP salientes

Las rutas creadas con `create_model_http_client()` respetan `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` y `NO_PROXY`, incluidos bloques CIDR y sufijos de dominio.

## Verificación TLS saliente

Los clientes HTTP propios verifican los certificados y los nombres de host por defecto. Solo para depurar con interceptación local, establece `A13N_OUTBOUND_TLS_VERIFY=false` en el entorno del proceso host antes de iniciarlo.
