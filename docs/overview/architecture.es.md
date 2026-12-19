---
title: Arquitectura de la plataforma y límites de responsabilidad
sidebarTitle: Arquitectura en detalle
description: Explora cómo se organizan Harness, Stream Protocol, los entornos, Envd, Harness UI y Service, qué componente controla el estado persistente y cómo se recuperan de fallos en distintas capas.
---

Las guías de uso explican cómo configurar y ejecutar agentes. Aquí veremos cómo se componen los componentes de Agent Foundation, por qué cada dato persistente tiene un solo almacén como fuente de verdad y cómo siete capas de recuperación resuelven fallos transitorios, desbordamientos de contexto y caídas de workers sin comprometer la consistencia del estado ni repetir efectos secundarios de forma insegura.

## Capas de componentes con dependencias unidireccionales

Los espacios de trabajo interactivos y los entornos de ejecución distribuidos de Agent Foundation integran el mismo motor de ejecución (`a13n-harness`). Las dependencias apuntan siempre hacia las capas inferiores. `a13n-harness` funciona con independencia de `a13n-harness-ui` y `a13n-service`, sin conexiones a bases de datos ni requisitos sobre la topología del despliegue:

```mermaid
flowchart TB
    subgraph Hosts["Alojamiento y productos"]
        Service["Service (control + worker)<br/>RBAC multiinquilino, bandeja de entrada, concesiones, S3/PG"]
        HUI["Harness UI (HarnessUiApp)<br/>YAML local, SQLite WAL, TUI y WebUI"]
        CustomHost["Aplicación Python personalizada"]
    end

    subgraph Core["Motor de agentes dentro del proceso"]
        Harness["Harness (ExecutableAgent)<br/>AgentDefinition, RunBindings, AgentContext, HarnessState"]
        Protocol["Stream Protocol<br/>Conversión de HarnessEvent a AG-UI y reproducción"]
        EnvExec["Ejecución en entornos<br/>EnvironmentConnector y EnvironmentExecution"]
    end

    subgraph Sandbox["Backends de ejecución y protocolo de comunicación"]
        Native["Adaptadores nativos<br/>Direct Local, Docker exec, SDK en la nube"]
        EIP["a13n-envd-client (EIP 1.0)<br/>ControlFrame JSON-RPC y DataFrame binario"]
        Envd["a13n-envd (daemon en Rust)<br/>Espacios de nombres, Seatbelt, MXC, microVM y control de tráfico saliente"]
    end

    Service & HUI & CustomHost --> Harness
    Service & HUI --> Protocol
    Harness --> EnvExec
    EnvExec --> Native & EIP
    EIP --> Envd

    class Service,HUI,Harness,Protocol,EnvExec,EIP,Envd a13n
    class CustomHost app
    class Native ext
```

| Capa                            | Componente                                                                  | Contrato básico                                                                                                                                                                                            |
| ------------------------------- | --------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Bucle de ejecución**          | [Harness](../a13n-harness/architecture.md)                                  | Ejecuta en memoria: recibe un `AgentDefinition` inmutable, un `RunBindings` nuevo y, opcionalmente, un `HarnessState`. Devuelve un único resultado final.                                                  |
| **Formato de eventos**          | [Stream Protocol](../a13n-stream-protocol/index.md)                         | Convierte elementos `HarnessEvent` en tramas AG-UI estandarizadas (`TEXT_MESSAGE_*`, `TOOL_CALL_*`, `STATE_SNAPSHOT`) sin mantener estado propio.                                                          |
| **Ejecución en sandboxes**      | [Entornos](../environments/index.md) y [Envd](../a13n-envd/architecture.md) | Separa el **ciclo de vida del destino** (crear o detener máquinas virtuales o contenedores) de **cada ejecución** (`connector.open()` sobre Native o EIP).                                                 |
| **Aplicación anfitriona local** | [Harness UI](../a13n-harness-ui/architecture.md)                            | Espacio de trabajo local con un único propietario. Combina YAML y Markdown editables, referencias al estado actual en SQLite WAL y puntos de control identificados por su contenido.                       |
| **Plataforma gestionada**       | [Service](../a13n-service/architecture.md)                                  | Entorno de ejecución distribuido y multiinquilino. Separa las API sin estado de `control` de los intentos de los procesos `worker`, que se ejecutan bajo concesión con respaldo de PostgreSQL, S3 y Redis. |

