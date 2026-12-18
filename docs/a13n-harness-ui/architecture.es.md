---
title: 'Arquitectura interna: motor de la aplicación, almacenamiento híbrido y colaboración'
sidebarTitle: Arquitectura interna
description: Conoce el núcleo local de HarnessUiApp, sus cinco niveles de almacenamiento en YAML, SQLite y objetos direccionados por contenido, la protección de bloqueos WAL en POSIX y los borradores compartidos con CRDT.
---

`a13n-harness-ui` usa un único motor local para ofrecer simultáneamente la interfaz de terminal (TUI), la WebUI en el navegador, el adaptador ACP por stdio, la API HTTP, el MCP de administración, el Bot y el coordinador (Coordinator). El motor no requiere PostgreSQL, Redis ni daemons de workers en segundo plano. Para configurar o integrar Harness UI, consulta la [referencia de configuración](configuration.md) y la [guía de integración de la aplicación Python](embedding.md).

## Un núcleo `HarnessUiApp` para todas las interfaces

Todas las interfaces interactivas y de automatización llaman a la misma interfaz asíncrona de `HarnessUiApp` dentro del proceso:

```mermaid
flowchart TB
    subgraph Surfaces["Interfaces interactivas y programáticas"]
        TUI["Interfaz de terminal (TUI)"]
        WebUI["WebUI en el navegador (HTTP + WS)"]
        ACP["ACP (stdio)"]
        MgmtMCP["MCP de administración (/api/automation/mcp)"]
        Bot["Bot y conectores"]
    end

    App["HarnessUiApp (coordinador local al proceso)"]

    subgraph Storage["Cinco niveles de almacenamiento local"]
        YAML["1. Configuración deseada en YAML y Markdown<br/>(models/, agents/, mcp/, subagents/)"]
        Plugins["2. Content Plugins en el directorio de datos<br/>(paquetes de Skills y agentes respaldados por Git)"]
        SQLite["3. Referencias vigentes en SQLite con WAL<br/>(hilos, selecciones, borradores, bandeja de entrada, OAuth)"]
        Objects["4. Objetos inmutables direccionados por contenido<br/>(generaciones, composiciones de Ejecución, HarnessState)"]
        Memory["5. Memoria del proceso<br/>(RootRunReceipt, tareas activas, PTY, presencia)"]
    end

    Surfaces --> App
    App --> YAML & Plugins & SQLite & Objects & Memory

    class TUI,WebUI,ACP,MgmtMCP,Bot app
    class App a13n
    class YAML,Plugins,SQLite,Objects,Memory store
```

A diferencia de [Service](../a13n-service/architecture.md), Harness UI prescinde deliberadamente de los arrendamientos distribuidos para workers, las comprobaciones de PID y la toma de control de tareas por otros procesos. Los procesos de la TUI y la WebUI pueden compartir con seguridad un mismo directorio de datos: las referencias vigentes y modificables se actualizan con comprobaciones optimistas de versión o referencia esperada en transacciones breves de SQLite en modo WAL. Los manejadores `RootRunReceipt` activos pertenecen exclusivamente al proceso que ejecuta el trabajo.

## Almacenamiento híbrido de cinco niveles e instantáneas de generación

Separar los archivos con la configuración deseada, los punteros modificables y las instantáneas inmutables evita dos problemas habituales en un entorno de trabajo local: alterar una Ejecución en curso al editar la configuración y perder el último estado válido de una conversación cuando falla o se cancela un turno.

| Nivel y ubicación                                    | Qué contiene                                                                                                                                                                                      | Regla de concurrencia y persistencia                                                                                                                                           |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **1. Configuración deseada (`~/.a13n-harness-ui/`)** | `a13n-harness-ui.yaml`, `models/`, `agents/`, `projects/`, `devices/`, `mcp/`, `subagents/*.md`                                                                                                   | Tras validar la configuración se crea una **generación aceptada** e inmutable. Si una edición de YAML no es válida, sigue activa la generación anterior.                       |
| **2. Content Plugins (`<data>/plugins/`)**           | Árboles de plugins clonados o locales (`SKILL.md`, subagentes en Markdown, declaraciones MCP)                                                                                                     | Se indexan en la generación aceptada sin modificar el YAML creado por el usuario.                                                                                              |
| **3. SQLite con WAL (`<data>/metadata.db`)**         | Metadatos modificables de los Hilos y referencias persistentes a su configuración, `last_execution`, `webui_draft`, `inbox_item`, `coordinator`, autorizaciones OAuth de MCP y claves de Web Push | Transacciones WAL breves y no bloqueantes, fuera de las llamadas al modelo, las operaciones de E/S de herramientas y las transmisiones.                                        |
| **4. Objetos inmutables (`<data>/objects/`)**        | Generaciones de configuración normalizadas, **composiciones resueltas** por Ejecución y puntos de control de `HarnessState` para la raíz y sus subagentes                                         | Los objetos son inmutables y se direccionan por contenido. Las referencias vigentes de SQLite avanzan de forma atómica solo después de escribir en disco los bytes del objeto. |
| **5. Credenciales y memoria**                        | Claves de API locales con permisos `0600`, almacenes de suscripciones compartidos con las CLI (`~/.codex`, `~/.copilot`) y `RootRunReceipt` activos                                               | Los secretos permanecen en los archivos de credenciales y en la memoria de cada Ejecución, separados de `HarnessState` y de las transcripciones.                               |

