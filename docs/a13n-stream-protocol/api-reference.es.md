---
title: Referencia de la API pública y las cargas de eventos
sidebarTitle: API y cargas de eventos
description: Referencia de los observadores de Stream Protocol, los puntos de control de interfaz, los esquemas de eventos AG-UI personalizados y las reglas de sustitución de los procesadores.
---

Consulta esta página al implementar un consumidor. Para ejecutar un primer ejemplo, sigue el [inicio rápido](getting-started.md); para saber cómo integrar los eventos y manejar los puntos de control, consulta [Eventos y procesadores](events.md) y [Reproducción y recuperación](replay.md).

## Nombres públicos

Importa estos nombres desde `a13n_stream_protocol`:

| Nombre                       | Uso                                                                                         |
| ---------------------------- | ------------------------------------------------------------------------------------------- |
| `HarnessAguiObserver`        | Convertir un origen que contiene una sola ejecución                                         |
| `HarnessAguiStreamObserver`  | Convertir un flujo raíz y sus ejecuciones hijas en línea con atribución                     |
| `AguiEventProcessor`         | Tipar una función síncrona `(source, event) -> event or None`                               |
| `AguiObservationError`       | Gestionar observaciones, correlaciones, reproducciones o sustituciones inválidas            |
| `AUTHORED_INPUT_EVENT_NAMES` | Seleccionar entradas del usuario y de intervención                                          |
| `ContentMetadata`            | Leer metadatos de presentación, origen, contenido multimedia y aplicación                   |
| `tool_result_content`        | Proyectar valores públicos de herramientas como texto o partes ordenadas sin E/S multimedia |
| `fragment_custom_event`      | Dividir un evento CUSTOM que excede el tamaño permitido                                     |
| `CustomEventAssembler`       | Reconstruir eventos CUSTOM completos a partir de tramas ordenadas                           |
| `__version__`                | Consultar la versión de la distribución instalada                                           |

Ambas clases de observador aceptan `processor=None` y `retain_events=True`:

| Miembro                                | Comportamiento                                                                    |
| -------------------------------------- | --------------------------------------------------------------------------------- |
| `observe(item)`                        | Devuelve una tupla independiente con los eventos recién convertidos               |
| `event_count`                          | Cuenta las tramas conservadas tras aplicar el procesador                          |
| `snapshot(*, start=0, stop=None)`      | Lee copias de las tramas en el intervalo semiabierto `[start, stop)`              |
| `await resume(history)`                | Reconstruye un observador nuevo desde un prefijo asíncrono finito del origen      |
| `export()`                             | Extrae la continuación de la conversión sin el registro de eventos                |
| `restore(continuation, processor=...)` | Crea un observador que no conserva eventos desde un estado de conversión guardado |
| `thread_id`, `run_id`                  | Consultan la identidad de origen vinculada, inicialmente `None`                   |

### API de presentación

Importa `DisplayFold`, `DisplaySnapshot`, `DisplayContinuation`, `Item` y `StreamPosition` desde `a13n_stream_protocol.display`.

| Operación                                                               | Resultado                                                                                           |
| ----------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| `DisplayFold(run_id, *, attempt=0, full_content=False, processor=None)` | Crea un acumulador para convertir y reunir elementos de interfaz                                    |
| `fold.events(source)`                                                   | Convierte un elemento de origen nativo en eventos AG-UI serializados                                |
| `fold.fold(events, source=None)`                                        | Acumula eventos y devuelve la secuencia y los cambios en los elementos                              |
| `fold.export()`                                                         | Extrae una copia de todos los elementos y su continuación                                           |
| `DisplayFold.restore(snapshot, processor=None)`                         | Restaura ese punto de control                                                                       |
| `fold.capture_delta()`                                                  | Extrae una copia de los elementos que cambiaron desde la última captura, con la continuación actual |
| `fold.export_continuation()`                                            | Extrae una copia del estado del analizador por separado                                             |

