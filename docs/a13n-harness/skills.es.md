---
title: Descubrir y usar habilidades
sidebarTitle: Habilidades
description: Empaqueta procedimientos reutilizables en SKILL.md, explora los directorios de habilidades del espacio de trabajo y de la organización y controla cuáles se muestran en cada ejecución de Harness.
---

Una **habilidad** reúne instrucciones reutilizables y recursos de apoyo en `.agents/skills/<name>/SKILL.md`. `SkillsCapability()` añade a las instrucciones del modelo el catálogo de nombres y descripciones de las habilidades disponibles. `DynamicEnvironmentCapability` permite que el modelo lea `SKILL.md` bajo demanda con `view`.

## Añadir una habilidad y usarla

<span id="add-a-skill"></span>

Coloca los metadatos YAML (`name`, `description`) antes del cuerpo del procedimiento en `.agents/skills/<name>/SKILL.md`:

```markdown title=".agents/skills/code-review/SKILL.md"
---
name: code-review
description: Review a code change for correctness and maintainability.
---

# Code review

Report findings with file paths.
```

Añade `SkillsCapability()` y `DynamicEnvironmentCapability(...)` al construir el agente. Para limitar las habilidades descubiertas que estarán disponibles en una ejecución, usa `RunBindings.skill_selection`:

```python
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.capabilities import SkillsCapability
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration

agent = HarnessBuilder().build(
    AgentSpec(model="openai-responses:gpt-5"),
    output_type=str,
    capabilities=(
        SkillsCapability(),
        DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
    ),
)

result = await agent.run(
    "Review the latest diff.",
    environment=workspace_source,  # see Environments: PreparedSource
    bindings=RunBindings.embedded(skill_selection=frozenset({"code-review"})),
)
```

| `RunBindings.skill_selection` | Catálogo asociado                                                          |
| ----------------------------- | -------------------------------------------------------------------------- |
| `None` (predeterminado)       | Todas las habilidades descubiertas después de resolver duplicados          |
| `frozenset` no vacío          | Solo las habilidades indicadas (`skill_selection_unknown` si falta alguna) |
| `frozenset()`                 | Ninguna habilidad asociada                                                 |

## Añadir orígenes de la organización y materializadores

Usa `SkillManager` para añadir directorios raíz compartidos (`FileSkillSource`) o funciones `SkillMaterializer` que preparen archivos antes del descubrimiento:

```python
from a13n_harness.capabilities import FileSkillSource, SkillManager, SkillsCapability

manager = SkillManager.default(
    additional_sources=(
        FileSkillSource("organization", ("/environment/shared/skills",), required=True),
    )
)
capability = SkillsCapability(manager)
```

Si hay nombres de habilidades repetidos, de forma predeterminada prevalece el último origen. Pasa `SkillsPolicy(conflict="error")` para rechazar duplicados.

## Explorar catálogos desde el código del anfitrión

- **`FileOperator` directo:** `await manager.scan(files=files)` devuelve `tuple[SkillCatalogItem, ...]`.
- **`BoundEnvironment` abierto:** `catalog = await manager.scan_environment(environment=env)` devuelve un `BoundSkillCatalog`. Llama a `catalog.require_current(env)` antes de reutilizar las rutas resueltas tras una operación asíncrona.

## Mostrar habilidades bajo demanda

Si un agente dispone de muchas habilidades especializadas, mantén fuera del prompt inicial los procedimientos vinculados a herramientas. Activa la revisión solo cuando el agente invoque una herramienta o un comando que coincida con una regla.

Añade `expose-in-instructions: false` y una o más entradas `triggers` a los metadatos de `SKILL.md`. Las entradas se combinan con un **O** lógico. Basta con que una coincida para pausar la ejecución y permitir que el modelo lea `SKILL.md` y revise la llamada antes de continuar:

```markdown title=".agents/skills/site-release/SKILL.md"
---
name: site-release
description: Build and publish documentation releases safely with site-cli.
expose-in-instructions: false
triggers:
  - shell: [site-cli, publish]
  - shell: [site-cli, build]
  - path: docs/**
  - tool: mcp/linear/*
  - tool_group: site-release
---

# Site release

Run preflight checks before publishing and link the release issue in Linear.
```

Una vez que el modelo lee `SKILL.md` íntegro (hasta el final a través de una o más páginas de `view`, con `read_skill` o con una respuesta de revisión que incluya el contenido), todas las condiciones de esa habilidad se consideran satisfechas mientras el documento permanezca en el contexto activo del modelo. Las habilidades ocultas conservan su ruta normal de lectura, el presupuesto ampliado de `view` para Markdown y su conservación en arranques en frío.

### Activadores de comandos de shell

