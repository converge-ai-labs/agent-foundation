---
title: Analyse multimédia
description: Analysez des images, du son, des vidéos et des URL de médias dans Harness via des entrées multimodales natives ou des modèles spécialisés.
---

Les agents examinent les fichiers multimédias de l’espace de travail avec `view(file_path, instructions=...)` et les ressources multimédias HTTP(S) directes avec `read_media_url(url, instructions=None, media_type=None)` :

| Configuration                                             | Mode de traitement                                                    |
| --------------------------------------------------------- | --------------------------------------------------------------------- |
| Modalité déclarée dans `AgentSpec.model_characteristics`  | Octets d’origine transmis nativement sous forme de `BinaryContent`    |
| Modalité non déclarée et fournisseur de secours configuré | Analyse par un modèle de secours dédié ou un fournisseur personnalisé |
| Aucune des deux configurations                            | Renvoie `media_understanding_unavailable`                             |

## Déclarer les capacités natives du modèle

Déclarez uniquement les modalités d’entrée binaires que le modèle actif et son transport prennent en charge nativement :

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

## Configurer des modèles de secours pour l’analyse multimédia

Si le modèle principal ne traite que le texte ou qu’il ne prend pas en charge une modalité, configurez des modèles de secours via les variables d’environnement ou les liaisons `RunBindings` propres à l’exécution :

| Modalité | Variable d’environnement de routage      | Variable d’environnement facultative pour le JSON `ModelSettings` |
| -------- | ---------------------------------------- | ----------------------------------------------------------------- |
| Image    | `A13N_HARNESS_IMAGE_UNDERSTANDING_MODEL` | `A13N_HARNESS_IMAGE_UNDERSTANDING_MODEL_SETTINGS`                 |
| Vidéo    | `A13N_HARNESS_VIDEO_UNDERSTANDING_MODEL` | `A13N_HARNESS_VIDEO_UNDERSTANDING_MODEL_SETTINGS`                 |
| Audio    | `A13N_HARNESS_AUDIO_UNDERSTANDING_MODEL` | `A13N_HARNESS_AUDIO_UNDERSTANDING_MODEL_SETTINGS`                 |

Vous pouvez aussi associer à `RunBindings` des modèles déjà résolus ou un fournisseur personnalisé qui implémente `supports(kind)` et `async understand(request, *, usage=None)` :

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

## Limites et attribution de l’utilisation

- **Limites :** 100 Mio pour les images (5 Mio de base64 par image ou segment préparé, par défaut), 16 Mio pour l’audio et la vidéo. `read_media_url` vérifie `RunConfiguration.allowed_hosts` sur l’URL initiale et jusqu’à 5 redirections.
- **Utilisation et permissions :** les appels auxiliaires enregistrent l’utilisation sous `files.media_understanding` (`filesystem.view`) et `media.url_understanding` (identifiant de permission `media.read_video_url`).
