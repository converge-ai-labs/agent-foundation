---
title: Opciones avanzadas de ejecución
description: Inicia hilos de Service con historiales de mensajes importados, proporciona cabeceras del solicitante para cada conexión MCP y configura cómo se transfieren las llamadas a herramientas y se aplican las indicaciones.
---

Usa estas opciones cuando tu aplicación necesite importar un historial, enviar cabeceras con contexto de negocio o controlar cómo se transfieren las llamadas a herramientas y se aplican las indicaciones. Parte de una [integración de aplicación](connect-application.md) que ya funcione. Conserva la política aceptada y verifica los resultados inciertos de las herramientas antes de reintentar.

## Elige cómo puede terminar una ejecución

Si quieres que una comprobación periódica responda solo cuando haya algo que comunicar, agrega lo siguiente a la solicitud de ejecución:

```json
{
  "options": {
    "overrides": {
      "output_spec": {
        "alternatives": ["text", "builtin.finish_silently"]
      }
    }
  }
}
```

Esto sustituye el contrato de salida del agente solo para esta ejecución. Si el modelo elige `finish_silently`, la ejecución termina (`status: "completed"`) con `output: null` y sin respuesta final en el chat. Consulta siempre `status` para distinguir una finalización silenciosa de `waiting` o `failed`. Indica al modelo cuándo usar la herramienta en la entrada o en las instrucciones.

Para que tu aplicación proporcione el valor final, agrega una alternativa `client_tool` con `name`, `description` opcional y un `schema` de tipo objeto para los parámetros. Cuando `pending.calls` muestre `terminal: true`, envía el comprobante mediante `POST /runs/{run}/resume`, usando el `tool_call_id` exacto como clave en `calls` y `"approvals": {}`. Un comprobante `returned` completa la ejecución sucesora con su `value`; uno `failed` hace que falle. No se hace una segunda solicitud al modelo. Si el valor devuelto supera el límite de salida configurado para la ejecución, la reanudación devuelve `413 payload_too_large`. Vuelve a intentar reanudar la misma ejecución en espera con un valor más pequeño. Envía cualquier texto de seguimiento como un mensaje independiente.

## Acceso a redes privadas

