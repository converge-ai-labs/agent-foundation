---
title: Ejecutar comandos y observar procesos
sidebarTitle: Comandos y procesos
description: Ejecuta comandos de shell puntuales o inicia procesos en segundo plano con lectura de salida por páginas sin consumo, transmisión de stdin y control mediante señales.
---

Usa `environment.operations.shell` cuando necesites un resultado en primer plano con salida acotada. Usa `environment.operations.processes` para observar o controlar un comando entre llamadas. Esta página usa las API tipadas del proveedor. Las herramientas de Harness, como `shell_exec` y `shell_wait`, tienen sus propias firmas.

Antes de ejecutar un comando con Direct Local, autoriza el ejecutable o configura un perfil de shell. El inicio rápido de solo archivos deja los comandos desactivados. Los comandos se ejecutan con la cuenta de usuario del host y usan el directorio asignado como raíz de trabajo. Usa Local Envd o Docker si necesitas aislamiento del sistema operativo.

## Ejecutar un binario configurado

Con `a13n-harness` instalado en tu entorno de Python:

1. Guarda el siguiente programa como `command_example.py`.
2. Ejecuta `python command_example.py`.
3. Comprueba que aparezca `hello from command` y que la salida sea satisfactoria. El programa verifica el código de salida y el stdout capturado.

El programa autoriza el ejecutable de Python resuelto, asigna un directorio temporal a `/` y abre un ámbito de ejecución. Funciona localmente sin agente, red, contenedor ni cuenta de modelo:

```python
import asyncio
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness.providers.environment.builtins import select_builtin_environment_providers
from a13n_harness.environment.commands import ArgvCommand, CommandRequest
from a13n_harness.environment.retention import EnvironmentOutputPolicy


async def main() -> None:
    (direct_local,) = select_builtin_environment_providers(("direct_local",))
    with TemporaryDirectory(prefix="a13n-command-") as temporary:
        executable = str(Path(sys.executable).resolve())
        connector = direct_local.execution_connector(
            {
                "root": {"path": str(Path(temporary).resolve())},
                "allowed_executables": [executable],
            },
            environment_id="command-example",
        )
        async with await connector.open() as environment:
            shell = environment.operations.shell
            if shell is None:
                raise RuntimeError("Shell operations are unavailable")
            result = await shell.exec(
                CommandRequest(
                    command=ArgvCommand(
                        executable=executable,
                        arguments=("-c", "print('hello from command')"),
                    ),
                    cwd="/",
                    output_policy=EnvironmentOutputPolicy(
                        max_inline_bytes=4096,
                        max_output_bytes=4096,
                        overflow="fail",
                    ),
                )
            )
            assert result.status.exit_code == 0
            assert result.output.stdout.inline == b"hello from command\n"
            print(result.output.stdout.inline.decode(), end="")


asyncio.run(main())
```

Replica las tres decisiones del ejemplo: autoriza el ejecutable, elige su ruta de trabajo y fija una política de salida finita. `ArgvCommand` pasa la tupla de argumentos directamente, sin análisis del shell. Para usar tuberías u otra sintaxis del shell, configura un perfil y pasa su ID a `ShellCommand(profile_id=..., script=..., login=...)`.

## Campos de una solicitud de comando

| Campo             | Valor predeterminado o significado                                                                                             |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `command`         | `ArgvCommand` o `ShellCommand` obligatorio                                                                                     |
| `cwd`             | Ruta lógica de trabajo opcional en este entorno                                                                                |
| `environment`     | `CommandEnvironment(set={}, unset=())`; los cambios se comprueban contra la política del proveedor                             |
| `network`         | `configured`; `deny` solicita bloquear la red. Si el proveedor no puede hacerlo, rechaza el comando                            |
| `limits`          | `CommandLimits()` con límites opcionales de tiempo transcurrido, bytes de stdin, recuento de procesos, memoria y tiempo de CPU |
| `initial_stdin`   | Bytes opcionales que se proporcionan al arrancar                                                                               |
| `keep_stdin_open` | Falso; activa el campo si vas a escribir en stdin más adelante                                                                 |
| `output_policy`   | Límites finitos obligatorios de salida en línea y total, más política de desbordamiento                                        |

Establece `keep_stdin_open=True` antes de arrancar si piensas escribir en la entrada más adelante. Solicita solo límites compatibles con el proveedor. Los que no se admiten fallan antes de enviarse. E2B, por ejemplo, tiene tiempos de espera de solicitud y un TTL del sandbox, pero rechaza un límite de tiempo transcurrido por comando. Los límites numéricos solicitados deben ser positivos y finitos cuando corresponda.

Mantén los valores dentro de los límites comunes. Las claves de entorno deben ser no vacías, únicas entre las operaciones de asignación y eliminación, y no contener NUL ni `=`. Los valores tampoco pueden contener NUL. Una solicitud admite hasta 1024 entradas de entorno. Los valores del comando deben ser no vacíos y sin NUL, con hasta 1025 valores y 1 MiB de bytes codificados. La política del proveedor puede reducir estos límites.

## Iniciar, inspeccionar, esperar y liberar

Para un comando de larga duración, abre una ejecución y obtén su interfaz opcional `processes`:

