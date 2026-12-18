---
title: Eventos y procesadores
description: Transforma, filtra y agrupa eventos AG-UI de ejecuciones de Harness con procesadores personalizados y proyecciones estructuradas para la interfaz.
---

Cuando funcione el [inicio rápido sin conexión](getting-started.md), sustituye la impresión en pantalla por el mecanismo de entrega de tu aplicación. Convierte en orden cada elemento público del flujo de origen, serializa el lote resultante y guárdalo o envíalo desde el host.

## Observar una ejecución de Harness

Este fragmento de integración parte de `executable`, `input_value` y `bindings`, así como del método `persist_and_publish()` que proporciona el host:

```python
from a13n_stream_protocol import HarnessAguiStreamObserver

observer = HarnessAguiStreamObserver(retain_events=False)
async with executable.stream(input_value, bindings=bindings) as run_stream:
    async for item in run_stream:
        new_events = observer.observe(item)
        await host.persist_and_publish(new_events)
```

`new_events` contiene solo los eventos producidos por el elemento actual. Un fragmento de texto con contenido inicial puede generar un evento de inicio y otro de contenido. Una observación omitida puede generar un lote vacío. Publica cada lote incremental a medida que llegue.

Crea un observador de flujo por cada ejecución raíz o hija asíncrona que se ejecute de forma independiente. En la primera observación válida, el observador vincula `thread_id` y `run_id` y lleva un seguimiento separado de las ejecuciones hijas en línea que se le reenvían. Si el origen contiene una sola ejecución, puedes usar `HarnessAguiObserver`.

La salida de una ejecución hija en línea incluye `subagentRunId` y conserva sus ID nativos de mensaje y llamada a herramienta. Incorpora esa atribución a las claves de la interfaz. La finalización de la ejecución hija sigue al resultado de delegación aceptado tras proyectar la salida y conservar el estado; así, la interfaz del agente principal muestra el resultado que aceptó Harness.

### Serializar eventos

El observador devuelve modelos AG-UI tipados. Serialízalos con los alias del protocolo antes de pasar las cargas compatibles con JSON a la base de datos o al transporte:

```python
from ag_ui.core import Event
from pydantic import TypeAdapter

EVENT_ADAPTER = TypeAdapter(Event)

payloads = [
    EVENT_ADAPTER.dump_python(event, mode="json", by_alias=True)
    for event in new_events
]
```

Guarda el ID duradero de entrega y el cursor en un envoltorio del host que contenga el evento. Así se conserva la correlación con el origen y los consumidores disponen de una posición estable para volver a conectarse.

### Correspondencia de eventos

Usa los tipos de evento estándar para mensajes, llamadas a herramientas y resultados de ejecución. Procesa los eventos CUSTOM según su nombre y su carga:

| Observación de origen                             | Salida AG-UI                                                                                     |
| ------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| Inicio lógico de la ejecución                     | `RUN_STARTED` con `protocolVersion: "1.0"`                                                       |
| Inicio, contenido y fin del texto                 | `TEXT_MESSAGE_START`, `TEXT_MESSAGE_CONTENT`, `TEXT_MESSAGE_END`                                 |
| Contenido y firma del razonamiento                | Eventos de mensajes de razonamiento y `REASONING_ENCRYPTED_VALUE`                                |
| Argumentos completos de una llamada a herramienta | `TOOL_CALL_START`, `TOOL_CALL_ARGS`, `TOOL_CALL_END`                                             |
| Resultado satisfactorio de una herramienta        | `TOOL_CALL_RESULT`                                                                               |
| Ejecución completada, cancelada o suspendida      | `RUN_FINISHED` con el resultado correspondiente                                                  |
| Ejecución fallida                                 | `RUN_ERROR`                                                                                      |
| Delegación en línea                               | `SUBAGENT_STARTED`, `SUBAGENT_FINISHED`, `SUBAGENT_ERROR`                                        |
| `CapabilityEvent` nativo                          | `CUSTOM` con su `kind` nativo                                                                    |
| Otra observación pública sin correspondencia      | `CUSTOM` con espacio de nombres, como `a13n.harness.lifecycle` o `a13n.pydantic_ai.final_result` |