### Protección de los bloqueos consultivos de SQLite WAL en POSIX

En sistemas POSIX, abrir *y cerrar* un descriptor de archivo, incluso en modo de solo lectura, sobre una base de datos SQLite activa o sobre sus archivos auxiliares `-wal`, `-shm` o `-journal` libera los bloqueos consultivos `fcntl` del proceso. Esto permite que escrituras concurrentes corrompan esos archivos auxiliares o los desvinculen mientras están en uso. Antes de ejecutar las migraciones, `HarnessUiApp` registra las rutas exactas de la base de datos y de sus archivos auxiliares, incluidos los enlaces simbólicos y duros, en un mecanismo nativo de protección de lectura local al proceso. Lo consultan las herramientas de archivos de Direct Local, las vistas previas de archivos del Host, los lectores del portapapeles y de archivos adjuntos, y las operaciones que bifurcan Hilos.

## Referencias persistentes del Hilo y composiciones inmutables de Ejecución

Cada Hilo tiene una referencia modificable `thread_configuration` que reúne el Agente seleccionado, el Modelo que sustituye al predeterminado, el perfil de entorno, las vinculaciones con dispositivos y los servidores MCP. Cuando `submit_thread()` admite una Ejecución:

1. La aplicación resuelve las selecciones vigentes del Hilo con la **generación de configuración aceptada** y escribe un objeto de **composición inmutable de la Ejecución** con el prompt exacto, la ruta del Modelo, las capacidades, el conjunto de servidores MCP y las raíces del espacio de trabajo.
2. `last_execution` registra en SQLite el intento admitido antes de que comiencen las operaciones del modelo.
3. Si editas `agents/*.yaml` o cambias de Modelo con `/model` mientras la Ejecución transmite resultados, esta termina con la composición que ya capturó. Los cambios se aplican a la siguiente Ejecución.
4. Si una Ejecución falla o se cancela, `last_execution` registra el error final para que puedas consultarlo en la interfaz. El **puntero de continuación seleccionado** del Hilo conserva el último punto de control válido, incluido el estado parcial exportado de forma segura si está disponible.
5. El punto de control conserva los cambios observados en los archivos dentro de los metadatos que devuelve la herramienta (`a13n.harness-ui.applied_edit`, con instantáneas exactas `before` y `after`). Así, los visores de diffs muestran el cambio histórico exacto aunque luego se modifique el espacio de trabajo.

Las migraciones de SQLite solo avanzan. Esto permite que varios procesos de TUI y WebUI abiertos con distintas versiones menores del paquete compartan la misma base de datos sin bloqueos para revertir el esquema.

## Segmentos de subagentes, supervisión persistente del shell y sincronización en vivo

- **Segmentos delegados:** los subagentes asíncronos (`SubagentOperator`) se ejecutan como Hilos hijos independientes, correlacionados mediante `execution_id` y un índice de segmento creciente. Cada `delegate` o `resume_subagent` abre un nuevo segmento inmutable. Si falla un segmento posterior, se conserva la última respuesta final completada para la paginación en la interfaz.
- **Topología del coordinador:** convertir en coordinador un Hilo vinculado a un Proyecto inserta una fila `coordinator` (`auto_followup`) y relaciones de pertenencia `coordinator_worker` en una sola transacción atómica de escritura en SQLite. Las tablas de historial del Hilo se mantienen sin duplicar.
- **Recuperación de comandos del shell tras reiniciar:** cuando `tools.execution.mode: auto` (o el shell en segundo plano) desacopla un comando de larga duración, SQLite guarda el registro congelado de la ejecución y los identificadores exactos de la Session de Envd y del proceso. Si `HarnessUiApp` se reinicia mientras el daemon externo `a13n-envd` y la Session siguen activos, la nueva instancia vuelve a supervisar el comando y recoge su resultado cuando termina, sin volver a ejecutarlo. Las llamadas a Python dentro del proceso, sin un daemon externo, se marcan como `lost`.
- **`watch_thread` sin condiciones de carrera y borradores con CRDT:** al entrar en `app.watch_thread()`, se registra el suscriptor en memoria **antes** de leer la instantánea de SQLite y del punto de control. Así no se pierde ningún evento de transición entre la vista inicial y la transmisión en vivo. `LiveCursor` y `SummaryCursor` incluyen una época de proceso que obliga a volver a consultar el estado cuando se reinicia el servidor. Los borradores del cuadro de redacción del navegador se sincronizan por separado mediante una fila CRDT de Yjs en `webui_draft`, con un límite de `<= 512 KiB`. Así se conservan, incluso al recargar la página, el texto que se redacta en colaboración y los archivos adjuntos pendientes hasta que alguien selecciona **Send**.