## Una sola fuente de verdad para cada dato

Para determinar si un turno de ejecución ya terminó, un sistema distribuido de agentes necesita una fuente de verdad que no dependa de lo que indiquen la caché, los flujos de eventos o la telemetría. En Agent Foundation, **cada dato tiene un único responsable**:

```mermaid
flowchart LR
    Accept["1. El anfitrión admite la entrada<br/>(bandeja de entrada o recibo)"] --> Attempt["2. Harness ejecuta el turno<br/>(intentos locales al proceso)"]
    Attempt --> Candidate["3. HarnessState candidato<br/>(salida y estado en memoria)"]
    Candidate --> Commit["4. El anfitrión confirma el punto de control<br/>(puntero en PostgreSQL o referencia en SQLite)"]
    Commit --> Deliver["5. Entrega externa<br/>(bandeja de salida, webhook o cliente)"]
    Attempt -. "Tramas provisionales" .-> Stream["Flujo en directo (Redis o WS)"]
    Attempt -. "Spans y métricas" .-> OTel["OpenTelemetry"]

    class Accept,Commit store
    class Attempt,Candidate a13n
    class Deliver,Stream,OTel ext
```

1. **La admisión y el consumo tienen registros separados.** Registrar un mensaje en `inbox_entries` en Service o emitir un `RootRunReceipt` en Harness UI deja constancia de que el anfitrión lo admitió. El punto de control confirmado registra cuándo el modelo incorporó la entrada al historial de la conversación.
2. **La confirmación del punto de control hace avanzar el historial.** `ExecutableAgent.run()` produce en memoria un `HarnessRunResult` y un `HarnessState` candidatos. La conversación avanza cuando el anfitrión, con autorización vigente para escribir, confirma la referencia al punto de control en el almacén.
3. **Los flujos en directo ofrecen vistas previas de baja latencia.** Los WebSockets del navegador y los flujos SSE de Service respaldados por Redis (`GET /api/v1/sessions/{id}/stream`) aceleran la presentación de resultados. Al reconectarse o si cae un worker, los clientes concilian su estado con el registrado en PostgreSQL o SQLite.
4. **El consumo se contabiliza en registros propios.** Como los spans de OpenTelemetry pueden someterse a muestreo o descartarse si el recolector está saturado, los registros de uso (`usage_records` en Service y `UsageSnapshot` en Harness) guardan los tokens consumidos y los precios vigentes al despachar la ejecución en su propia ruta de almacenamiento.

## Tres ciclos de vida y versiones fijas durante la ejecución

Todos los anfitriones dividen el estado en tres ciclos de vida. Las credenciales y los sockets activos viven en la memoria de cada ejecución. Los cambios simultáneos de configuración no alteran las ejecuciones en curso:

| Ciclo de vida                                | Primitiva de Harness            | En Harness UI                                                                    | En Service                                                                                   |
| -------------------------------------------- | ------------------------------- | -------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| **1. Definición en la fase de construcción** | `AgentDefinition` / `AgentSpec` | Versión aceptada de la configuración YAML e instantánea resuelta de la ejecución | `agent_revisions` y `skill_revisions` numeradas e inmutables                                 |
| **2. Recursos y permisos por ejecución**     | `RunBindings` (`AgentContext`)  | Credenciales, servidores MCP y montajes resueltos para esa ejecución             | `Attempt` bajo concesión del worker y secretos de proveedores y tráfico saliente descifrados |
| **3. Continuación portable**                 | `HarnessState` (bytes JSON)     | Archivo de punto de control inmutable referenciado por SQLite                    | Objeto en S3 comprimido con zstd y referenciado por `runs.checkpoint`                        |

Cuando Service admite una ejecución o Harness UI inicia una operación, **fija** los identificadores de las revisiones resueltas, la política de ejecución y `RunConfiguration` (`allowed_hosts` y extensiones). Los cambios en el prompt de un agente o la rotación del modelo predeterminado se aplican de inmediato a las siguientes ejecuciones. Las que ya están en curso terminan con la instantánea que se fijó al iniciarlas.

## Las siete capas de recuperación ante fallos