1. Llama una sola vez a `start(request)` y conserva el identificador devuelto.
2. Lee la salida e inspecciona el estado mediante ese identificador. Usa un `wait` acotado cuando necesites observar la finalización.
3. Si la aplicación debe detener el comando, usa explícitamente una señal compatible o `kill`.
4. Libera la observación cuando termines. `release` desvincula la observación de la salida y permite que el proceso siga en segundo plano.

Usa únicamente acciones anunciadas por la ejecución:

| Método                                               | Comportamiento                                                                                                   |
| ---------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `start(request)`                                     | Devuelve `ProcessStartResult` con un identificador de proceso vinculado y una confirmación                       |
| `list(limit=...)`                                    | Exploración acotada si se admite; no adjunta la salida                                                           |
| `rebind(identity, output_policy=...)`                | Vincula explícitamente un proceso nativo retenido que reúna los requisitos, si se admite                         |
| `inspect(handle)`                                    | Lee el estado actual y los metadatos disponibles                                                                 |
| `wait(handle, condition=..., timeout_seconds=...)`   | Espera hasta `timeout_seconds` a `initial_terminal` o `tree_cleaned`. Si vence la espera, deja activo el proceso |
| `read_output(handle, ..., policy=...)`               | Observa stdout y stderr de forma acotada mediante cursores o desplazamientos explícitos                          |
| `write_stdin(handle, data, close_after_write=False)` | Escribe bytes e indica el recuento aceptado y el estado de la entrada                                            |
| `close_stdin(handle)`                                | Cierra la entrada sin leer la salida                                                                             |
| `signal(handle, "interrupt" or "terminate")`         | Control cooperativo cuando se admite                                                                             |
| `kill(handle)`                                       | Operación de terminación forzada independiente                                                                   |
| `release(handle)`                                    | Desvincula la observación de salida sin detener el proceso                                                       |

Distingue tres resultados: fin del comando, fin de la salida y limpieza del árbol de procesos. `initial_terminal` observa el estado terminal del comando; el árbol aún puede requerir limpieza. Comprueba, cuando estén disponibles, la fase, el motivo de terminación, el código de salida o la señal, las marcas de tiempo y el resultado de limpieza. Con estado `missing` o `unknown`, inspecciona el entorno antes de decidir si vuelves a iniciar el comando.

Usa sin cambios el identificador devuelto por el proveedor. `ProcessIdentity` identifica al proveedor, el entorno, la generación y el proceso nativo; el acceso sigue dependiendo de la ejecución actual. Usa `list` y `rebind` solo cuando se anuncien y no pases a las llamadas del proveedor referencias de proceso locales a una ejecución de Harness.

## Leer salida retenida

Configura `EnvironmentOutputPolicy` antes de iniciar el proceso. Requiere `max_inline_bytes` y `max_output_bytes` positivos, con el límite en línea menor o igual que el total, y `overflow="fail"`, `"truncate"` o `"retain"`. Usa esta política en las operaciones del entorno: `ToolOutputPolicy` tiene otras opciones de desbordamiento, entre ellas `spill`.

Lee la salida del proceso en páginas acotadas:

1. Invoca `read_output()` con cursores o desplazamientos de inicio independientes para stdout y stderr y con una política. Configura `wait_seconds` si la lectura debe esperar a que aparezca salida. Por defecto vale cero.
2. Coloca cada bloque devuelto en su `start_offset` y guarda el siguiente cursor del flujo. Las lecturas no consumen bytes; puedes volver a leer el mismo intervalo.
3. Verifica `available_start` y `available_end`, tipo de captura, cobertura, origen, recuentos de bytes omitidos y producidos e indicadores de finalización en `read_output()` para confirmar que se retuvo todo el flujo.

Usa la interfaz independiente `outputs` para leer o liberar una referencia de salida retenida. Pasa cada valor vinculado a la API que lo gestiona: el identificador de proceso, la referencia de salida y el cursor son distintos. `shell.exec` ordinario devuelve salida en línea acotada y libera sus recursos de retención antes de devolver el control.

Las observaciones de texto por SDK pueden tener totales de producción desconocidos o saltos de historial. Esperar más no recupera los bytes descartados ni restablece el cupo de observación. Escribe el registro en un archivo de la aplicación con una política de retención explícita si necesitas la salida completa más allá de ese cupo. Si se interrumpe la conexión o falta una observación, inspecciona el resultado del comando antes de decidir si vuelves a ejecutarlo.

## Puertos y ciclo de vida

Para esperar a que un servicio esté escuchando, usa la interfaz opcional `ports` si la ejecución la anuncia. Llama a `inspect(PortTarget(...))` para una observación o a `wait(target, desired="listening" or "not_listening", timeout_seconds=...)` para una espera acotada. `PortTarget` admite un puerto de 1 a 65 535 y una selección de dirección: `loopback` por defecto o `any` si se admite.

Envd permite observar puertos. Direct Local también lo permite cuando `allowed_ports` no está vacío, incluso en una ejecución de solo archivos. Direct Local comprueba únicamente los puertos autorizados de `127.0.0.1` y rechaza `address="any"`. Observar un puerto no expone el servicio ni crea un túnel público.

Cierra cada ámbito de ejecución tras usarlo. El cierre libera los recursos propios sin detener ni destruir el destino subyacente. Que los procesos sigan activos depende del backend. Separa la [recuperación del ciclo de vida](lifecycle.md) de la reproducción de comandos.
