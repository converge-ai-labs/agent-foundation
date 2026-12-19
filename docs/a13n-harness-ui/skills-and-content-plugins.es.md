---
title: Habilidades y Content Plugins
description: Extiende tu Agente con procedimientos reutilizables y distribuye equipos de subagentes y flujos de trabajo con Content Plugins alojados en Git.
---

Una **habilidad** (Skill) reúne un procedimiento reutilizable en un directorio con un archivo de instrucciones `SKILL.md`. Las habilidades se cargan bajo demanda. El modelo primero ve descripciones breves del catálogo y solo lee el `SKILL.md` completo cuando aparece una tarea pertinente.

Un **Content Plugin** empaqueta varias habilidades y subagentes especializados en un repositorio Git con control de versiones. Cualquier integrante del equipo puede instalarlo con un solo comando.

## Activar habilidades

Comprueba que el Agente activo tenga la capacidad `skills` en su archivo YAML del directorio `agents/`:

```yaml title="agents/default.yaml"
capabilities:
  - capability: dynamic_environment
  - capability: skills
    configuration:
      roots: []  # Automatically discover from project and user directories
```

Valida la configuración:

```bash
a13n-harness-ui config validate
```

Inicia la TUI (`a13n-harness-ui`). Escribe `$` en el cuadro de redacción para abrir el selector interactivo de habilidades o invoca una directamente por su nombre:

```text
Use $harness-ui-configuration to review how Model configuration files are structured.
```

Al iniciar la Ejecución, el Agente consulta el catálogo seleccionado, usa las herramientas de archivos para leer `SKILL.md` completo y sigue el procedimiento descrito.

### Escribir tu primera habilidad

Para crear una habilidad personalizada, basta con un directorio y un archivo Markdown. Crea `~/.agents/skills/change-summary/SKILL.md` en el equipo anfitrión:

```markdown title="~/.agents/skills/change-summary/SKILL.md"
---
name: change-summary
description: Summarize code changes and git commits cleanly for pull request reviews.
---

When asked to summarize code changes, structure your output into three distinct sections:

1. **Architectural Intent**: High-level summary of what changed and why.
2. **Key Modifications**: Grouped bullet points covering altered modules and interfaces.
3. **Validation & Risks**: List of tests executed, edge cases considered, and potential regressions.

Ask clarifying questions if git diff context is incomplete rather than assuming behavior.
```

Inicia una Ejecución en la TUI, escribe `$change-summary` y proporciona un diff de Git. El Agente toma tus instrucciones como guía para organizar su respuesta.

Si la habilidad solo se aplica a un repositorio, guárdala en `<project-root>/.agents/skills/change-summary/SKILL.md`.

## Instalar un Content Plugin

Los Content Plugins agrupan habilidades y subagentes definidos en Markdown en un repositorio Git.

1. Busca un repositorio Git que contenga un manifiesto de plugin válido.
2. Instala el plugin desde la CLI:

```bash
a13n-harness-ui plugin install https://github.com/example-org/team-agent-plugins.git
```

Durante el desarrollo, puedes instalarlo desde un directorio local. Pasa la ruta de ese directorio:

```bash
a13n-harness-ui plugin install /path/to/my-plugin-repo
```

Verifica la instalación:

```bash
a13n-harness-ui plugin list --format json
```

Las habilidades del plugin aparecen de inmediato en el menú de autocompletado `$` de la TUI y la WebUI.

## Usar subagentes de un plugin

Los Content Plugins también pueden incluir subagentes especializados en Markdown, por ejemplo, para auditoría de seguridad, documentación o revisión de código. Para agregar uno al Agente principal, referencia su ID en el YAML del Agente:

```yaml title="agents/default.yaml"
subagents:
  - markdown: subagent-security-reviewer
```

Valida con `a13n-harness-ui config validate`. El Agente principal ya puede delegar tareas especializadas al subagente.

## Eliminar un Content Plugin

Para desinstalar un plugin y quitar los archivos que instaló de tu entorno local:

```bash
a13n-harness-ui plugin uninstall plugin-review
```

Comprueba que el plugin dejó de aparecer en `a13n-harness-ui plugin list`.

## Crear un repositorio de Content Plugins

Para preparar un Content Plugin que puedas distribuir, crea lo siguiente:

1. Crea `.agents/plugins/marketplace.yaml` en la raíz del repositorio Git:

```yaml title=".agents/plugins/marketplace.yaml"
schema_version: "1"
name: Team Workflows
plugins:
  - path: ./plugins/engineering
```

2. Crea el manifiesto en `plugins/engineering/.a13n-plugin/plugin.yaml`:

