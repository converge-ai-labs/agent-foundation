---
title: 'Arquitectura interna: ejecución distribuida, control por concesiones y datos duraderos'
sidebarTitle: Arquitectura interna
description: Arquitectura de Service, con el ciclo de ejecución, puntos de control en S3 protegidos por concesiones, limpieza mediante outbox, SSE provisional en Redis y medición del uso por incrementos.
---

Esta página explica cómo `a13n-service` escala horizontalmente la ejecución de agentes en varios inquilinos mediante réplicas `control` sin estado y réplicas `worker` que operan con concesiones. Esta arquitectura mantiene un aislamiento estricto entre inquilinos, permite recuperarse de fallos y evita las transacciones largas. Para consultar comandos operativos y ejemplos de uso de la API, consulta [Operar Service](operations.md) y [Agentes, conversaciones y ejecuciones](agents-and-runs.md).

## Máquina de estados de una ejecución en cuatro etapas (`accept` → `claim` → `execute` → `seal`)

Service ejecuta los turnos de los agentes en réplicas `worker` con concesión, fuera de los controladores de solicitudes HTTP. Limita las sesiones y transacciones de PostgreSQL a cuatro transiciones breves y atómicas. La inferencia del LLM, las esperas de herramientas, la carga de objetos y los flujos SSE quedan fuera de las transacciones:

```mermaid
sequenceDiagram
    participant Client as Cliente
    participant Control as réplica control
    participant PG as PostgreSQL (fuente de verdad)
    participant Redis as Redis (avisos y SSE)
    participant Worker as réplica worker
    participant S3 as Almacén de objetos (zstd)

    Client->>Control: POST /api/v1/threads/{id}/inbox (Idempotency-Key)
    Control->>PG: 1. ACEPTAR: insertar inbox_entry y fijar la ejecución (revisión, montajes, política)
    Control->>Redis: Publicar aviso para activar un worker
    Control-->>Client: 201 {thread, entry, run}
    Worker->>PG: 2. TOMAR: obtener una concesión para el intento (señal de renovación y token)
    loop 3. EJECUTAR (fuera de las transacciones de BD)
        Worker->>Redis: Publicar tramas provisionales de AG-UI
        Worker->>S3: Guardar estado / tramo final / páginas de visualización inmutables con zstd
        Worker->>PG: Transacción breve con validación de concesión: actualizar puntero al punto de control y registrar limpieza en outbox
    end
    Worker->>PG: 4. SELLAR: fijar estado final, resultado, usage_at_seal y outbox de webhooks
```

1. **Aceptar:** Valida los permisos RBAC del solicitante (verbo `run`) y la idempotencia de `(workspace_id, principal_id, request_key)`. Inserta la fila en `inbox_entries` (`message`, `child_result`, `child_message`, `tool_result`, `browser_handback` o `desktop_handback`). Si el hilo puede iniciar una ejecución, fija `agent_revision_id`, `app_activation`, la política `execution`, `RunConfiguration` y `RequestContext` en la nueva fila de `runs`.
2. **Tomar:** Una réplica `worker` toma una ejecución apta creando una fila `Attempt` numerada con una concesión de vencimiento renovable. Libera la conexión con la base de datos justo antes de construir `ExecutableAgent`.
3. **Ejecutar:** El worker ejecuta Harness en memoria, transmite eventos provisionales a Redis y carga en S3 los puntos de control comprimidos con zstd, con claves aleatorias únicas por intento. Actualiza los punteros en transacciones de PostgreSQL de unos milisegundos que comprueban que el worker aún conserva la concesión del intento activo.
4. **Sellar:** Registra el resultado final inmutable (`completed`, `waiting`, `failed` o `cancelled`), marca las entradas de la bandeja ya incorporadas como `consumed` (`incorporated_checkpoint_seq`), guarda una instantánea de `usage_at_seal` y registra los webhooks del ciclo de vida en el outbox transaccional.

## `Run`, `Attempt` y bloqueo de workers con concesiones vencidas

Separar la ejecución lógica (**Run**) de los intentos físicos de los workers (**Attempts**) permite que otro worker retome la ejecución tras un fallo sin que dos réplicas puedan corromper el estado:

