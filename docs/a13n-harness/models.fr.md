---
title: Modèles
description: Configurez le routage des modèles dans Harness, la résolution dynamique par exécution, les budgets de contexte, le traitement des images et l’affinité de session au niveau de la passerelle.
---

Choisissez comment Harness résout le modèle selon le périmètre de votre application :

| Besoin                                                                     | Configuration                                                                 |
| -------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| Route fixe chez un fournisseur                                             | `AgentSpec(model="openai-responses:gpt-5")`                                   |
| Client natif concret ou `TestModel` hors connexion                         | `HarnessBuilder().build(..., model=native_model)` (`AgentSpec.model=None`)    |
| Choix du tenant, du compte ou des identifiants OAuth pour chaque exécution | Chaîne logique dans `AgentSpec.model` et nouveau `RunBindings.model_resolver` |
| Fabrique de passerelle personnalisée commune au graphe d’agents            | `HarnessBuilder(gateway_provider_factory=...)` avec `gateway@provider:model`  |

## Sélection du modèle

Gardez les identifiants d’authentification hors de l’état portable `HarnessState` : indiquez un identifiant logique dans `AgentSpec.model`, puis résolvez un `Model` natif Pydantic AI pour chaque exécution :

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

Utilisez `infer_model("openai-responses:gpt-5", provider_factory=..., patches=...)` pour construire ou modifier un modèle natif de façon synchrone. Pour consulter les caractéristiques officielles de son contexte, utilisez `get_official_model_catalog()` dans `a13n_harness.model_catalog`.

## Caractéristiques des modèles et alias de configuration

Définissez `AgentSpec.model_characteristics` (`HarnessModelCharacteristics`) pour les budgets de contexte locaux, et `AgentSpec.model_settings` pour les paramètres de requête du fournisseur. Vous pouvez aussi résoudre des préréglages nommés via `resolve_model_characteristics` et `resolve_model_settings` :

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

### Règles applicables aux images en entrée

Configurez `HarnessModelCharacteristics.image_input` (`ImageInputPolicy`) ou passez `None` pour désactiver la préparation des images avant l’envoi de la requête (voir [Filtres](context.md#filters)) :

| Champ                                                                  | Valeur par défaut     | Signification                                                                                   |
| ---------------------------------------------------------------------- | --------------------- | ----------------------------------------------------------------------------------------------- |
| `support_gif`                                                          | `true`                | Autorise les GIF binaires (`false` les remplace par un texte explicatif)                        |
| `max_images` / `image_retention_ratio`                                 | `20` / `0.6`          | Nombre maximal d’images par requête et proportion conservée en cas de dépassement               |
| `max_image_bytes` / `max_image_dimension`                              | `5242880` / `8000`    | Taille maximale de l’image encodée en base64 (5 Mio) et dimension maximale sur un axe en pixels |
| `split_large_images` (`image_split_max_height`, `image_split_overlap`) | `true` (`4096`, `50`) | Découpe les images très hautes avant compression                                                |

## Affinité des requêtes au modèle

Configurez les en-têtes de session de la passerelle et l’injection automatique de `openai_prompt_cache_key`. Celle-ci est activée par défaut pour les modèles `gpt-<digit>*` et `openai/gpt-<digit>*` ; vous pouvez la régler via `A13N_HARNESS_MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED` :

```python
from a13n_harness import HarnessBuilder

builder = HarnessBuilder(
    session_affinity_header="x-litellm-session-id",
    openai_prompt_cache_key_enabled=True,
)
```

Harness renseigne les deux à partir d’un UUID v5 déterministe dérivé de `thread_id` (`derive_model_affinity_id` dans `a13n_harness.model_affinity`).

## Proxys HTTP sortants

Les routes qui utilisent `create_model_http_client()` respectent `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` et `NO_PROXY`, y compris les blocs CIDR et les suffixes de domaine.

## Vérification TLS des connexions sortantes

Les clients HTTP gérés vérifient par défaut les certificats et les noms d’hôtes. Pour diagnostiquer une interception locale uniquement, définissez `A13N_OUTBOUND_TLS_VERIFY=false` dans l’environnement du processus hôte avant son démarrage.
