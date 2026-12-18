---
title: Multimodale Medienanalyse
description: Untersuche Bilder, Audio, Videos und Medien-URLs in Harness mit nativen multimodalen Modelleingaben oder spezialisierten Medienanalyse-Agents.
---

Agents untersuchen Mediendateien im Workspace mit `view(file_path, instructions=...)` und direkte HTTP(S)-Medienressourcen mit `read_media_url(url, instructions=None, media_type=None)`:

| Konfiguration                                                    | Verarbeitungsweg                                                           |
| ---------------------------------------------------------------- | -------------------------------------------------------------------------- |
| Modalität in `AgentSpec.model_characteristics` deklariert        | Originalbytes werden nativ als `BinaryContent` übergeben.                  |
| Nicht deklarierte Modalität mit konfiguriertem Fallback-Provider | Ein eigenes Fallback-Model oder ein eigener Provider analysiert die Daten. |
| Keine der beiden Optionen konfiguriert                           | Der Aufruf gibt `media_understanding_unavailable` zurück.                  |

## Native Model-Fähigkeiten deklarieren

Deklariere nur binäre Eingabemodalitäten, die das aktive Model und der Transport nativ unterstützen:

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

## Fallback-Models für die Medienanalyse konfigurieren

Wenn das primäre Model nur Text akzeptiert oder eine bestimmte Modalität nicht unterstützt, hinterlege Fallback-Models über Umgebungsvariablen oder `RunBindings` pro Run:

| Modalität | Umgebungsvariable für die Model-Route    | Optionale Umgebungsvariable für `ModelSettings` als JSON |
| --------- | ---------------------------------------- | -------------------------------------------------------- |
| Bild      | `A13N_HARNESS_IMAGE_UNDERSTANDING_MODEL` | `A13N_HARNESS_IMAGE_UNDERSTANDING_MODEL_SETTINGS`        |
| Video     | `A13N_HARNESS_VIDEO_UNDERSTANDING_MODEL` | `A13N_HARNESS_VIDEO_UNDERSTANDING_MODEL_SETTINGS`        |
| Audio     | `A13N_HARNESS_AUDIO_UNDERSTANDING_MODEL` | `A13N_HARNESS_AUDIO_UNDERSTANDING_MODEL_SETTINGS`        |

Alternativ binde aufgelöste Models oder einen eigenen Provider in `RunBindings`. Eigene Provider implementieren `supports(kind)` und `async understand(request, *, usage=None)`:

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

## Grenzen und Zuordnung

- **Grenzen:** Bilder bis 100 MiB (standardmäßig 5 MiB Base64 pro vorbereitetem Bild oder Segment); Audio und Video bis 16 MiB. `read_media_url` prüft `RunConfiguration.allowed_hosts` für die anfängliche URL und bis zu 5 Weiterleitungen.
- **Nutzung und Berechtigungen:** Hilfsaufrufe erfassen ihre Nutzung unter `files.media_understanding` (`filesystem.view`) und `media.url_understanding` (Berechtigungs-ID `media.read_video_url`).