Para una ejecución, configura `options.configuration.private_network_access` como `deny` o `allow_local`. Si el campo se omite o vale `null`, Service usa la configuración de la sesión, la configuración efectiva del agente o el [valor de despliegue](configuration.md#outbound-requests), por ese orden. `providers.private_network_access` es el límite del operador: `deny` impide habilitar el acceso en nuevas ejecuciones.

Este fragmento limita la ejecución a `vllm.internal` y conserva la política heredada. Añade `"private_network_access": "deny"` dentro de `configuration` para exigir destinos públicos. Si un mensaje de redirección incluye configuración, sus reglas de hosts y extensiones deben coincidir con las de la ejecución activa. Si omite la política de red, conserva la de esa ejecución.

```json
{"options": {"configuration": {"allowed_hosts": ["vllm.internal"]}}}
```

## Importa el contexto de una conversación

Para continuar una conversación externa, incluye el historial de turnos completados junto al mensaje nuevo en `POST /threads`. Sustituye el ID de agente de ejemplo:

```json
{
  "agent_id": "ap_...",
  "message_history": [
    {"kind": "request", "parts": [{"part_kind": "user-prompt", "content": "We are planning a trip to Kyoto."}]},
    {"kind": "response", "parts": [{"part_kind": "text", "content": "How many days will you stay?"}]}
  ],
  "input": {"content": [{"type": "text", "text": "Three days. Suggest an itinerary."}]}
}
```

`message_history` usa el formato JSON de mensajes de Pydantic AI, con un máximo de 256 mensajes y 256 KiB de JSON normalizado. Admite texto del usuario, texto del modelo y pares completos de llamadas a herramientas y sus resultados. Cada llamada del historial debe tener un resultado con el mismo nombre y el mismo ID antes de la siguiente respuesta, del siguiente mensaje del usuario o del final de la importación. Las llamadas del historial se usan como contexto y no se vuelven a ejecutar.

Incluye las instrucciones de sistema en la configuración del agente y los archivos multimedia del mensaje actual en `input`. `message_history` solo admite turnos previos completados. Los metadatos de la aplicación externa y los ID de sus ejecuciones y conversaciones se pueden leer en el JSON enviado y se eliminan antes de ejecutar el mensaje. El uso importado no se contabiliza en Service.

La importación inicializa únicamente el hilo nuevo. Los mensajes de seguimiento y las ramas parten de su punto de control guardado. La importación no crea ejecuciones históricas ni elementos de visualización en Service, y no permite reemplazar el historial de un hilo existente. Las aplicaciones Python que ya usan Pydantic AI pueden serializar con `ModelMessagesTypeAdapter.dump_json`; otros clientes pueden enviar el JSON directamente.

## Cabeceras de contexto de la solicitud

Envía en el cuerpo del mensaje los metadatos de negocio que deban compartir las solicitudes al modelo y a MCP:

```json
{"options": {"context": {"headers": {"x-trace-id": "trace-123", "x-tenant-id": "acme"}}}}
```

El reenvío está habilitado de forma predeterminada. Incluye únicamente valores destinados a esos proveedores y servidores MCP. Los valores se pueden leer en las opciones de ejecución. Guarda los secretos en las credenciales del proveedor o de la conexión. Las cabeceras HTTP entrantes no se copian automáticamente. El mapa admite 32 nombres únicos sin distinguir mayúsculas de minúsculas, valores de hasta 4096 caracteres ASCII imprimibles y un total de 8 KiB. Los nombres de autenticación y transporte están reservados.

De forma predeterminada, el contexto se conserva dentro de un hilo. Los mensajes posteriores que lo omiten mantienen el último valor aceptado. Un objeto explícito sustituye todo el contexto y `{"options": {"context": {"headers": {}}}}` lo borra. Las ejecuciones nuevas que se activan al llegar resultados tardíos de herramientas o de subagentes leen el valor más reciente del hilo. Una ejecución activa y sus intentos de recuperación conservan la instantánea que se aceptó al inicio. Una indicación puede omitir o repetir el contexto. Si envía un valor diferente, queda en cola para otra ejecución. Los hilos con una instantánea siguen el mismo ciclo de vida del contexto sin cambiar su configuración de ejecución fijada.

Los subagentes asíncronos heredan inicialmente la instantánea de la ejecución principal y luego mantienen su propio contexto en su hilo. Una rama normal empieza sin contexto si se omite; una rama que conserva la instantánea hereda el contexto de origen. Las consultas HTTP exponen el contexto, pero las proyecciones de las consultas MCP lo excluyen. El contexto no se copia automáticamente a los prompts, al historial ni al entorno de los comandos.

Las cabeceras de las solicitudes al modelo y las `mcp_headers` de cada conexión tienen prioridad si coinciden con nombres compartidos. Las credenciales y las cabeceras protegidas del protocolo prevalecen. Para reenviar cabeceras, deben estar habilitados tanto el ajuste de la categoría en el despliegue como `config.forward_context_headers` en el destino. Si se omite el ajuste del destino, se usa `A13N_HARNESS_FORWARD_CONTEXT_HEADERS` (verdadero de forma predeterminada). Al guardar una conexión MCP se almacena el valor resultante. Para desactivar una categoría, usa `A13N_PROVIDERS__FORWARD_MODEL_CONTEXT_HEADERS=false` o `A13N_PROVIDERS__FORWARD_MCP_CONTEXT_HEADERS=false`. Las operaciones de obtención de recursos, navegador y shell no reenvían estas cabeceras automáticamente.

## Cabeceras del solicitante

Usa `mcp_headers` a nivel de hilo cuando solo una conexión MCP concreta necesite contexto no secreto. Configúralo al crear el hilo o actualízalo con PATCH y `If-Match`:

```json
{"mcp_headers": {"conn_...": {"x-tenant-id": "acme"}}}
```

Sustituye el ID de ejemplo por el de una conexión MCP habilitada en el espacio de trabajo. El mapa admite 32 conexiones y 16 KiB en total. Se rechazan los nombres de autenticación y del protocolo, incluidos los que usan las credenciales de la propia conexión. Cada ejecución fija estas cabeceras al aceptarse; las ramas y los subagentes asíncronos las heredan. Las vistas de ejecución no muestran sus valores.

## Política de ejecución

Configura de forma independiente la transferencia de llamadas a herramientas y la aplicación de indicaciones:

- `tools.mode: inline` espera a que termine la llamada a la herramienta. `auto` puede devolver un comprobante de ejecución conservada después de la espera en primer plano.
- `steering: boundary` aplica las indicaciones al llegar a la siguiente interacción con el modelo. `immediate` puede interrumpir una espera en primer plano.

Service usa de forma predeterminada `auto`, una espera en primer plano de cinco segundos e `immediate`. Este fragmento de configuración del agente hace explícitos esos valores:

```json
{"execution": {"tools": {"mode": "auto", "foreground_wait_seconds": 5}, "steering": "immediate"}}
```

Cada campo individual se resuelve con este orden de prioridad: **ajuste de la ejecución → ajuste del hilo → revisión seleccionada del agente → valor predeterminado del despliegue**. Usa `config.execution` en el agente, `execution` al crear o actualizar el hilo mediante PATCH y `options.execution` en un mensaje. Un PATCH del hilo requiere `If-Match`: los campos omitidos se conservan, los campos individuales con valor nulo se heredan y `{"execution":null}` elimina todos los ajustes del hilo.

La política efectiva queda fijada al aceptar una ejecución, aunque quede en cola. La recuperación, la transferencia a segundo plano, la reanudación y la continuación automática la conservan. Las indicaciones pueden omitir los campos individuales o repetir sus valores. Si cambia un valor, Service devuelve `execution_policy_immutable`. Para usar una política distinta, envía el mensaje con `delivery: next_run`. Las llamadas conservadas anteriormente siguen siendo accesibles aunque la nueva ejecución use el modo en línea.

Console muestra **Execution policy** en la configuración del agente y **Session actions** para los valores predeterminados del hilo. **Options** al crear una sesión y los controles de política del cuadro de mensaje, cuando está inactivo, se aplican a una sola ejecución. **Details → Execution policy** muestra los valores fijados. La espera en primer plano admite de 0 a 300 segundos y limita cuánto tiempo se espera en línea antes de pasar a observar la llamada en segundo plano.

### Variables de entorno de los comandos

Usa `execution.environment` en los mismos tres niveles para definir valores predeterminados no secretos para los comandos:

```json
{"execution": {"environment": {"APP_MODE": "staging", "EMPTY": ""}}}
```

Cada clave se resuelve con este orden de prioridad: **comando → ejecución → hilo → agente → receta del entorno fijada**. Si un PATCH del hilo incluye un mapa, lo sustituye. Un valor nulo o `{}` borra esa capa. Las cadenas vacías establecen valores vacíos. Si eliminas una clave, se aplica el valor predeterminado de una capa de menor prioridad. La posibilidad de eliminar explícitamente una variable en un comando depende del proveedor. En Windows, escribe cada nombre siempre de la misma manera.

La ejecución fija la configuración combinada del agente, el hilo y la propia ejecución. Los comandos de shell, los procesos en segundo plano y sus procesos secundarios normales la reciben sin cambiar las variables globales del sandbox. Los subagentes en línea la comparten. Los subagentes asíncronos heredan la política fijada y las ramas que conservan la instantánea la mantienen. Las ramas normales resuelven la configuración según el agente seleccionado y sus propias opciones. Guarda las credenciales en el almacén de secretos correspondiente.

## Ejecuciones de herramientas conservadas

Con la transferencia automática, las llamadas compatibles siguen en segundo plano después de que el modelo reciba un comprobante `exec-*`. Consulta el resultado de esa referencia para comprobar que ha terminado y obtener el resultado. Una invocación de CodeAct conservada incluye sus llamadas anidadas.

Las ejecuciones de shell mediante Envd sobreviven al reemplazo de un worker mientras sigan disponibles la generación original del daemon y la sesión de Envd. El worker de reemplazo observa el mismo proceso con el ID original de ejecución, incluso si se perdió la respuesta al inicio. Usa el montaje registrado en la ejecución de origen y la autorización vigente sin iniciar otro comando ni otra ejecución. Si se pierde la conexión temporalmente, la recuperación queda pendiente. Si se pierde la generación del daemon, vence la sesión de Envd o falta evidencia del sistema nativo, la ejecución termina como `lost` con efectos inciertos. Las otras llamadas en proceso, incluidas las continuaciones suspendidas de CodeAct, pasan a `lost` si el worker desaparece.

Un hilo reutiliza sesiones de Envd compatibles entre ejecuciones y durante las pausas que requieren intervención humana. Se mantiene activa la conexión mientras hay trabajo en curso. Al liberar la sesión por última vez comienza el periodo de inactividad, de una hora de forma predeterminada. Si cambian las vinculaciones o las políticas de ejecución, se usan sesiones distintas. Las ejecuciones permanecen en el worker que posee el contexto de ejecución activo del hilo hasta que ese worker lo libera u otro asume su control.

Abre **Tool executions** desde el menú de la sesión o desde los detalles de la ejecución en Console. Usa **Inspect** para ver los metadatos y **Read result** para leer un fragmento acotado del resultado. Las operaciones de la API están bajo `/threads/{thread_id}`:

| Endpoint                                       | Acción                                                                     |
| ---------------------------------------------- | -------------------------------------------------------------------------- |
| `GET /tool-executions`                         | Enumera las llamadas y permite filtrarlas por `run_id`, `active` o `kind`. |
| `GET /tool-executions/{execution_id}`          | Consulta el estado.                                                        |
| `GET /tool-executions/{execution_id}/result`   | Lee el resultado con `offset`, `limit` y `version`.                        |
| `POST /tool-executions/{execution_id}/cancel`  | Solicita la cancelación.                                                   |
| `POST /tool-executions/{execution_id}/respond` | Envía el resultado de una solicitud asíncrona.                             |

En Console, responde o descarta las preguntas asíncronas que aparecen encima del cuadro de mensaje. En tu aplicación, busca solicitudes abiertas con `?active=true&kind=external` y envía `{"status":"succeeded","value":…}` o `{"status":"failed","error":"…"}`. Necesitas permiso de ejecución en el espacio de trabajo para responder y una cuenta humana para contestar preguntas. Reintenta con la misma respuesta. Si cambias la respuesta o la solicitud ya se canceló, Service devuelve `409`. Descartar una solicitud no inicia otra ejecución.

Las referencias pertenecen a un hilo concreto. Cuando el agente recupera el resultado o este se entrega por primera vez a la bandeja de entrada, comienza su periodo de retención: una hora de forma predeterminada, con un límite de 24 horas desde que finalizó la llamada. Las consultas en Console y por HTTP, incluidas las lecturas de resultados, no afectan a la entrega ni a la retención. Las lecturas repetidas no amplían la retención. Los registros vencidos devuelven un 404.

Aceptar la cancelación y terminar la limpieza son pasos distintos. Detener la ejecución de origen solicita la cancelación de sus llamadas conservadas e impide que los resultados tardíos activen otra ejecución. Detener una ejecución posterior solo cancela las llamadas que le pertenecen. Los montajes siguen en uso hasta que terminan el trabajo conservado y la limpieza.
