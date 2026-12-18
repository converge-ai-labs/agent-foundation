---
title: Reproducción y recuperación
description: Exporta puntos de control compactos durante la transmisión y recupera de forma determinista el estado de la interfaz AG-UI tras la reconexión del cliente.
---

Si un consumidor del flujo se reinicia a mitad de turno, un punto de control le permite continuar el mensaje en curso donde se quedó. Guarda el contenido de la interfaz y el estado del analizador en la misma posición; después, proporciona el tramo restante intacto. Los ejemplos muestran cómo restaurar la interfaz, reproducir el historial de origen y recuperar la ejecución del agente.

## Elegir cómo recuperar el estado

Elige según los datos que haya conservado el host:

| Datos guardados                              | API                                                              | Resultado                                                           |
| -------------------------------------------- | ---------------------------------------------------------------- | ------------------------------------------------------------------- |
| Elementos de interfaz y continuación         | `DisplayFold.restore(snapshot)`                                  | Restaura mensajes, llamadas a herramientas y estado del analizador  |
| Continuación del observador                  | `HarnessAguiStreamObserver.restore(continuation, processor=...)` | Continúa convirtiendo el mismo flujo raíz                           |
| Prefijo finito y exacto del flujo de Harness | `await observer.resume(history)`                                 | Reconstruye la conversión reproduciendo las observaciones de origen |
| `HarnessState`                               | Iniciar otra ejecución de Harness                                | Continúa la ejecución del agente                                    |

Guarda el punto de control junto con la posición del host que determina el tramo restante. Reanuda justo después de esa posición, sin saltos ni solapamientos. Mantén la misma versión de Harness y Stream Protocol y la misma política del procesador durante la reconstrucción.

## Restaurar un punto de control compacto de la interfaz

Ejecuta este ejemplo completo en el [entorno del inicio rápido](getting-started.md). Interrumpe un mensaje después de `Hello`, serializa el punto de control y lo restaura antes de recibir ` world`:

```python
from a13n_stream_protocol.display import DisplayFold, DisplaySnapshot

prefix = [
    {"type": "TEXT_MESSAGE_START", "messageId": "message-1", "role": "assistant", "timestamp": 1000},
    {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message-1", "delta": "Hello", "timestamp": 1001},
]
suffix = [
    {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message-1", "delta": " world", "timestamp": 1002},
    {"type": "TEXT_MESSAGE_END", "messageId": "message-1", "timestamp": 1003},
]
fold = DisplayFold("run-example")
fold.fold(prefix)
checkpoint_json = fold.export().model_dump_json()

restored = DisplayFold.restore(DisplaySnapshot.model_validate_json(checkpoint_json))
restored.fold(suffix)

uninterrupted = DisplayFold("run-example")
uninterrupted.fold(prefix + suffix)
assert restored.export() == uninterrupted.export()
item = next(iter(restored.items.values()))
assert item.content["text"] == "Hello world"
assert item.state == "completed"
```

Las aserciones verifican la instantánea restaurada en su conjunto, el texto final y el estado completado. `export()` devuelve una copia independiente y deja abiertos los mensajes y las llamadas a herramientas que sigan activos. Guarda `checkpoint_json` y la posición de entrega correspondiente juntos en el host. Si usas un procesador, pasa el mismo `processor=` al crear y al restaurar el acumulador.

Para un flujo nativo de Harness, usa el conversor incorporado en el acumulador. Este fragmento de integración presupone `run_id`, `run_stream` y el método de almacenamiento y entrega del host:

```python
fold = DisplayFold(run_id)
async for source in run_stream:
    observed = fold.fold(fold.events(source), source)
    await host.persist_and_publish(observed)
```

Al pasar `source`, el acumulador puede marcar los resultados fallidos de las herramientas, además de normalizar los eventos convertidos. Exporta después de procesar un elemento de origen. El punto de control incluye el estado de conversión nativa, así que el acumulador restaurado puede recibir el siguiente elemento en el mismo bucle.