Las vistas previas predeterminadas limitan cada campo de texto, argumento o resultado a 262 144 caracteres e indican si se truncó. Para las cargas grandes de observaciones, solo registran el nombre del evento. `full_content=True` conserva todo el contenido de la interfaz; el tamaño de la conversación retenida sigue creciendo según el número y tamaño de los elementos. Sigue el [procedimiento de puntos de control](replay.md#restore-a-compact-display-checkpoint) para mantener asociados el contenido, la continuación y la selección del tramo restante.

## Fragmentar un evento personalizado completo

Ejecuta esta ida y vuelta en memoria para comprobar cómo procesa las tramas un consumidor:

```python
from ag_ui.core.events import CustomEvent
from a13n_stream_protocol import CustomEventAssembler, fragment_custom_event

original = CustomEvent(name="example.document", value={"text": "x" * 60_000})
frames = fragment_custom_event(original, identity="document-1")
assembler = CustomEventAssembler()
complete = None
for frame in frames:
    complete = assembler.accept(frame.model_dump(mode="json", by_alias=True))
assert complete is not None
assert complete["name"] == "example.document"
assert complete["value"] == original.value
assert not assembler.gap
```

Pasa a `accept()` el envoltorio CUSTOM serializado completo. Los eventos cuyo JSON ocupa hasta 48 KiB en UTF-8 se mantienen intactos. Los mayores se convierten en tramas `a13n.stream.fragment` con `id`, `index`, `count` y `data` de tipo cadena. Usa identidades distintas para los eventos que puedan intercalarse.

Por defecto, el ensamblador admite hasta 64 MiB de datos pendientes y ocho identidades pendientes. Ambos límites deben ser positivos. `accept()` devuelve el evento completo o `None` mientras espera o si rechaza una secuencia. Un fragmento inválido, incoherente, fuera de orden, anidado o que exceda los límites activa `gap`, que permanece activo en ese ensamblador.

Crea un ensamblador nuevo para cada nueva suscripción. Para continuar desde un punto de control, `export()` y `restore(state)` conservan los fragmentos pendientes; `DisplayFold` incluye ese estado en su punto de control. El host gestiona el fin del transporte y los tiempos de espera, puesto que la ausencia de datos no basta para detectar que falta la última trama.

## Metadatos de entrada y contenido multimedia

Lee el rol y el ID del mensaje de entrada en `value.event.role` y `value.event.message_id` de CUSTOM. Los metadatos se mantienen en el nivel superior. `ContentMetadata` usa por defecto `display=True`, `source_id=None` y `media=False`; `from_native()` lee un diccionario o devuelve los valores predeterminados con otros tipos de entrada. Se conservan los metadatos adicionales de la aplicación como datos de presentación.

Oculta el contenido con `display=False` en la vista habitual. Usa `AUTHORED_INPUT_EVENT_NAMES` para el texto del usuario y de intervención. Los marcadores de caché no contienen datos de presentación. Las observaciones multimedia usan `a13n.input.media` y `media=True`:

| Entrada nativa         | Descriptor público                                    |
| ---------------------- | ----------------------------------------------------- |
| Bytes binarios         | Clase, tipo de medio, tamaño y `payload_omitted=True` |
| URL de archivo HTTP(S) | URL y tipo de medio si está disponible                |
| Otros esquemas de URL  | Carga omitida                                         |
| Archivo subido         | ID de archivo, nombre del proveedor y tipo de medio   |

Resuelve las referencias según la política de acceso vigente del host. La proyección no descarga contenido multimedia ni concede permisos de acceso a archivos. Guarda por separado la entrada original del modelo si tu aplicación necesita restaurarla.

## Eventos terminales

Lee el resultado para elegir la siguiente acción de interfaz:

| Evento                                                    | Interpretación                                                                 |
| --------------------------------------------------------- | ------------------------------------------------------------------------------ |
| `RUN_FINISHED`, éxito                                     | Mostrar el resultado final y el uso                                            |
| `RUN_FINISHED`, `outcome.type="interrupt"`                | Pasar las llamadas aplazadas o las aprobaciones al flujo de respuesta del host |
| `RUN_FINISHED`, `outcome.type="cancelled"`                | Mostrar la cancelación                                                         |
| `RUN_ERROR`                                               | Mostrar el código o mensaje de error apto para exponer y el uso                |
| `SUBAGENT_STARTED`, `SUBAGENT_FINISHED`, `SUBAGENT_ERROR` | Actualizar la vista de la ejecución hija en línea correspondiente              |

En una interrupción, `id` identifica el destino aplazado al que corresponde la respuesta, mientras que `toolCallId` identifica la llamada del modelo para correlacionarla con la conversación. En las llamadas directas ambos coinciden. El host se encarga de validar las respuestas. Si un resultado final no se puede representar con seguridad en JSON, se omite y se indica con `result_omitted` en `rawEvent`.

Los metadatos de origen conservan el hilo, la ejecución, la secuencia y el momento del evento. La interfaz se actualiza a partir de los eventos terminales de presentación; los registros de la base de datos del host son la fuente de verdad del almacenamiento duradero y la facturación.

## Límites de sustitución del procesador

El procesador recibe el evento completo antes de fragmentarlo. Devuelve `None` para omitirlo o sustituye uno de los siguientes campos de contenido conservando todos los campos estructurales:

| Familia de eventos                                                           | Campo modificable |
| ---------------------------------------------------------------------------- | ----------------- |
| Contenido de texto o razonamiento y fragmentos de argumentos de herramientas | `delta`           |
| Razonamiento cifrado                                                         | `encrypted_value` |
| Resultado de herramienta                                                     | `content`         |
| Ejecución finalizada                                                         | `result`          |
| Error de ejecución                                                           | `message`         |
| Eventos CUSTOM y no enumerados                                               | Ninguno           |

Conserva los tipos, ID, marcas de tiempo, ciclo de vida y correlación con el origen. Si la política exige ocultar la carga de un evento CUSTOM, omítelo entero. La validación termina antes de registrar el elemento de origen. Mantén los procesadores deterministas y sin efectos secundarios; guarda o publica el lote solo cuando `observe()` devuelva el control.