```yaml title="plugins/engineering/.a13n-plugin/plugin.yaml"
schema_version: "1"
kind: content_plugin
id: plugin-engineering-tools
name: Engineering Workflows
version: "1.0.0"
description: Standardized engineering review skills and specialized auditor subagents.
skills: ./skills
subagents: ./subagents
```

3. Guarda los directorios de habilidades dentro de `plugins/engineering/skills/` (por ejemplo, `skills/change-summary/SKILL.md`) y los archivos Markdown de subagentes en `plugins/engineering/subagents/`.

Confirma los archivos en Git y comparte la URL del repositorio con tu equipo.

### Campos del catálogo

| Campo            | Descripción                                            | Requisito             |
| :--------------- | :----------------------------------------------------- | :-------------------- |
| `schema_version` | Versión del formato del manifiesto                     | Debe ser `"1"`        |
| `name`           | Nombre legible de la colección                         | De 1 a 256 caracteres |
| `plugins`        | Lista de rutas relativas a los plugins de la colección | Al menos una ruta     |

### Campos del manifiesto

| Campo            | Descripción                                                     | Requisito                                                     |
| :--------------- | :-------------------------------------------------------------- | :------------------------------------------------------------ |
| `schema_version` | Versión del formato del manifiesto del plugin                   | Debe ser `"1"`                                                |
| `kind`           | Tipo de plugin                                                  | Debe ser `content_plugin`                                     |
| `id`             | Identificador alfanumérico único con guiones                    | Cadena en minúsculas; por ejemplo, `plugin-engineering-tools` |
| `name`           | Título que aparece en los menús                                 | De 1 a 256 caracteres                                         |
| `version`        | Cadena de versión semántica                                     | Por ejemplo, `"1.0.0"`                                        |
| `description`    | Resumen de lo que aporta el plugin                              | De 1 a 4096 caracteres                                        |
| `skills`         | Directorio relativo que contiene los directorios de habilidades | Opcional si se incluyen subagentes                            |
| `subagents`      | Directorio relativo con definiciones de subagentes en `.md`     | Opcional si se incluyen habilidades                           |

## Fuentes automáticas y prioridad

Si hay varias habilidades con el mismo nombre, Harness UI aplica este orden de prioridad:

1. Rutas explícitas de `capabilities.skills.configuration.roots` (máxima prioridad).
2. Directorios de trabajo del Proyecto: `<project-root>/.agents/skills/`.
3. Content Plugins instalados, en orden de registro.
4. Habilidades globales del usuario: `~/.agents/skills/`.
5. Habilidades de configuración incluidas en el sistema (mínima prioridad).

Este orden permite que las instrucciones del repositorio prevalezcan sobre las del usuario o del sistema cuando trabajas en un Proyecto.

## Raíces explícitas de habilidades

Para montar un directorio de habilidades fuera de las ubicaciones habituales, indica su ruta absoluta en la configuración de la capacidad en el Agente:

```yaml
capabilities:
  - capability: skills
    configuration:
      roots:
        - /shared/enterprise/team-skills
```

Harness UI indexa el directorio en tiempo de ejecución e incorpora sus habilidades al catálogo.

## Habilidad de configuración incluida

Harness UI incluye `harness-ui-configuration`, una habilidad que proporciona al Agente documentación e índices de configuración sin necesidad de acceder a la web.

Si el Agente necesita consultar cómo configurar un proveedor de modelos, editar parámetros YAML o ajustar políticas de ejecución, escribe `$harness-ui-configuration` para que consulte las instrucciones de la versión instalada.

## Montajes de archivos de usuario y de plugins

Si las habilidades están activadas, Harness UI expone `~/.agents/skills` al Agente mediante un montaje dedicado de solo lectura. Así puede leer las instrucciones sin obtener acceso general a tu directorio personal. Los Content Plugins instalados también usan montajes aislados de solo lectura.

## Resolver problemas de detección

Si no aparece una habilidad personalizada en el menú de autocompletado:

1. **Verifica la capacidad:** Comprueba que `capability: skills` está declarado en el YAML del Agente activo.
2. **Valida el YAML:** Ejecuta `a13n-harness-ui config validate` para detectar errores de sintaxis.
3. **Comprueba la estructura:** El archivo debe llamarse `SKILL.md`, respetando las mayúsculas, y estar en un directorio con nombre (por ejemplo, `my-skill/SKILL.md`).
4. **Revisa la prioridad:** Si se selecciona otra habilidad con el mismo nombre, consulta el orden anterior para comprobar qué directorio tiene prioridad.