Cuando las exportaciones completas se vuelvan costosas, usa `capture_delta()`:

1. Conserva los elementos de las capturas anteriores.
2. Combina los cambios capturados por ID de elemento. Una corrección conserva el ID existente.
3. Guarda los elementos combinados con la continuación de la captura nueva y la posición correspondiente del host.

El delta contiene únicamente los elementos que cambiaron y necesita el prefijo anterior para formar un punto de control completo. La captura de puntos de control y el seguimiento de la entrega en directo son independientes. Para paginar, retira solo elementos inmutables y conserva el ordinal siguiente. Consulta los tipos de elementos y los límites de contenido en la [referencia de la API](api-reference.md#display-apis).

## Reanudar desde el historial de origen

Usa la reproducción del origen si el host almacena las observaciones de Harness sin procesar. Crea un observador nuevo, reconstrúyelo a partir de un prefijo finito y continúa con el elemento siguiente. En el ejemplo, `source_journal`, `cursor` y `host` pertenecen a la aplicación:

```python
from a13n_stream_protocol import HarnessAguiStreamObserver

observer = HarnessAguiStreamObserver(retain_events=False)
await observer.resume(source_journal.read_prefix(run_id=run_id, through=cursor))

async for item in source_journal.tail(run_id=run_id, after=cursor):
    await host.persist_and_publish(observer.observe(item))
```

`resume()` consume un iterable asíncrono y devuelve `None`. Reconstruye el estado sin publicar los eventos del historial. Con `retain_events=True`, esos eventos aparecen también en `snapshot()`; el ejemplo prescinde de ese registro adicional.

### Qué debe garantizar el host

Proporciona el prefijo exacto y ordenado de un único flujo raíz y sus ejecuciones hijas en línea. Decodifícalo como elementos públicos de Harness: `observer.resume()` acepta elementos de origen de Harness, mientras que a `DisplayFold.fold()` se le pasan eventos AG-UI serializados.

Usa el mismo cursor del host para delimitar el prefijo y seleccionar el tramo en directo. Excluye las entregas duplicadas y detecta los saltos antes de la conversión. Espera a que termine la reproducción antes de suministrar observaciones en directo: cada observador recibe llamadas en serie.

Si guardaste `observer.export()`, restáuralo directamente con `HarnessAguiStreamObserver.restore(saved, processor=process_event)`. La restauración crea un observador que no conserva eventos. Vuelve a proporcionar el procesador, ya que la continuación guardada no incluye funciones ejecutables.

### Errores y reintentos

Si `resume()` falla o se cancela, el observador queda en su estado inicial. Corrige el origen del historial y vuelve a intentarlo con el prefijo completo. Tras observar o reproducir correctamente, continúa con `observe()`: el observador rechazará otra llamada a `resume()`.

## Reanudación del observador y recuperación del agente

Consulta [Estado y reanudación en Harness](../a13n-harness/state-and-resume.md) para continuar la ejecución del modelo o de las herramientas. Ese proceso crea otra ejecución y otro observador; conserva por separado lo que mostraba la ejecución anterior. La misma separación se aplica a una ejecución de compactación iniciada por el host: el punto de control de la ejecución y la vista de su resumen son valores guardados por separado.

## Errores y atomicidad

`AguiObservationError` indica un error de correlación, de reproducción o de sustitución por el procesador. `TypeError` indica un tipo de entrada de Python inválido. Cuando falla `observe()`, ese elemento de origen queda sin registrar en el observador, de modo que el host puede corregir la causa antes de volver a intentar convertirlo.

Tras una conversión satisfactoria, el almacenamiento y la entrega siguen el contrato transaccional del host. Un fallo en esa etapa deja avanzado el estado de conversión del observador. Recupera la entrega a partir del lote de salida conservado o de un punto de control guardado más su tramo restante, de modo que cada elemento de origen se observe una sola vez.
