---
title: Habilidades
description: Importa paquetes reutilizables con SKILL.md desde archivos comprimidos o repositorios de GitHub, fija sus versiones en los agentes de Service y elige cómo publicarlas.
---

Una habilidad proporciona a un agente instrucciones reutilizables y archivos de apoyo. El agente ve una entrada breve en el catálogo y lee el `SKILL.md` correspondiente cuando lo necesita. Esta página muestra cómo pasar de un archivo local de notas de versión a una ejecución del agente.

Necesitas el permiso `write` en el espacio de trabajo para importar una habilidad y un [entorno principal](environments.md) para cargar una habilidad importada. Configura por separado las [herramientas](tools.md) que requiere el flujo de trabajo. Consulta [Habilidades de Harness](../a13n-harness/skills.md) para ver cómo funcionan el catálogo y la lectura bajo demanda.

## Habilidades integradas

Para enseñar a un agente a operar Service, selecciona **platform-operations** en su sección **Habilidades** y guarda una revisión. Este es el fragmento de configuración del agente:

```json
{"builtin_skills": ["platform-operations"]}
```

Activa también las [herramientas de plataforma](tools.md#platform-tools) pertinentes: la habilidad proporciona las instrucciones del procedimiento y los conjuntos de herramientas otorgan permisos de ejecución.

`GET /api/v1/builtin-skills` enumera las habilidades incluidas en la versión. En Console, abre una para explorar `SKILL.md`, las referencias y el catálogo del despliegue, previsualizar el código fuente o descargar su ZIP. Las habilidades integradas se actualizan con el despliegue y carecen de ID de espacio de trabajo e historial de revisiones propio. El paquete de plataforma incluye `schemas/agent-config.json` e `instance/catalog.json`.

Todos los agentes, incluidas las copias personalizadas y los agentes secundarios dinámicos, leen las habilidades integradas seleccionadas desde montajes de solo lectura del host en `/platform-skills` y `/platform-instance`, mediante herramientas de archivos autorizadas y sin necesidad de un entorno principal. Las habilidades importadas del espacio de trabajo se sincronizan con el entorno principal mediante `skill_sync`. Cada habilidad seleccionada, integrada o importada, debe declarar un nombre distinto.

## Formato del paquete

Crea un directorio para el paquete y guarda este archivo como `SKILL.md`:

```markdown title="SKILL.md"
---
name: release-notes
description: Write release notes from a supplied list of merged pull requests.
---

# Release notes

1. Read the supplied pull-request titles and descriptions.
2. Group changes under Features, Fixes, and Maintenance; omit empty groups.
3. Write one concise bullet per change and include its supplied PR number.
4. Ask for missing source details instead of inventing changes or PR numbers.
```

Desde ese directorio, usa Python 3 para crear el ZIP:

```sh
python -m zipfile -c release-notes.zip SKILL.md
```

Puedes incluir archivos de apoyo y referenciarlos desde `SKILL.md` mediante rutas relativas. Coloca `SKILL.md` en la raíz del archivo comprimido o dentro de su único directorio de nivel superior. El documento debe estar en UTF-8 e incluir metadatos YAML iniciales con `name` y `description`.

El nombre declarado identifica la habilidad ante el modelo y se usa como componente de la ruta del directorio. Usa un nombre portable como `release-notes`: hasta 255 bytes en UTF-8, sin separadores, `.` o `..`, nombres de dispositivo reservados ni caracteres reservados en nombres de archivo.

| Límite del paquete    | Máximo     |
| --------------------- | ---------- |
| Número de archivos    | 1000       |
| Un archivo            | 8 MiB      |
| Paquete descomprimido | 32 MiB     |
| `SKILL.md`            | 256 KiB    |
| Ruta relativa         | 1024 bytes |

Los archivos del paquete deben usar rutas relativas y estar almacenados sin compresión o con Deflate. Se rechazan los enlaces y las entradas cifradas. El endpoint de carga tiene su propio límite de tamaño: `objects.upload_bytes`, 8 MiB por defecto.

## Agregar una habilidad

1. En Console, abre **Habilidades → Importar habilidad** y selecciona `release-notes.zip`. También puedes importar un directorio de un repositorio público de GitHub.
2. Abre el agente, selecciona la habilidad importada y guarda una revisión. Al guardar, se fija la revisión exacta de la habilidad.
3. Inicia una conversación con un [entorno principal](environments.md). Proporciona algunas descripciones de PR ya integradas y pide al agente que use `release-notes`.
4. Inspecciona la ejecución: el agente debería leer `SKILL.md` y redactar las notas de versión agrupadas a partir de la información que proporcionaste.

Para integrar por HTTP, primero [carga el ZIP](files-and-webhooks.md#uploads) y guarda el `upload_id` devuelto. Envía este cuerpo a `POST /api/v1/skills` y reemplaza `upl_...` por ese ID:

```json
{"source": {"kind": "upload", "upload_id": "upl_..."}}
```

También puedes usar este cuerpo con tu repositorio público, referencia y directorio:

```json
{"source": {"kind": "github", "repository": "owner/repo", "ref": "main", "path": "skills/release-notes"}}
```

Service lee GitHub de forma anónima y registra el commit resuelto. Omite `ref` para usar la rama predeterminada o `path` para usar la raíz del repositorio. Si indicas `commit`, debe coincidir exactamente con el commit resuelto; de lo contrario, se devuelve `409 conflict` con el motivo `commit_mismatch`. Cada solicitud a GitHub está sujeta a `control.import_timeout`.

Para comprobar el origen antes de crear la habilidad, envía el mismo cuerpo a `POST /api/v1/skills/validate`. Devuelve el manifiesto validado (nombre, descripción, archivos, tamaños, huella y origen resuelto) sin almacenar el paquete. La validación en GitHub también consume el presupuesto de carga del solicitante.

Conserva el `id` (`sk_...`) de la habilidad creada para las URL y la configuración del agente. El nombre y la descripción del recurso se toman inicialmente de los metadatos del paquete y se pueden personalizar para su visualización. El nombre que ve el modelo siempre procede del `SKILL.md` fijado; cambiar el nombre visible no modifica el del catálogo del modelo.

## Revisiones

Para actualizar el flujo de trabajo:

1. Edita el paquete e impórtalo con `POST /api/v1/skills/{skill_id}/revisions`, enviando `{source, note?, make_default?}` y el `If-Match` actual de la habilidad.
2. Mantén `make_default: true` (valor predeterminado) para que las nuevas selecciones usen esa revisión, o indica `false` para prepararla sin cambiar la revisión predeterminada.
3. Guarda una nueva revisión del agente con la revisión de la habilidad que quieras usar. Las revisiones anteriores del agente conservan las versiones fijadas.
4. Ejecuta la misma tarea breve e inspecciona las nuevas instrucciones y el resultado.

Para seleccionar la revisión, añade `{"skill_id": "sk_...", "revision_id": "rev_..."}` a `skills` en la configuración del agente. Omite `revision_id` para fijar la revisión predeterminada en el momento de guardar. Si el paquete coincide con el predeterminado, la API devuelve esa misma revisión con `201` y no crea otra, sea cual sea el valor de `make_default`.

| Tarea                                                    | API                                                                                        |
| -------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| Enumerar revisiones, de la más reciente a la más antigua | `GET /api/v1/skills/{skill_id}/revisions`                                                  |
| Cambiar la revisión predeterminada                       | `POST /api/v1/skills/{skill_id}/revisions/{revision_id}/set-default`                       |
| Descargar el ZIP                                         | `GET /api/v1/skills/{skill_id}/revisions/{revision_id}/content`                            |
| Leer un archivo del paquete                              | `GET /api/v1/skills/{skill_id}/revisions/{revision_id}/files/{path}`                       |
| Editar el nombre visible, la descripción o las etiquetas | `PATCH /api/v1/skills/{skill_id}`                                                          |
| Buscar agentes que tienen fijada la habilidad            | `GET /api/v1/agents?skill_id=sk_...`; agrega `skill_revision_id` para filtrar por revisión |

Las listas de habilidades admiten los filtros `label`, `q`, `archived` y `source`; `source` describe la revisión predeterminada. Archiva una habilidad para que no pueda seleccionarse en revisiones nuevas del agente. Las selecciones ya fijadas siguen funcionando; al desarchivarla, podrás volver a editarla y seleccionarla. Distintas habilidades del espacio de trabajo pueden declarar el mismo nombre, pero las revisiones seleccionadas por un mismo agente deben declarar nombres distintos.

## Configurar la visibilidad del catálogo y la revisión

Si un agente usa muchas habilidades especializadas, puedes omitir del prompt inicial las asociadas a herramientas o a la CLI y abrir un punto de control de revisión cuando se produzca una llamada que coincida con sus reglas.

### Configurar en Console

Abre la sección **Habilidades** de un agente para gestionar la política general y los disparadores de cada habilidad sin escribir los ID de herramienta manualmente:

1. Expande **Visibilidad en el prompt y revisión** para elegir qué muestra el catálogo (`Follow each skill`, `Show all skills`, `Hide triggered skills` o `Hide all skills`) y cómo se presenta la revisión (`Pause and link SKILL.md`, `Pause and inline short SKILL.md` con un tamaño máximo, u `Off`).
2. Haz clic en **Configurar** en la fila de una habilidad integrada o del espacio de trabajo para modificar su visibilidad en el prompt y las reglas de activación (`Use skill defaults`, `Disable triggers`, `Add to skill defaults` o `Replace skill defaults`).
3. Agrega reglas por **Herramienta** (herramienta, conjunto de herramientas, conexión o grupo proxy configurado en **Grupos de búsqueda de herramientas**), **Comando** (ejecutable y, opcionalmente, subcomandos literales) o **Ruta de archivo** (`docs/**`).

### Asociar habilidades con binarios de CLI y conexiones MCP

[Agrega `expose-in-instructions` y `triggers` a `SKILL.md`](../a13n-harness/skills.md#show-skills-on-demand) para definir valores predeterminados portables, como comandos de CLI (`- shell: [site-cli, publish]`, `- shell: [site-cli, build]`) o rutas de repositorio (`- path: docs/**`). Al importar la habilidad, Service guarda esos valores en el manifiesto inmutable de la revisión.

En Service, las conexiones MCP adjuntas identifican sus herramientas por el `connection_id` del espacio de trabajo (`mcp/<connection_id>/*` para servidores MCP, `tool/<connection_id>/*` para conectores). Esos identificadores son independientes de los prefijos visibles y del modo proxy de búsqueda de herramientas. Mantén los paquetes `SKILL.md` compartidos independientes de las conexiones y, luego, vincula la conexión del espacio de trabajo a la entrada de `skills` del agente con `trigger_override`:

```json
{
  "connection_tools": [
    {"connection_id": "conn_01JLINEAR"}
  ],
  "skill_policy": {
    "instruction_catalog": "untriggered",
    "gate_mode": "reject_and_inline",
    "max_inline_bytes": 12000
  },
  "skills": [
    {
      "skill_id": "sk_01JRELEASE",
      "expose_in_instructions": false,
      "trigger_override": {
        "mode": "append",
        "rules": [
          {"kind": "tool", "tool_id": "mcp/conn_01JLINEAR/*"}
        ]
      }
    }
  ]
}
```

Con `"mode": "append"`, el agente conserva los disparadores de CLI y de ruta declarados en el paquete y añade la conexión MCP de Linear del espacio de trabajo. Usa `"inherit"` para aplicar los valores del paquete, `"none"` para desactivar los disparadores en este agente o `"replace"` para proporcionar una lista explícita de reglas.

Para abarcar varias herramientas relacionadas en una sola regla, define un grupo proxy personalizado de búsqueda de herramientas y usa `{"kind": "tool_group", "group": "site-release"}`. Si reutilizas el mismo nombre de grupo en varias instalaciones, añade `- tool_group: site-release` junto a las reglas `shell` del paquete. Un grupo acotado suele activar una o dos habilidades por llamada; una única coincidencia breve puede insertarse directamente sin otra lectura. Vincular decenas de habilidades al mismo grupo añade rondas de revisión y puede superar el límite de archivos que se pueden leer en el punto de control.

Cada habilidad admite hasta 128 disparadores efectivos. Ajusta la revisión con `skill_policy.max_blocks_per_skill` (4 por defecto) o `skill_policy.max_skills_per_checkpoint` (8 por defecto); ambos aceptan enteros del 1 al 32. Para las habilidades integradas, coloca `expose_in_instructions` y `trigger_override` bajo `skill_policy.builtin_overrides` con el nombre de la habilidad seleccionada como clave. Una ejecución individual puede reemplazar `skill_policy` con `options.overrides`. Antes de la aprobación y la ejecución de la herramienta, los puntos de control devuelven `skill_review_required` con `executed: false`. Así, el agente puede consultar las instrucciones y decidir si repite o ajusta la llamada.

## Sincronización en tiempo de ejecución

<span id="shared-directories"></span> <span id="isolated-packages"></span> <span id="override-one-run"></span> <span id="publication-and-cleanup"></span>

Por defecto, Service admite hasta 2048 habilidades por agente, entre las del espacio de trabajo y las integradas. Define `A13N_CONTROL__MAX_AGENT_SKILLS` para aumentar ese límite hasta 10 000. Usa `instruction_catalog: "untriggered"` o `"none"` para reducir el prompt inicial.

Si el catálogo es grande y estable, incorpora los paquetes a la imagen del entorno principal o monta un volumen preparado en la raíz compartida de habilidades. Establece `skill_sync` en `{"mode": "shared", "overwrite": false, "cleanup": false}` para que Service compruebe los directorios por lotes y solo descargue los paquetes de las habilidades que falten. Usa un volumen persistente con `{"mode": "isolated"}` cuando los agentes necesiten usar revisiones exactas en paralelo; una caché precargada reutiliza los paquetes seleccionados. Consulta [Publicación de habilidades](skill-publication.md) para ver las rutas y los ajustes de caché.

Service arma el catálogo de la conversación raíz a partir de los manifiestos de revisión antes de la inferencia. `environment_preparation: "warmup"` permite iniciar la instancia del entorno al mismo tiempo que la inferencia del modelo. La primera operación que depende del entorno abre la conexión y espera a que se publiquen las habilidades. Incorporar previamente los paquetes a la imagen o precargar la caché reduce el costo del primer uso.
