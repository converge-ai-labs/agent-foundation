---
title: Registro de eventos
description: Configura al iniciar la aplicación los registros estructurados en JSON o en consola y vincula campos de contexto para correlacionar eventos con a13n-logging.
---

Usa `a13n-logging` para enviar los registros de Python a una terminal, a un recolector de JSON o a un archivo JSON con rotación. Configura la salida en el ejecutable y utiliza registradores con espacio de nombres en toda la aplicación.

## Ejecutar un ejemplo local

1. En una aplicación con Python 3.13 o posterior, instala el paquete con `uv add a13n-logging`.
2. Guarda el siguiente código como `logging_example.py`.
3. Ejecuta `uv run python logging_example.py`.

```python
from a13n_logging import LogFormat, configure_logging, get_logger, log_context

configure_logging(log_format=LogFormat.json, logger_names=("my_application",))
logger = get_logger("my_application.jobs")

with log_context(job_id="job-example"):
    logger.info("job_started", extra={"attempt": 1})
```

El programa escribe un registro JSON en la salida estándar. Contiene `message` con el valor `job_started`, `job_id` con `job-example` y `attempt` con `1`. También incluye `timestamp` en UTC, `level` y `logger`. Cambia a `LogFormat.pretty` para ver una salida legible en la terminal con Rich.

## Configurar los registros en el ejecutable

Llama a `configure_logging()` una sola vez en el ejecutable. Incluye los espacios de nombres de los registradores de Python que quieras configurar, como `my_application` o `a13n_harness`. Los módulos de biblioteca usan `get_logger(__name__)` y delegan en el ejecutable la configuración de los manejadores.

| Argumento con nombre          | Valor predeterminado | Uso                                                                                                                        |
| ----------------------------- | -------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `level: str`                  | `"INFO"`             | Establece un nivel estándar sin distinguir entre mayúsculas y minúsculas. La configuración falla si el nivel no es válido. |
| `log_format: LogFormat`       | `LogFormat.pretty`   | Elige `pretty` o `json` para el formato de la salida estándar.                                                             |
| `logger_names: Sequence[str]` | `()`                 | Selecciona espacios de nombres. La secuencia vacía predeterminada no configura ninguno.                                    |
| `stdout: bool`                | `True`               | Envía los registros a la salida estándar.                                                                                  |
| `file: LogFile \| None`       | `None`               | Añade un archivo JSON con rotación, independientemente del formato de la salida estándar.                                  |

La configuración se aplica de inmediato mediante `logging.config.dictConfig()`. Los espacios de nombres seleccionados reciben sus manejadores y `propagate=False`. Los demás registradores permanecen habilitados.

Para dejar libre la salida estándar a un protocolo como MCP por stdio, escribe los registros solo en un archivo. Crea su directorio principal antes de configurar los registros:

`LogFile` define la ruta del archivo con rotación, el límite de bytes y el número de copias. El archivo siempre usa JSON. `LogFormat` selecciona por separado el formato de la salida estándar.

```python
from pathlib import Path
from a13n_logging import LogFile, LogFormat, configure_logging

Path("logs").mkdir(exist_ok=True)
configure_logging(
    stdout=False,
    logger_names=("my_application",),
    file=LogFile(path=Path("logs/app.jsonl"), max_bytes=10_000_000, backups=5),
)
```

Cuando el siguiente registro superaría `max_bytes`, la rotación mueve el archivo activo a `.1` y desplaza las copias anteriores. `backups` indica el número de archivos guardados, sin contar el activo. El límite de bytes y el número de copias deben ser positivos. Asigna una ruta de registro distinta a cada proceso. Puedes usar la salida estándar, un archivo o ambos. Para otros destinos, configura un manejador de la biblioteca estándar.

## Campos de contexto y excepciones

Rodea un trabajo o una solicitud con `log_context(**fields)` para añadir sus identificadores a todos los registros procesados por los manejadores configurados. En el primer ejemplo, el bloque añade `job_id` y la llamada concreta añade `attempt`.

Los contextos anidados reemplazan los campos con el mismo nombre del contexto exterior. Los valores explícitos de `extra` y los atributos estándar del registro tienen prioridad sobre los campos de contexto. Las tareas concurrentes tienen contextos independientes. Las tareas iniciadas dentro de un bloque heredan sus valores. Añade `a13n_logging.context.ContextFilter` a un manejador personalizado para que también incluya esos campos.

`JsonFormatter` escribe JSON compacto con los campos estándar del ejemplo y los campos adicionales que no estén reservados. Para los valores que no se puedan codificar en JSON, usa `str(value)`. `PrettyFormatter` muestra mediante Rich el registrador, el mensaje y los campos `key=value` ordenados.

### Elegir el nivel de detalle de las excepciones

Usa `logger.exception(...)` si necesitas el mensaje y la traza de pila de la excepción. Para diagnosticar un fallo por su tipo y las ubicaciones en la pila sin incluir datos de la ejecución, usa `exception_details(error)`:

```python
from a13n_logging import LogFormat, configure_logging, exception_details, get_logger

configure_logging(log_format=LogFormat.json, logger_names=("my_application",))
logger = get_logger("my_application.jobs")
try:
    raise ValueError("private execution payload")
except ValueError as error:
    logger.warning("job_failed", extra={"exceptions": exception_details(error)})
```

Este registro incluye el tipo `ValueError` y las ubicaciones en la pila, pero omite el texto `private execution payload`. La función recorre las causas, los contextos y los grupos de excepciones. Conserva los índices de las excepciones superiores y los códigos enteros de estado o `errno` cuando están disponibles, con un máximo de 32 excepciones y 64 marcos de pila por excepción. Omite los mensajes, las variables locales, las líneas de código y los cuerpos de respuesta. Las rutas de archivos y los nombres de funciones siguen visibles. Selecciona los demás campos de la aplicación según lo que puedas publicar, ya que la función no los oculta.

Para crear manejadores personalizados, el paquete exporta `JsonFormatter` y `PrettyFormatter` junto con las funciones de configuración y contexto anteriores. Para consultar las trazas y los eventos semánticos de Harness, continúa con [Observación](../a13n-harness/observation.md).

## Validación

Si trabajas con una copia local del repositorio, ejecuta las pruebas de registro desde su raíz:

```console
uv run --locked pytest packages/a13n-logging/tests
```

Logging se publica con independencia de Harness y Service. Consulta el [README del paquete](https://github.com/converge-ai-labs/agent-foundation/blob/main/packages/a13n-logging/README.md) y el [modelo de publicación](https://github.com/converge-ai-labs/agent-foundation/blob/main/spec/repository-model.md).