`TOOL_CALL_END` marca el final del envío de argumentos de entrada. `TOOL_CALL_RESULT` o un evento terminal indica el resultado de la ejecución. Consulta [Eventos terminales](api-reference.md#terminal-events) para ver los resultados y los ID de llamadas aplazadas.

### Contenido y eventos personalizados de gran tamaño

Las cargas personalizadas conservan su significado: las ediciones de archivos incluyen los datos anteriores y posteriores, las observaciones de compactación contienen el resumen y las del shell indican el estado. Representa cada una según su naturaleza. El resumen de compactación puede llegar antes de que se publique el punto de control; muestra «punto de control guardado» cuando el host haya aceptado y guardado el resultado final.

Las observaciones de entrada incluyen el rol y el ID de mensaje en `value.event` y los metadatos de presentación en el nivel superior. Respeta `display: false` en la vista habitual. Los resultados de las herramientas pueden incluir partes ordenadas de texto, imagen, audio, video o documento. La proyección pública omite las cargas binarias y solo entrega al modelo el contenido multimedia complementario de las herramientas. Consulta [Metadatos de entrada y contenido multimedia](api-reference.md#input-metadata-and-media).

Un evento CUSTOM que supera los 48 KiB se divide en tramas `a13n.stream.fragment`. Mantén un ensamblador por suscripción y pásale cada envoltorio CUSTOM serializado completo:

```python
from a13n_stream_protocol import CustomEventAssembler

assembler = CustomEventAssembler()

# payload is a complete serialized CUSTOM event from this subscription.
complete = assembler.accept(payload)
if complete is not None:
    render_custom(complete["name"], complete["value"])
```

Interpreta el evento cuando esté completo. Consulta `assembler.gap` para señalar fragmentos rechazados o ausentes, y reinicia el ensamblador al iniciar otra suscripción. Si falta la última trama, el host debe gestionar el fin de la conexión o el tiempo de espera. El [ejemplo de fragmentación](api-reference.md#fragment-a-complete-custom-event) muestra la ida y vuelta sin conexión e indica los límites.

## Aplicar un procesador del host

Pasa un procesador síncrono si el host debe ocultar un evento o cambiar un campo de contenido permitido. Este ejemplo descarta las observaciones de diagnóstico y elimina los caracteres nulos al principio y al final de los fragmentos de texto:

```python
from typing import Any

from ag_ui.core import Event
from ag_ui.core.events import CustomEvent, TextMessageContentEvent
from a13n_harness import HarnessStreamEvent
from a13n_stream_protocol import HarnessAguiStreamObserver


def process_event(
    source: HarnessStreamEvent[Any],
    event: Event,
) -> Event | None:
    del source
    if isinstance(event, CustomEvent) and event.name == "a13n.harness.diagnostic":
        return None
    if isinstance(event, TextMessageContentEvent):
        return event.model_copy(update={"delta": event.delta.strip("\x00")})
    return event


observer = HarnessAguiStreamObserver(processor=process_event, retain_events=False)
```

El observador aplica el procesador antes de fragmentar y valida cada sustitución. Conserva la identidad, la correlación y la estructura de los eventos; la [tabla de sustituciones](api-reference.md#processor-replacement-limits) enumera los campos editables. Para ocultar contenido de un evento CUSTOM, omite el evento completo.

Haz que el procesador sea una función pura de sus entradas y de una configuración estable del host. Reproducir el mismo origen debe generar los mismos eventos. Guarda y publica el lote fuera del procesador, después de que `observe()` devuelva el control. Así, una sustitución inválida tampoco puede registrar parcialmente el elemento de origen actual.

## Leer la instantánea acumulada

Para depurar o inspeccionar los eventos dentro del proceso, construye el observador con el valor predeterminado `retain_events=True`. Captura el número actual y lee ese prefijo fijo por lotes:

```python
stop = observer.event_count
for start in range(0, stop, 100):
    events = observer.snapshot(start=start, stop=min(start + 100, stop))
    inspect_batch(events)
```

Los eventos devueltos son copias independientes: modificarlos no altera el observador. El registro crece en memoria sin límite y usa índices locales que empiezan en cero. Registra los cursores de reconexión del protocolo en el envoltorio de transporte del host.

Con `retain_events=False`, `observe()` devuelve los mismos eventos convertidos, `event_count` permanece en cero y `snapshot()` genera `AguiObservationError`. Si necesitas acumular contenido para la interfaz sin conservar cada evento de token, usa [puntos de control de DisplayFold](replay.md#restore-a-compact-display-checkpoint).
