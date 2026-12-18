---
title: Análisis de contenido multimedia
description: Inspecciona imágenes, audio, video y URL de recursos multimedia en Harness con entradas multimodales nativas o agentes especializados en el análisis.
---

Los agentes inspeccionan archivos multimedia del espacio de trabajo con `view(file_path, instructions=...)` y recursos multimedia directos por HTTP(S) con `read_media_url(url, instructions=None, media_type=None)`:

| Configuración                                              | Vía de entrega                                                                        |
| ---------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| Modalidad declarada en `AgentSpec.model_characteristics`   | Los bytes originales se envían de forma nativa como `BinaryContent`                   |
| Modalidad no declarada y proveedor alternativo configurado | Analiza el contenido un modelo alternativo especializado o un proveedor personalizado |
| Ninguna de las dos opciones configurada                    | Devuelve `media_understanding_unavailable`                                            |

## Declarar las capacidades nativas del modelo

Declara únicamente las modalidades de entrada binaria que admitan de forma nativa el modelo y el transporte activos:

```python
from a13n_harness import AgentSpec, HarnessModelCharacteristics, ModelCapability

agent_spec = AgentSpec(
    model="google-cloud:gemini-3.5-flash",
    model_characteristics=HarnessModelCharacteristics(
        capabilities=frozenset({
            ModelCapability.IMAGE_UNDERSTANDING,
            ModelCapability.VIDEO_UNDERSTANDING,
            ModelCapability.AUDIO_UNDERSTANDING,
        })
    ),
)
```

## Configurar modelos alternativos para analizar contenido multimedia

Si el modelo principal solo admite texto o no admite una modalidad, proporciona modelos alternativos con variables de entorno o con `RunBindings` por ejecución:

| Modalidad | Variable de entorno de la ruta al modelo | Variable opcional con `ModelSettings` en JSON     |
| --------- | ---------------------------------------- | ------------------------------------------------- |
| Imagen    | `A13N_HARNESS_IMAGE_UNDERSTANDING_MODEL` | `A13N_HARNESS_IMAGE_UNDERSTANDING_MODEL_SETTINGS` |
| Video     | `A13N_HARNESS_VIDEO_UNDERSTANDING_MODEL` | `A13N_HARNESS_VIDEO_UNDERSTANDING_MODEL_SETTINGS` |
| Audio     | `A13N_HARNESS_AUDIO_UNDERSTANDING_MODEL` | `A13N_HARNESS_AUDIO_UNDERSTANDING_MODEL_SETTINGS` |

También puedes vincular modelos ya resueltos, o un proveedor que implemente `supports(kind)` y `async understand(request, *, usage=None)`, en `RunBindings`:

```python
from a13n_harness import RunBindings
from a13n_harness.toolsets import AgentMediaUnderstandingProvider

provider = AgentMediaUnderstandingProvider(
    models={"audio": audio_model, "image": image_model},
    model_ids={"audio": "audio-default", "image": "image-default"},
    model_settings={"audio": {"temperature": 0.1}},
)
bindings = RunBindings.embedded(file_media_understanding=provider)
```

## Límites y atribución

- **Límites:** Imágenes de hasta 100 MiB (5 MiB en base64 por imagen o segmento preparado de forma predeterminada) y audio y video de hasta 16 MiB. `read_media_url` comprueba `RunConfiguration.allowed_hosts` en la URL inicial y hasta en cinco redirecciones.
- **Uso y permisos:** Las llamadas auxiliares registran su uso bajo `files.media_understanding` (`filesystem.view`) y `media.url_understanding` (ID de permiso `media.read_video_url`).