Cada fallo se resuelve en la capa más interna responsable de ese límite. Si el estado externo es incierto, se conserva para que pueda inspeccionarse antes de repetir una llamada con efectos secundarios:

| Capa (de la más interna a la más externa)                    | Responsable                         | Fallo que resuelve                                                                                                    | Mecanismo y garantía                                                                                                                                                                                   |
| ------------------------------------------------------------ | ----------------------------------- | --------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **1. Reintento del transporte HTTP**                         | SDK del proveedor / `RetryConfig`   | Reinicios de conexión TCP o códigos HTTP `429`, `502` o `503` antes de confirmar el flujo                             | Espera exponencial entre reintentos en la capa HTTP, antes de ejecutar herramientas.                                                                                                                   |
| **2. Reparación del historial para el proveedor**            | `SelfHealingModel` de Harness       | El proveedor rechaza secuencias de mensajes de herramientas mal formadas o sin su llamada o resultado correspondiente | Normaliza el historial de forma determinista una vez por solicitud para que el proveedor pueda aceptar la continuación.                                                                                |
| **3. Reintento semántico de `ModelAttempt`**                 | Coordinador de ejecución de Harness | Se interrumpe la conexión con el proveedor mientras el modelo genera una respuesta                                    | Reintenta dentro de la misma ejecución de Harness hasta agotar el presupuesto de `ModelRecoveryPolicy`, sin volver a ejecutar las herramientas que ya terminaron.                                      |
| **4. Recuperación por desbordamiento de contexto**           | `ContextRecovery` de Harness        | El proveedor responde `context_length_exceeded`                                                                       | Compacta el historial y reintenta la solicitud. Si `context_recovery_pending` está activo, el anfitrión debe confirmar primero el punto de control.                                                    |
| **5. Conciliación de llamadas a herramientas sin respuesta** | `tool_recovery` de Harness          | El proceso falla con llamadas a herramientas en curso                                                                 | Solo repite las llamadas `idempotency="read_only"`, con permisos verificados de nuevo. Marca como interrumpidas las llamadas con efectos secundarios para que el modelo inspeccione primero el estado. |
| **6. Recuperación de operaciones y sesiones EIP**            | `a13n-envd` y su cliente            | Hay una interrupción breve de red entre el anfitrión y el daemon del sandbox                                          | Los recibos `terminal_evidence` reproducen los resultados finalizados por `operation_id`. `session.attach` incrementa `owner_epoch` para invalidar clientes anteriores.                                |
| **7. Relevo de workers distribuidos**                        | `control` y `worker` de Service     | El pod del worker se queda sin memoria, se interrumpe el nodo o vence la concesión                                    | Asigna un nuevo `Attempt` bajo concesión en otro worker a partir del último `runs.checkpoint` confirmado y de las entradas pendientes de incorporar de la bandeja de entrada.                          |

## Arquitectura de cada componente en detalle

Explora el funcionamiento interno de cada subsistema:

- **[Motor de ejecución de Harness](../a13n-harness/architecture.md):** Preparación diferida de flujos, coordinación de `ModelAttempt`, redirección inmediata frente a ejecuciones de herramientas gestionadas por el anfitrión, estabilidad del prefijo de la caché de prompts y serialización de `HarnessState` sin volver a decodificarlo.
- **[Aplicación y almacenamiento de Harness UI](../a13n-harness-ui/architecture.md):** Cinco capas de persistencia local, bloqueos consultivos POSIX para SQLite WAL, referencias de hilos que conservan su afinidad frente a composiciones de ejecución inmutables y borradores colaborativos basados en CRDT.
- **[Ejecución distribuida de Service](../a13n-service/architecture.md):** Máquina de estados `accept` → `claim` → `execute` → `seal`, publicación de puntos de control en S3 protegida por concesiones, recolección de la bandeja de salida a cargo de su propietario y contabilidad del consumo por incrementos monotónicos.
- **[Envd y el protocolo de comunicación EIP](../a13n-envd/architecture.md):** Dos planos de comunicación con JSON-RPC y tramas de datos binarias, clases de reproducción de operaciones, backends de aislamiento (`bubblewrap`, `Seatbelt`, `MXC` y microVM) e inyección de secretos HTTPS con enrutamiento a cargo del kernel.
