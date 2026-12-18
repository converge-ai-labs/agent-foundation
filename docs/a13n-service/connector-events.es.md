---
title: Eventos de conectores
description: Recibe eventos firmados de Composio en a13n, guarda su historial o inicia una conversación con un agente por cada evento mediante una cuenta de servicio.
---

Los eventos de conectores permiten que una cuenta externa ejecute un agente cuando ocurre algo, como la creación de una incidencia o la llegada de un correo. a13n recibe y guarda el evento y luego abre un hilo nuevo o envía un mensaje a un hilo existente con el agente y la cuenta de servicio que elegiste. También puedes guardar los eventos sin ejecutar ningún agente.

## Crea una suscripción

1. Agrega un proveedor de Composio y autoriza la cuenta en **Connections**. Pide al operador que configure la URL pública de callback como se indica más adelante.
2. Abre la pestaña **Events** de la conexión. Un administrador del espacio de trabajo selecciona **Configure callback** una sola vez para el proyecto de Composio del proveedor.
3. Selecciona **Add subscription**, elige un tipo de evento, completa sus parámetros y sigue las instrucciones de configuración que se indiquen. Composio proporciona los eventos disponibles y los formularios.
4. Elige **Save event**, **New thread each time** con un **Session ID** existente o **Reuse one thread** con un **Thread ID** existente. Para ejecutar el agente, un administrador debe escogerlo y seleccionar una [cuenta de servicio](identity.md#service-accounts) con permiso para ejecutarlo. Al guardar se fija la revisión del agente seleccionado.
5. Espera a que termine **Updating subscription…**, genera un evento que coincida en el servicio externo y abre **Recent events** en la suscripción. Una vez enviado el evento, selecciona **Open conversation** para examinar la ejecución.

Las suscripciones de un proyecto de Composio comparten un único callback. Si otra aplicación ya usa el callback del proyecto, usa otro proyecto y otro proveedor. a13n informa del conflicto y conserva el callback existente.

## Elige dónde se ejecuta el agente al recibir un evento

- `new_thread` requiere `session_id`: cada evento abre un hilo independiente en esa sesión. Los hilos tienen historiales separados y respetan la configuración de recursos compartidos y de memoria de la sesión.
- `thread` requiere `thread_id`: cada evento pone un mensaje en cola para una ejecución posterior en ese hilo, que continúa su historial. Los mensajes no redirigen una ejecución activa. Si una ejecución espera respuestas, sigue siendo necesario reanudarla explícitamente.
- `store_only` guarda los eventos sin iniciar ninguna ejecución.

Ambos modos de ejecución conservan `principal_id`, `agent_id`, el `agent_revision_id` opcional y `instruction`. El destino debe existir en el espacio de trabajo actual. Indica solo uno de los dos ID de destino. Cambiar el destino solo afecta a los eventos futuros. Si falta capacidad en la bandeja de entrada, la entrega se reintenta hasta un límite; que un hilo esté ocupado no basta para descartar un evento. **Submitted** indica que el evento se entregó a la bandeja de entrada, no que la ejecución terminó.

Los destinos anteriores que se guardaron sin sesión mantienen su comportamiento original: una sesión nueva por evento. Al editar uno de esos destinos, indica una sesión. Actualiza todas las instancias de Control antes de guardar destinos con los nuevos formatos; las versiones anteriores no pueden leerlos. No hace falta migrar la base de datos ni volver a escribir los eventos aceptados.

## Configura el callback público

El operador configura una URL base HTTPS accesible públicamente en la configuración de Service:

```toml
[connector_events]
public_url = "https://events.example.com"
```

En ese origen, dirige `POST /api/v1/connector-webhooks/*` al servicio Control del despliegue. La pestaña Events muestra la URL exacta del callback del proveedor. Mantén activada la autenticación de la API de administración. El propio callback verifica las firmas de Composio. Despliega la versión nueva en todas las instancias activas de Control antes de configurar el callback.

**Rotate signing key** actualiza la clave de firma del proyecto. Para rotar la clave de API, usa el editor habitual del proveedor y mantén el mismo proyecto de Composio. Si se interrumpe una rotación, el proceso de recuperación comprueba la clave remota vigente. Si se agotan los intentos automáticos, aparece **Retry callback setup**.

## Gestiona las suscripciones y el historial

**Pause** deja de aceptar nuevos eventos que se puedan ejecutar para la suscripción. **Enable** vuelve a comprobar la cuenta y los permisos de ejecución. **Retire** da de baja la suscripción de forma permanente. Los eventos ya aceptados conservan su destino guardado incluso después de estos cambios.

**Edit** cambia el nombre o el destino de ejecución para los eventos futuros. Para cambiar la cuenta de origen, el tipo de evento o sus parámetros, da de baja la suscripción y crea otra. Si una conexión se revoca o cambia, sus suscripciones se ponen en pausa automáticamente.

| Estado del evento | Significado y siguiente paso                                                                |
| ----------------- | ------------------------------------------------------------------------------------------- |
| Stored            | Se guardó sin ejecutar un agente                                                            |
| Pending           | Se aceptó y está pendiente de envío                                                         |
| Submitted         | Se entregó a la bandeja de entrada; abre la conversación para ver el estado de la ejecución |
| Ignored           | Llegó cuando la suscripción estaba en pausa o dada de baja                                  |
| Failed            | Consulta el motivo; un administrador puede reintentar las entregas que lo admitan           |

Los fallos temporales de envío, como los límites de frecuencia y los tiempos de espera agotados, se reintentan con una espera exponencial acotada que respeta `Retry-After`. Los rechazos por permisos, destino o entrada, así como los errores internos inesperados, detienen los intentos automáticos de entrega de ese evento. La suscripción permanece activa. Consulta el código y el motivo del fallo guardados antes de reintentar. Una vez enviado el evento, un fallo en la ejecución no vuelve a activar su entrega.

**Retry subscription setup** permite recuperar una operación remota fallida de la suscripción. **Retry delivery** reintenta entregar el evento guardado una vez resuelto el problema que provocó el fallo. El reintento conserva el agente de destino original. Si el contenido del evento no es compatible, reintentar la entrega no permite iniciar una ejecución.

Por defecto, el contenido de los eventos se conserva siete días y sus identificadores y confirmaciones de recepción se conservan treinta días. Las conversaciones conservan su propio historial. Los operadores pueden ajustar estos valores y los límites del callback y de la cola de eventos pendientes en la [referencia de configuración](configuration-reference.md).

## Usa la API HTTP

Usa una clave de API del espacio de trabajo y el mecanismo habitual para seleccionar ese espacio. Las rutas siguientes empiezan por `/api/v1`. Los endpoints de listado usan paginación por cursor.

| Tarea                                         | Método y ruta                                                   |
| --------------------------------------------- | --------------------------------------------------------------- |
| Consultar los tipos de eventos                | `GET /connector-providers/{provider_id}/apps/{app}/event-types` |
| Consultar o configurar el callback compartido | `GET` / `POST /connector-providers/{provider_id}/event-webhook` |
| Listar o crear suscripciones                  | `GET` / `POST /connector-triggers`                              |
| Consultar o editar un destino                 | `GET` / `PATCH /connector-triggers/{trigger_id}`                |
| Activar una suscripción                       | `POST /connector-triggers/{trigger_id}/enable`                  |
| Pausar una suscripción                        | `POST /connector-triggers/{trigger_id}/pause`                   |
| Dar de baja una suscripción                   | `POST /connector-triggers/{trigger_id}/retire`                  |
| Reconciliar una suscripción                   | `POST /connector-triggers/{trigger_id}/reconcile`               |
| Consultar eventos                             | `GET /connector-events?trigger_id={trigger_id}`                 |
| Reintentar la entrega                         | `POST /connector-events/{event_id}/retry`                       |

La creación requiere `Idempotency-Key`. Las actualizaciones y los comandos requieren el ETag vigente en `If-Match`. La configuración del callback usa el ETag del proveedor. Cuando termine la baja de todos los disparadores, un administrador puede eliminar el callback compartido con `DELETE /connector-providers/{provider_id}/event-webhook` y el valor `If-Match` vigente del proveedor. Consulta la [referencia de la API](api-reference/index.md) para ver los esquemas de las solicitudes. Un HTTP 204 en el callback firmado confirma que se registró la recepción. Para consultar el resultado de la ejecución, usa las referencias a la bandeja de entrada o al hilo del evento devuelto.

Pausar o dar de baja una suscripción durante su creación surte efecto al actualizar el estado en la base de datos local, sin esperar a que termine la operación remota. Los eventos anteriores siguen su curso. Los posteriores pasan a `ignored` al asociarse a la suscripción.

Si se envió una solicitud de creación pero se perdió la respuesta, `subscription_creation_unconfirmed` requiere la intervención de un operador. Que coincidan los parámetros no basta para que Service adopte una suscripción remota. Resuelve la suscripción en el proveedor, da de baja el registro local y crea una suscripción nueva. Las demás operaciones que admiten reintentos seguros se pueden reanudar una vez que caduque el último intento interrumpido. Los intentos activos no se pueden sustituir.
