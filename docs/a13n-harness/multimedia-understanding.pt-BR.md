---
title: Análise multimídia
description: Inspecione imagens, áudio, vídeo e URLs de mídia no Harness com entradas multimodais nativas ou modelos dedicados à análise.
---

Agentes inspecionam arquivos de mídia do workspace com `view(file_path, instructions=...)` e recursos de mídia HTTP(S) diretos com `read_media_url(url, instructions=None, media_type=None)`:

| Configuração                                                | Caminho de entrega                                                     |
| ----------------------------------------------------------- | ---------------------------------------------------------------------- |
| Modalidade declarada em `AgentSpec.model_characteristics`   | Envia os bytes originais como `BinaryContent` nativo                   |
| Modalidade não declarada e provedor alternativo configurado | Um modelo alternativo dedicado ou provedor personalizado faz a análise |
| Nenhuma das opções configurada                              | Retorna `media_understanding_unavailable`                              |

## Declare as capacidades nativas do modelo

Declare apenas as modalidades de entrada binária que o modelo ativo e o transporte aceitam nativamente:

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

## Configure modelos alternativos de análise multimídia

Para modelos principais que só aceitam texto ou que não aceitam certas modalidades, forneça modelos alternativos por variáveis de ambiente ou em `RunBindings` a cada execução:

| Modalidade | Variável de rota do modelo               | Variável opcional de `ModelSettings` em JSON      |
| ---------- | ---------------------------------------- | ------------------------------------------------- |
| Imagem     | `A13N_HARNESS_IMAGE_UNDERSTANDING_MODEL` | `A13N_HARNESS_IMAGE_UNDERSTANDING_MODEL_SETTINGS` |
| Vídeo      | `A13N_HARNESS_VIDEO_UNDERSTANDING_MODEL` | `A13N_HARNESS_VIDEO_UNDERSTANDING_MODEL_SETTINGS` |
| Áudio      | `A13N_HARNESS_AUDIO_UNDERSTANDING_MODEL` | `A13N_HARNESS_AUDIO_UNDERSTANDING_MODEL_SETTINGS` |

Você também pode fornecer em `RunBindings` modelos já resolvidos ou um provedor personalizado que implemente `supports(kind)` e `async understand(request, *, usage=None)`:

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

## Limites e atribuição de consumo

- **Limites:** imagens de até 100 MiB (por padrão, 5 MiB em base64 por imagem ou segmento preparado); áudio e vídeo de até 16 MiB. `read_media_url` aplica `RunConfiguration.allowed_hosts` à URL inicial e a até 5 redirecionamentos.
- **Consumo e permissões:** chamadas auxiliares registram consumo em `files.media_understanding` (`filesystem.view`) e `media.url_understanding` (ID de permissão `media.read_video_url`).
