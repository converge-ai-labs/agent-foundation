---
title: Entornos de ejecución
sidebarTitle: Panorama general
description: Entornos de ejecución y sandboxes con una API común para agentes de IA. Lee archivos, ejecuta comandos de shell y automatiza el escritorio en rutas locales, contenedores y sandboxes en la nube.
---

Los **entornos de ejecución** ofrecen una interfaz portable para trabajar con sistemas de archivos, procesos del sistema operativo y aplicaciones gráficas de escritorio. Tu aplicación o agente usa la misma API en un directorio local, un contenedor de Docker o una microVM en la nube.

Los entornos de ejecución se incluyen en `a13n-harness` y también se pueden usar directamente como biblioteca independiente de Python, sin un LLM.

## Por dónde empezar

Sigue el [inicio rápido de entornos](getting-started.md) para abrir un espacio de trabajo, escribir y leer un archivo y liberar los recursos al terminar. Después, consulta la guía que corresponda a tu tarea:

| Tarea                                                             | Guía                                                                               |
| :---------------------------------------------------------------- | :--------------------------------------------------------------------------------- |
| **Elegir un destino de ejecución**                                | [Elegir un backend](#choose-a-backend) (local, Docker, E2B o sandboxes en la nube) |
| **Configurar las credenciales y opciones de ejecución**           | [Configuración de proveedores](configuration.md)                                   |
| **Ejecutar comandos e inspeccionar flujos de datos**              | [Comandos y procesos](commands.md)                                                 |
| **Inspeccionar archivos, hacer búsquedas y limitar las lecturas** | [Operaciones](operations.md)                                                       |
| **Gestionar el ciclo de vida del destino y reconectarse**         | [Ciclo de vida y estado](lifecycle.md)                                             |
| **Conectarse a un daemon existente mediante EIP**                 | [Envd remoto](remote-envd.md)                                                      |
| **Dar acceso a los agentes a través de herramientas**             | [Integración con Harness](../a13n-harness/environments.md)                         |

## Elegir un backend

Hay dos modalidades de ejecución:

- **Ejecución nativa:** Usa las API de archivos y shell propias del backend (`direct_local`, `docker`, `e2b`, `vercel`, `sprites`, `boxd`, `kosa8`).
- **Ejecución con Envd:** Se conecta a `a13n-envd` mediante Environment Interaction Protocol (EIP) para ofrecer aislamiento mediante un sandbox del sistema operativo, control del tráfico saliente, Computer Use (control de escritorio) y telemetría en tiempo real.

| Proveedor        | Tipo de ejecución | Mecanismo del backend                                                            |
| ---------------- | ----------------- | -------------------------------------------------------------------------------- |
| `direct_local`   | Nativa            | Accede a una ruta local existente con la identidad del proceso anfitrión         |
| `local_envd`     | Envd              | Se conecta por stdio a un daemon nativo de `a13n-envd` iniciado por el anfitrión |
| `docker`         | Nativa / Envd     | Ejecuta en un contenedor de Docker gestionado                                    |
| `e2b`            | Nativa / Envd     | Ejecuta en un sandbox aislado de E2B en la nube                                  |
| `daytona`        | Envd              | Ejecuta en un sandbox de Daytona en la nube                                      |
| `modal`          | Envd              | Ejecuta en un sandbox sin servidor de Modal                                      |
| `vercel`         | Nativa / Envd     | Ejecuta en un Vercel Sandbox                                                     |
| `sprites`        | Nativa / Envd     | Ejecuta en un Sprite de Fly.io                                                   |
| `boxd`           | Nativa            | Ejecuta en una máquina virtual aislada de boxd                                   |
| `kosa8`          | Nativa            | Ejecuta en un sandbox con una microVM de kosa8                                   |
| `http_envd`      | Envd              | Se conecta a un daemon Envd remoto existente mediante HTTP(S)                    |
| `websocket_envd` | Envd              | Se conecta a un daemon Envd mediante un túnel WebSocket inverso                  |

## Gestión, conexión y ejecución

```mermaid
flowchart TB
    Host["El anfitrión prepara el destino (ruta local, contenedor o VM en la nube)"] --> Connector["Crear un EnvironmentConnector"]
    Connector --> Exec["Abrir la ejecución con connector.open()"]
    Exec --> Ops["Operar con archivos, shell y escritorio"]
    Ops --> Close["Cerrar la ejecución"]
    Close --> Target["El destino se conserva para reutilizarlo"]

    class Host app
    class Connector,Exec,Ops,Close a13n
    class Target store
```

1. **Prepara el destino:** El anfitrión crea un directorio, un contenedor o un sandbox en la nube, o selecciona un dispositivo registrado.
2. **Crea un conector:** `EnvironmentConnector` describe un destino fijo sin realizar operaciones de E/S de red.
3. **Abre una ejecución:** `await connector.open()` devuelve una referencia a un `EnvironmentExecution` activo. Al cerrarlo, se liberan los recursos de la ejecución y se conserva el destino.

## Usar con Harness

Proporciona un `EnvironmentSource` cuyo método `ensure_ready()` devuelva un `EnvironmentConnector` (consulta [Proporcionar una fuente](../a13n-harness/environments.md#supply-a-source)). Si necesitas restringir las rutas, usa `EnvironmentMount`. Añade `DynamicEnvironmentCapability` a `HarnessBuilder`:

```python
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration

executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=model,
    capabilities=(
        DynamicEnvironmentCapability(
            DynamicEnvironmentConfiguration(files_enabled=True, shell_enabled=True)
        ),
    ),
)
# Pass environment=source when calling await executable.run("...", environment=source)
```

## Usar Envd local

Crea un `LocalEnvdProviderRuntime` gestionado por el anfitrión para ejecutar cargas de trabajo locales con aislamiento nativo del sistema operativo, control del tráfico saliente o Computer Use (consulta [Proveedores y entorno de ejecución](providers.md#local-envd-runtime)):

```python
from a13n_harness.providers.environment.local_envd.runtime import (
    LocalEnvdProviderRuntime,
    TemporaryLocalEnvdRuntimeAllocator,
    resolve_a13n_envd_executable,
)

runtime = LocalEnvdProviderRuntime(
    executable=resolve_a13n_envd_executable(),
    allocate_private_runtime=TemporaryLocalEnvdRuntimeAllocator(),
)
```

## Conservar destinos y gestionar su estado

Tras crear o iniciar el destino, guarda el `EnvironmentState` que devuelve el proveedor bajo el control de concurrencia del anfitrión. En ejecuciones posteriores, vuelve a crear los conectores a partir de ese estado. Cuando termine la sesión, detén o destruye el destino de forma explícita. Consulta [Entornos de Service](../a13n-service/environments.md) para conocer las plantillas gestionadas y la orquestación del ciclo de vida.