- **Fallo o desalojo del worker:** Cuando un worker se detiene y vence la concesión de su intento, un proceso de revisión vuelve a dejar la ejecución disponible si `attempts < max_attempts`. Un nuevo worker toma `Attempt N+1`, descarga de S3 el último `runs.checkpoint` confirmado, vuelve a suministrar las entradas asignadas y las decisiones de `resume` que aún no constan en `incorporated_checkpoint_seq` y continúa con el **mismo** `run_id` y la revisión del agente fijada originalmente.
- **Comprobación previa a la carga y protección del puntero:** Un intento solo inicia la carga de un punto de control en S3 si quedan al menos `objects.timeout` segundos de su concesión local. Si un retraso de red demora la carga de un worker que ya fue reemplazado, las claves de S3 son de escritura única (`orgs/{org}/runs/{run}/state/{attempt}/{128-bit-random}`), por lo que los workers simultáneos escriben en claves distintas. PostgreSQL rechaza cualquier actualización posterior del puntero por parte del worker reemplazado porque `runs.current_attempt_id` ya apunta al intento sucesor.

## Almacenamiento de objetos según sus referencias y pools aislados para la limpieza

Service usa operaciones `PUT` incondicionales en S3 y prescinde de un catálogo mutable de objetos independiente. Se puede acceder a un objeto si y solo si figura en el `checkpoint` o el `tail` confirmado de una ejecución, en su catálogo `pages` de visualización o en su fila de `compactions`:

| Prefijo del objeto                                         | Contenido                                                                                                  | Cuándo se recupera el espacio                                                                                                    |
| ---------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| `orgs/{org}/runs/{run}/state/{attempt}/{random}`           | `HarnessState` comprimido (sin `a13n.usage`)                                                               | Al actualizar el puntero, las claves reemplazadas del estado y del tramo final se encolan en el outbox `checkpoint_cleanup`      |
| `orgs/{org}/runs/{run}/tail/{attempt}/{random}` y `pages/` | Tramo final de visualización en vivo y páginas selladas de la transcripción paginada de AG-UI              | Las claves de intentos reemplazados o huérfanos se eliminan al tomar el relevo otro intento y al sellar la ejecución             |
| `orgs/{org}/runs/{run}/contents/` y `subagents/`           | Bloques binarios grandes almacenados aparte y puntos de control de subagentes integrados que ya terminaron | Se conservan en el conjunto de retención fijado al sellar la ejecución, para permitir bifurcaciones y continuaciones posteriores |
| `compactions/{workspace}/{hash}/{kind}.json`               | Entradas completas y autocontenidas de compactación en segundo plano y los resúmenes resultantes           | Se eliminan mediante `checkpoint_cleanup` cuando se resuelve `disposition` y vencen las concesiones                              |

En despliegues con S3, las réplicas `control` y `all` reservan un pool de conexiones para la limpieza (`objects.cleanup_max_pool_connections`, `4` por defecto), separado del pool para las lecturas interactivas (`objects.max_pool_connections`, `32` por defecto). Así, la recolección de basura por prefijos queda aislada de la capacidad de lectura de la API de usuario.

## Observación en dos planos, registro monotónico de incrementos de uso y búsqueda de texto completo

Service separa los **datos inmutables de la base de datos** (protegidos por disparadores `BEFORE UPDATE/DELETE` de PostgreSQL en `audit_events`, `agent_revisions`, `skill_revisions`, `uploads`, `usage_records` y las filas selladas de `runs`) de las **proyecciones derivadas en tiempo real**:

- **Flujos provisionales de sesión en Redis y páginas de visualización canónicas:** `GET /api/v1/sessions/{id}/stream` sigue Redis Streams para transmitir tokens de inmediato a través de cualquier réplica `control`. Los clientes que se reconectan y las vistas de depuración de Console consultan en PostgreSQL/S3 las páginas de visualización confirmadas y los punteros al tramo final. Así, las vistas convergen al mismo estado incluso si Redis se reinicia.
- **Reservas en `model_dispatches` e incrementos de uso en `usage_records`:** Antes de cada llamada al LLM, el worker registra en una transacción breve una reserva `model_dispatches(call_id, ...)` con cargo a `max_usage.requests`. Los incrementos de uso se incorporan de forma monotónica en cada ámbito de escritura exclusiva (`after_sequence <= stored_sequence`), con el `price_snapshot` fijado al enviar la solicitud. El sistema también registra los informes tardíos de uso de intentos vencidos, que siguen sin poder modificar los puntos de control.
- **Búsqueda de ejecuciones con Jieba y `tsvector`, sin extensiones:** El filtro `text_query` de `/sessions`, `/threads` y `/runs` usa una columna interna `tsvector` de PostgreSQL con índice GIN (`runs.search_vector`). Python rellena la columna fuera de las sesiones de base de datos con una versión fija del tokenizador determinista `jieba`. Este separa los identificadores camelCase y snake_case y toma extractos del inicio y del final de hasta 8 KiB para el usuario y 16 KiB para el asistente. Para mantener el vector dentro de 512 KiB, descarta los turnos intermedios en orden FIFO. No se necesitan extensiones personalizadas de PostgreSQL en C.
