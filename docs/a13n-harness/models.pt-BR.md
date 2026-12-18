---
title: Modelos
description: Configure roteamento e resolução dinâmica de modelos por execução, limites de contexto, políticas de entrada de imagem e afinidade de sessão do gateway no Harness.
---

Escolha como o Harness encontra o modelo de acordo com o que cabe à sua aplicação:

| Necessidade                                                              | Configuração                                                                |
| ------------------------------------------------------------------------ | --------------------------------------------------------------------------- |
| Rota fixa de provedor                                                    | `AgentSpec(model="openai-responses:gpt-5")`                                 |
| Cliente nativo concreto ou `TestModel` offline                           | `HarnessBuilder().build(..., model=native_model)` (`AgentSpec.model=None`)  |
| Escolha de inquilino, conta ou credencial OAuth por execução             | String lógica em `AgentSpec.model` e um novo `RunBindings.model_resolver`   |
| Fábrica de gateway personalizada compartilhada entre os agentes do grafo | `HarnessBuilder(gateway_provider_factory=...)` com `gateway@provider:model` |

## Seleção do modelo

Para manter credenciais fora do `HarnessState` portável, coloque um ID lógico em `AgentSpec.model` e resolva um `Model` nativo do Pydantic AI a cada execução:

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

Use `infer_model("openai-responses:gpt-5", provider_factory=..., patches=...)` para construir ou ajustar modelos nativos de forma síncrona. Para consultar as características oficiais de contexto de cada modelo, use `get_official_model_catalog()` de `a13n_harness.model_catalog`.

## Características do modelo e atalhos de configuração

Defina `AgentSpec.model_characteristics` (`HarnessModelCharacteristics`) para limites locais de contexto e `AgentSpec.model_settings` para parâmetros de requisição do provedor. Para usar predefinições por nome, chame `resolve_model_characteristics` e `resolve_model_settings`:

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

### Política de entrada de imagens

Configure `HarnessModelCharacteristics.image_input` (`ImageInputPolicy` ou `None` para desativar a preparação de imagens no momento da requisição; veja [Filtros](context.md#filters)):

| Campo                                                                  | Padrão                | Significado                                                           |
| ---------------------------------------------------------------------- | --------------------- | --------------------------------------------------------------------- |
| `support_gif`                                                          | `true`                | Aceita GIFs binários (`false` os substitui por texto explicativo)     |
| `max_images` / `image_retention_ratio`                                 | `20` / `0.6`          | Máximo de imagens por requisição e fração mantida ao exceder o limite |
| `max_image_bytes` / `max_image_dimension`                              | `5242880` / `8000`    | Máximo de bytes em base64 por imagem (5 MiB) e de pixels por eixo     |
| `split_large_images` (`image_split_max_height`, `image_split_overlap`) | `true` (`4096`, `50`) | Divide imagens altas antes da compressão                              |

## Afinidade de requisições ao modelo

Configure os cabeçalhos de sessão do gateway e a inclusão automática de `openai_prompt_cache_key`. Por padrão, ela está habilitada para modelos `gpt-<digit>*` e `openai/gpt-<digit>*`. Use `A13N_HARNESS_MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED` para alterar esse comportamento:

```python
from a13n_harness import HarnessBuilder

builder = HarnessBuilder(
    session_affinity_header="x-litellm-session-id",
    openai_prompt_cache_key_enabled=True,
)
```

O Harness preenche os dois a partir de um UUID v5 determinístico derivado de `thread_id` (`derive_model_affinity_id` em `a13n_harness.model_affinity`).

## Proxies HTTP de saída

Rotas construídas com `create_model_http_client()` respeitam `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` e `NO_PROXY`, inclusive blocos CIDR e sufixos de domínio.

## Verificação TLS nas conexões de saída

Por padrão, os clientes HTTP gerenciados verificam certificados e nomes de host. Somente para depuração local com interceptação, defina `A13N_OUTBOUND_TLS_VERIFY=false` no ambiente do processo do Host antes de iniciá-lo.
