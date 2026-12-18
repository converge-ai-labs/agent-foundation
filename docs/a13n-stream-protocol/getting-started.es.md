---
title: Inicio rápido de Stream Protocol
sidebarTitle: Inicio rápido
description: Convierte un flujo de ejecución de Harness en eventos AG-UI tipados en Python e inspecciona fragmentos de texto, llamadas a herramientas y resultados finales.
---

Este ejemplo ejecuta Harness con un modelo de prueba e imprime un objeto JSON por evento. Verás dónde termina la ejecución y dónde empieza el almacenamiento o el transporte de tu aplicación. Solo necesitas Python 3.13 y `uv`; el modelo de prueba no requiere credenciales.

## Preparar la copia local del repositorio

Clona el repositorio e instala las dependencias de Stream Protocol en las versiones fijadas:

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
uv sync --locked --package a13n-stream-protocol
```

Ejecuta los demás pasos desde ese directorio. Para integrar Stream Protocol en una aplicación existente, instala el paquete publicado `a13n-stream-protocol` y sigue la documentación de esa versión. El paquete fija la versión correspondiente de Harness.

## Convertir una ejecución

Guarda el siguiente código como `stream_example.py`:

```python
import asyncio

from a13n_harness import AgentSpec, HarnessBuilder, HarnessRunResultEvent
from a13n_stream_protocol import HarnessAguiObserver
from ag_ui.core import Event
from pydantic import TypeAdapter
from pydantic_ai.models.test import TestModel


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=TestModel(custom_output_text="Hello from the stream"),
    )
    observer = HarnessAguiObserver()
    adapter = TypeAdapter(Event)
    terminal = None

    # This example has no children: every item belongs to the same Run.
    async with executable.stream("Say hello") as stream:
        async for item in stream:
            for event in observer.observe(item):
                print(adapter.dump_json(event, by_alias=True).decode())
            if isinstance(item, HarnessRunResultEvent):
                terminal = item.result

    assert terminal is not None
    assert terminal.output_or_raise() == "Hello from the stream"
    assert observer.snapshot()


if __name__ == "__main__":
    asyncio.run(main())
```

Ejecútalo:

```console
uv run python stream_example.py
```

El programa termina cuando se cumplen sus aserciones. Busca `RUN_STARTED`, el texto con `Hello from the stream` y `RUN_FINISHED` en la salida. También aparecen observaciones públicas de tipo CUSTOM. Los identificadores y las marcas de tiempo varían entre ejecuciones.

El bucle funciona en tres pasos:

1. `executable.stream()` ejecuta el agente y emite elementos públicos de Harness. Su gestor de contexto se encarga de liberar los recursos del flujo.
2. `observer.observe(item)` convierte cada elemento en cero o más eventos AG-UI tipados.
3. `dump_json(..., by_alias=True)` escribe los nombres de los campos tal como aparecen en el protocolo, por ejemplo, `messageId`. La aplicación anfitriona puede almacenar o enviar el evento en el mismo punto en que este ejemplo lo imprime.

La salida usa JSON Lines. Un endpoint SSE aplicaría su propio formato de transporte a estos eventos.

## Añadir ejecuciones hijas o concurrentes

Usa `HarnessAguiStreamObserver` si el flujo raíz incluye observaciones de ejecuciones hijas en línea. El observador sigue la salida de cada ejecución hija dentro del flujo raíz. Asigna un observador distinto a cada ejecución raíz independiente o hija asíncrona, incluso si pertenece al mismo hilo.

Consulta el [ejemplo de observador de flujos](events.md#observe-a-harness-run) al añadir delegación. El observador de este inicio rápido solo admite observaciones de una ejecución y rechaza las de otras.

## Integrar un transporte

En una integración en tiempo real, sustituye la impresión por la función de persistencia y entrega de tu aplicación anfitriona. Publica cada lote nuevo una sola vez y define qué datos puede recuperar un consumidor al reconectarse:

| Necesidad del consumidor                       | Configuración del anfitrión                                                                                      |
| ---------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| Almacenar los eventos en directo en otro lugar | Configura `retain_events=False` y guarda los lotes que devuelve `observe()`.                                     |
| Inspeccionar eventos dentro del proceso        | Conserva el diario predeterminado y lee `snapshot()`.                                                            |
| Restaurar mensajes y llamadas a herramientas   | Usa `DisplayFold` y guarda [puntos de control de visualización](replay.md#restore-a-compact-display-checkpoint). |

Define en el transporte identificadores persistentes, reglas de orden y retención, y el punto en el que termina la reproducción y empieza el flujo en directo. Decide cómo notificar a los clientes si faltan eventos. Aplica la política de visibilidad antes de publicar. Tu aplicación toma estas decisiones; Stream Protocol se encarga de convertir los eventos y organizar el estado de visualización.

## Próximos pasos

Consulta [Eventos y procesadores](events.md) para conectar el flujo en directo y filtrar su contenido. Sigue [Reproducción y recuperación](replay.md) para restaurar un mensaje incompleto y comprobar que su contenido final coincide con el de una entrega sin interrupciones.