Un activador `shell` comprueba las llamadas a `environment.shell_exec` por el nombre base del ejecutable y, opcionalmente, por un prefijo literal de subcomando de hasta cuatro tokens. Puedes escribir una lista (`[site-cli, publish]`) o una cadena separada por espacios (`site-cli publish`). Usa varias entradas `- shell:` para cubrir distintos subcomandos.

| Comando en `shell_exec`                   | ¿Coincide con `shell: [site-cli, publish]`? | Motivo                                                                                              |
| ----------------------------------------- | ------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| `site-cli publish --prod`                 | Sí                                          | Coinciden el ejecutable y el prefijo del subcomando.                                                |
| `TOKEN=1 /usr/local/bin/site-cli publish` | Sí                                          | Se descartan las asignaciones iniciales a variables de entorno y la parte de directorio de la ruta. |
| `cd web && env -- site-cli publish 2>&1`  | Sí                                          | Se divide en `&&`, `\|`, `;` y saltos de línea fuera de comillas y se omiten las redirecciones.     |
| `site-cli build`                          | No                                          | El subcomando es distinto. Añade `- shell: [site-cli, build]` para cubrirlo.                        |
| `site-cli --verbose publish`              | No                                          | La opción global va antes de `publish`. En este caso usa `- shell: site-cli`.                       |
| `echo "site-cli publish"`                 | No                                          | Es un argumento de cadena entre comillas.                                                           |
| `cat <<'EOF'\nsite-cli publish\nEOF`      | No                                          | Se omiten las líneas del cuerpo del documento en línea (here-doc).                                  |
| `sh -c "site-cli publish"`                | No                                          | Las cadenas de un comando envolvente o una subshell no se expanden.                                 |

Si una CLI suele aceptar opciones globales antes de los subcomandos, o una habilidad abarca todo el binario, omite el subcomando (`- shell: site-cli`). Las habilidades de CLI ocultas no aparecen en `<available-skills>`. Para que el modelo sepa que el binario existe, añade una nota breve en las instrucciones del agente o en una habilidad introductoria con las CLI instaladas.

### Herramientas MCP, prefijos y proxy de Tool Search

Un activador `tool` coincide con el identificador canónico de permisos de la herramienta (`tool_id`), que permanece estable aunque cambie el nombre con el que se muestra:

- **Herramientas integradas:** espacios de nombres separados por puntos, como `filesystem.edit` o `filesystem.*`.
- **Servidores MCP:** `mcp/<source_id>/<tool_name>` o `mcp/<source_id>/*`. `<source_id>` es `MCPServer.id`: por ejemplo, `MCPServer(id="linear")` produce `mcp/linear/create_issue`.
- **Conjuntos de herramientas de funciones o conectores:** `tool/<source_id>/<tool_name>` o `tool/<source_id>/*`.

Estas dos configuraciones funcionan con las mismas reglas:

- **Herramientas MCP con prefijo o con otro nombre:** `PrefixedToolset` y `RenamedToolset` solo cambian el nombre que ve el modelo, como `lin_create_issue`. Harness retira esas envolturas estándar al resolver `tool_id`, así que `- tool: mcp/linear/*` sigue coincidiendo. Si usas una envoltura propia para cambiar nombres, envuelve primero el origen con `ToolIdentityToolset`. Si el servidor MCP devuelve los nombres con prefijo en `tools/list`, usa el nombre que devuelve o `mcp/<source_id>/*`.
- **Proxy de Tool Search (`ToolSearchCapability`):** apunta a la herramienta subyacente (`mcp/linear/*`), sin incluir el proxy externo `call_tool`. Las llamadas de descubrimiento de solo lectura (`discover_tools` y `describe_tool`) siguen sin interrupción. Si el modelo invoca `call_tool` para un destino que coincide, Harness exige la revisión de ese destino y devuelve el punto de control estructurado a través de `call_tool`. Lo mismo se aplica dentro de `CodeActCapability`.

Usa `- tool_group: site-release` para que coincida cualquier destino asignado a ese grupo con nombre del proxy de [Tool Search](tool-search.md). Los nombres de grupo distinguen mayúsculas de minúsculas y aceptan de 1 a 32 letras ASCII, dígitos, guiones bajos o guiones. Empieza con una letra y evita `__`. Usa un grupo acotado para las funciones o herramientas MCP relacionadas y reglas `shell` independientes para los comandos de CLI del mismo flujo. Procura que coincidan una o dos habilidades por llamada. Si solo coincide una habilidad breve, `reject_and_inline` evita una lectura adicional. Si un grupo coincide con decenas de habilidades, añade rondas de revisión y puede superar el límite de elementos del punto de control.

### Configurar la visibilidad y la entrega en Python

Configura en `SkillsCapability` qué habilidades se muestran al agente, cómo se entregan para revisión y qué ajustes aplican a cada una:

```python
from a13n_harness.capabilities import (
    ShellCommandTrigger,
    SkillCatalogExposure,
    SkillGatePolicy,
    SkillOverride,
    SkillsCapability,
    SkillTriggerOverride,
    ToolGroupTrigger,
    ToolTrigger,
)

capability = SkillsCapability(
    exposure=SkillCatalogExposure(mode="untriggered"),
    gate=SkillGatePolicy(delivery="reject_and_inline", max_inline_bytes=12_000),
    overrides={
        "site-release": SkillOverride(
            trigger_override=SkillTriggerOverride.append(
                ShellCommandTrigger.command("site-cli preview"),
                ToolTrigger(tool_id="mcp/linear/*"),
                ToolGroupTrigger(group="site-release"),
            ),
        ),
    },
)
```

- **Modos de visibilidad:** omite `mode` (`None`) para respetar `expose-in-instructions` de cada habilidad. Usa `untriggered` para mostrar solo las que no tienen activadores efectivos, o `all`, `none` o `selected` (`names=...`) para indicar la selección explícitamente.
- **Modos de entrega:** `reject` (predeterminado) pausa la ejecución y devuelve la ruta de `SKILL.md` para usar `view` o `read_skill`. `reject_and_inline` incluye `SKILL.md` completo en el punto de control de revisión cuando coincide una sola habilidad y cabe dentro de `max_inline_bytes` (hasta `20,000` bytes). `off` desactiva las pausas por activadores.
- **Modos de ajuste por habilidad:** `trigger_override` admite `inherit` (predeterminado), `none` (borra los activadores), `replace` o `append` (sin duplicados y con hasta 128 activadores por habilidad). `SkillGatePolicy` limita cuántos bloqueos consecutivos puede provocar una habilidad en cada ejecución (`max_blocks_per_skill`, 4 de forma predeterminada) y cuántos elementos de revisión se listan en cada punto de control (`max_skills_per_checkpoint`, 8 de forma predeterminada).

Cuando una llamada coincide, el punto de control se entrega correctamente con `code: "skill_review_required"` y `executed: false`. El modelo lee el `SKILL.md` indicado o incluido, comprueba si necesita archivos adicionales y repite o ajusta la llamada. Los permisos de ejecución se siguen aplicando al continuar. Las sesiones de Live en tiempo real muestran el catálogo y las herramientas de lectura sin pausas por activadores.

En CodeAct, una llamada anidada que coincide detiene el bloque de ejecución con `paused_for_skill_review`. Las llamadas anteriores o en paralelo pueden haber surtido efecto. Consulta `completed_calls` y las instrucciones de la habilidad para decidir qué queda pendiente. `run_code` reinicia su intérprete en línea y conserva los valores almacenados de forma explícita.

## Ampliar el catálogo

`SkillsPolicy.max_skills` vale 2.048 de forma predeterminada y admite hasta 10.000. `SkillManager.default(policy=...)` aplica el mismo límite a la raíz del espacio de trabajo, con un mínimo de 256 entradas para dejar margen a archivos como `README.md`. Para reducir el tamaño del prompt, usa `SkillCatalogExposure(mode="untriggered")` o muestra una lista breve explícita. Si el anfitrión ya valida los manifiestos de paquetes, usa un `ManifestSkillSource` para reutilizar esas entradas del catálogo y colocar sus archivos al abrir el montaje:

```python
from a13n_harness.capabilities import SkillCatalogExposure, SkillsCapability, SkillsPolicy
from a13n_harness.capabilities.skills import ManifestSkillSource, SkillCatalogItem, SkillManager

source = ManifestSkillSource(
    source_id="organization",
    roots=("/workspace/org-skills",),
    items=(
        SkillCatalogItem(
            name="site-release",
            description="Release the documentation site.",
            path="/workspace/org-skills/site-release",
        ),
    ),
)
capability = SkillsCapability(
    manager=SkillManager((source,), policy=SkillsPolicy(max_skills=5_000)),
    exposure=SkillCatalogExposure(mode="untriggered"),
)
```

Para un agente con acceso a un entorno y un catálogo totalmente oculto, configura `SkillsPolicy(max_skills=5_000, preparation="background")` y `SkillCatalogExposure(mode="none")`. Deja sin configurar los ajustes de visibilidad por habilidad y los servidores MCP de habilidades. El escaneo y la preparación de los activadores se solapan con la primera solicitud al modelo. La primera llamada a una herramienta espera a que termine la preparación y muestra los errores antes de ejecutarse. Una respuesta de solo texto puede concluir sin esperar al catálogo. Conserva el modo predeterminado `eager` si incluyes habilidades en el prompt o necesitas detectar fallos de preparación antes de la inferencia.
