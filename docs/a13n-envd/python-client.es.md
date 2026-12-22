---
title: Cliente EIP de Python
description: Usa a13n-envd-client en Python para conectar dispositivos Envd, negociar sesiones EIP, transmitir archivos y salidas de procesos e invocar métodos RPC generados.
---

Usa `a13n-envd-client` si implementas un proveedor de entornos u otra integración EIP de confianza. El cliente gestiona la conexión al dispositivo, los ámbitos de sesión y las operaciones del protocolo. Si desarrollas una aplicación de agentes, empieza por los [proveedores de entornos](../environments/index.md), que adaptan estas operaciones a Harness.

El host prepara el destino: instala e inicia Envd, proporciona las credenciales y conserva el estado del destino. En WebSocket inverso también acepta y autentica la conexión. El cliente de bajo nivel toma el control cuando el transporte está disponible.

## Instalar

Usa Python 3.13 o posterior:

```console
uv add a13n-envd-client
```

Usa versiones coincidentes del cliente y del daemon nativo para imágenes personalizadas y endpoints remotos. Para los ejemplos desde el código fuente, usa el archivo de bloqueo del repositorio y el daemon compilado a partir de la misma revisión.

Durante la inicialización, el cliente y el daemon intercambian sus capacidades. La interoperabilidad depende de los esquemas de comunicación y de los métodos que anuncia el daemon. El cliente usa el espacio de nombres de Python generado `eip.v1` y el perfil de tramas de datos binarios `1`. EIP `1.0` identifica el esquema de origen; el cliente y el daemon no negocian ni comparan ese identificador. En Linux, `sandbox.mode: filesystem` requiere que el destino admita Landlock ABI 3 o superior.

## Conectar con un daemon HTTP existente

Con el daemon HTTP en ejecución, establece `ENVD_ENDPOINT` en su origen raíz (por ejemplo, `https://sandbox.example:8080`; el cliente añade `/eip/control`), `ENVD_CREDENTIAL` en la credencial emitida por el host y `ENVD_DEVICE_ID` en la identidad esperada. A continuación, ejecuta:

```python
import asyncio
import os

from a13n_envd_client import EIPDeviceConnection, HttpTransport
from a13n_envd_client.eip.v1 import SessionConfiguration


async def main() -> None:
    transport = HttpTransport(
        endpoint=os.environ["ENVD_ENDPOINT"],
        credential=os.environ["ENVD_CREDENTIAL"],
    )
    device = await EIPDeviceConnection.initialize(
        transport, expected_device_id=os.environ["ENVD_DEVICE_ID"],
    )
    async with device:
        info = await device.describe()  # Discovery does not open a Session.
        print(info.device_id, info.default_working_directory)
        async with await device.open_session(
            configuration=SessionConfiguration(
                working_directory=info.default_working_directory,
            ),
            required_methods=("file.read_text",),
        ) as session:
            print(session.session_id, session.descriptor.working_directory)



if __name__ == "__main__":
    asyncio.run(main())
```

El ejemplo inicializa el dispositivo, consulta su directorio predeterminado y abre una sesión en ese directorio. La inicialización comprueba la identidad y lee el descriptor del dispositivo sin abrir una sesión. `open_session()` crea un ámbito independiente con un directorio de trabajo fijo y devuelve el control después de comprobar que esté listo.

Al salir del contexto interno se cierra esa sesión. Al salir del contexto del dispositivo se cierran las sesiones que controla y el transporte. El daemon externo y los archivos del dispositivo siguen disponibles para el host que los administra.

## Elegir un transporte

Elige el canal que haya preparado tu host:

| Transporte                                    | Qué proporcionar                                                  | Responsabilidad y restricciones                                                                                         |
| --------------------------------------------- | ----------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `StdioTransport(reader, writer, process=...)` | Flujos de asyncio controlados por el proceso padre                | Control EIP y tramas binarias multiplexados en tuberías de confianza                                                    |
| `StdioTransport.from_process(process)`        | Un subproceso asyncio ya iniciado con stdin y stdout por tuberías | El host gestiona la política de arranque, el directorio de ejecución obligatorio, el drenaje de stderr y el aislamiento |
| `HttpTransport(endpoint, credential, ...)`    | URL base del daemon y credencial de conexión                      | Solicitudes autenticadas y flujos de transferencia en bruto; el cliente administra su propio pool HTTP                  |
| `AcceptedWebSocketTransport(connection, ...)` | `WebSocketConnection` ya aceptada y autenticada                   | Requiere `eip.v1` negociado; no escucha, inicia ni autentica el cambio de protocolo                                     |

HTTP y stdio admiten por defecto 16 MiB por solicitud y respuesta de control (`max_request_bytes` y `max_response_bytes`). `AcceptedWebSocketTransport` admite 1 MiB para cada uno. El valor predeterminado de `max_transfer_frame_bytes` es 1 MiB para los tres transportes. Usa valores positivos; la negociación puede reducirlos a los límites del descriptor. La disponibilidad de los métodos se comprueba aparte.

### Opciones HTTP

| Opción                                    | Predeterminado            | Significado                                                                                                                                |
| ----------------------------------------- | ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `verify`                                  | `True`                    | Verificación TLS; acepta un contexto SSL o una ruta a la CA. `False` explícito desactiva la verificación de certificados y nombre del host |
| `request_timeout`                         | `30.0` segundos           | Tiempos de espera de conexión y solicitud; la espera de lectura de control tiene en cuenta el tiempo de la operación                       |
| `allow_plaintext_private_link`            | `False`                   | Permite optar por HTTP sin cifrar en enlaces privados compatibles del proveedor                                                            |
| `max_request_bytes`, `max_response_bytes` | `16777216` bytes cada uno | Límites de solicitud y respuesta de control                                                                                                |
| `max_transfer_frame_bytes`                | `1048576` bytes           | Límite por trama de transferencia                                                                                                          |

Las conexiones HTTPS respetan `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY` y sus equivalentes en minúsculas mediante `httpx2`. Trata el proxy del operador del despliegue como infraestructura de enrutamiento de confianza. El bucle local sin cifrar y los enlaces privados compatibles del proveedor conectan directamente para mantener las credenciales en el enlace previsto. Las redirecciones están deshabilitadas.

Configura TLS con `verify`: `SSL_CERT_FILE` y `SSL_CERT_DIR` no seleccionan las raíces de confianza de este transporte. `normalize_http_endpoint()` comprueba la misma política de URL sin conectarse. [Envd remoto](../environments/remote-envd.md) explica los orígenes admitidos, TLS y la responsabilidad sobre las credenciales.

Si escribes un adaptador para WebSocket ya aceptado, implementa `subprotocol` y los métodos asíncronos `send`, `recv`, `close` y `wait_closed`. Autentica la conexión antes de entregarla al transporte. Convierte las desconexiones del framework en `EOFError` u `OSError` e implementa `wait_closed` sin consumir los mensajes que necesita el bucle `recv` del transporte.

## Responsabilidades del dispositivo y de la sesión

Mantén una `EIPDeviceConnection` abierta mientras algún adaptador use sus sesiones. Inicialízala con el transporte y `expected_device_id`. Usa `expected_device_id=None` únicamente durante el registro inicial explícito. Conserva la identidad devuelta y compruébala al volver a conectar.

La inicialización admite además nombre y versión del cliente, `initialization_timeout=10.0`, `request_timeout=None` y `max_in_flight=32` por sesión. Los métodos del dispositivo separan la exploración de la ejecución:

- `descriptor` lee los datos del dispositivo guardados en caché; `describe()` obtiene una vista actual. Ambos exponen información del sistema, estilo de rutas, directorio predeterminado y disponibilidad de exploración de directorios.
- `metrics()` lee la última muestra en caché cuando el dispositivo anuncia `device.metrics`. No abre sesiones ni inicia la recopilación. `sample` permanece en `None` hasta que termina la primera recopilación. Consulta [Monitoreo y significado de las muestras](monitoring.md#system-information-and-resource-monitoring).
- `list_directories(DirectoryListParams(...))` enumera un nivel de directorios con una ruta absoluta, desplazamiento, límite, ID de dispositivo esperado y generación. No abre una sesión.
- `open_session(configuration=None, required_methods=(), readiness_timeout=10.0)` crea una sesión nueva. Si se omite la configuración, el cliente envía una configuración vacía y hereda los valores de arranque. Usa `SessionConfiguration` para seleccionar directorio de trabajo, sandbox, modo de salida de red, ciclo de vida y comandos disponibles dentro de los permisos del despliegue. Pasa `configuration.egress` cuando la sesión esté en modo controlado; los modos heredado y denegado lo rechazan. `required_methods` verifica si el daemon anuncia esos métodos. Los permisos efectivos dependen del límite de ejecución.
- `attach_session(descriptor, owner_epoch=None)` retoma el control de esa misma sesión antes de su vencimiento y dentro de la misma generación del dispositivo. Por defecto, la época es la del descriptor guardado más uno. Los hosts con varios responsables concurrentes de la recuperación deben asignar y guardar una época más reciente bajo su bloqueo de ejecución. Las operaciones y transferencias no se reproducen ni se reanudan.
- `close()` cierra las sesiones bajo control local y después la conexión física.

Cada sesión posee su `client` generado, sus transferencias, comandos y salidas, y su espacio de nombres de confirmaciones. Su identidad, generación y directorio de trabajo son fijos. Las sesiones pueden ejecutarse en paralelo en todos los transportes. Un mismo ID de operación en distintas sesiones identifica evidencias distintas.

Usa `EIPSession.describe()` y `readiness(timeout=10.0)` para inspeccionar la sesión y `open_reader()`, `open_writer()`, `open_output()` u `observe_computer()` como funciones auxiliares de recursos. El cliente mantiene viva la sesión mientras esté abierta. `close()` y `abort()` dejan intactos tanto el transporte prestado como las demás sesiones. `abort()` intenta cerrar con un plazo acotado; las operaciones inciertas aún se deben conciliar.

Pasa `SessionLifecyclePolicy(idle_timeout_ms=3600000, max_lifetime_ms=None)` en `SessionConfiguration.lifecycle` para seleccionar la política de retención inmutable de la sesión. El dispositivo aplica una hora de inactividad por defecto y ninguna duración máxima. `EIPSession.detach()` deja de mantener viva la sesión, libera la vinculación y renueva el plazo de inactividad. Conserva comandos nativos, salida y evidencias. Guarda el descriptor antes de desvincularte para poder volver a conectarte. El cierre explícito destruye esos recursos. Reiniciar el daemon o dejar vencer la sesión vuelve inaccesibles los recursos anteriores.

Si se desconoce el resultado de `process.start`, invoca el método generado `process_resolve_start` con `ProcessResolveStartParams(context=..., target_operation_id=...)`. Consulta el inicio original sin volver a ejecutar el comando. Una consulta correcta devuelve el identificador y la confirmación originales con el estado actual del proceso. Si no hay evidencia, el resultado sigue siendo incierto.

Actualizar el descriptor puede reducir el conjunto de métodos y los límites. Una respuesta que indica que la sesión no está lista o un error de protocolo local la inhabilita. Un transporte corrupto o perdido termina todos los ámbitos locales de la conexión.

## Leer y escribir archivos binarios

Pasa rutas absolutas en el **espacio de nombres de archivos del dispositivo** (por ejemplo, `/work/report.txt` en POSIX o `/C:/work/report.txt` y `/UNC/server/share/report.txt` en Windows). Los alias de montaje y las rutas virtuales agregadas pertenecen a la capa de entornos de Harness. El directorio de trabajo ofrece un valor predeterminado y la cuenta de ejecución y el límite configurado determinan el acceso.

Con una sesión lista, los métodos requeridos y acceso al sistema de archivos, escribe y lee un archivo:

```python
from a13n_envd_client.eip.v1 import EIPPath

path = EIPPath(path="/work/report.txt")

async with session.open_writer(path, mode="upsert") as writer:
    await writer.write(b"Hello from EIP\n")
    committed = await writer.commit()

async with session.open_reader(path) as reader:
    async for chunk in reader:
        print(chunk.decode("utf-8"), end="")
    completion = reader.completion
```

El ejemplo escribe bytes ASCII. Para un flujo UTF-8 arbitrario, usa un decodificador incremental, ya que un bloque puede terminar en medio de un carácter. Envía las transferencias grandes a un destino con capacidad acotada para mantener predecible el uso de memoria.

### Lector

`open_reader(path, byte_range=None, transfer_timeout_ms=None)` devuelve un contexto `EIPFileReader` al que puedes entrar una sola vez. Vincula la transferencia, valida los desplazamientos y las sumas de comprobación y cierra el lector con evidencia tipada de finalización. Consulta `opened` para ver el resultado de la apertura y `open_context` para el contexto de la operación. `completion` queda disponible cuando se obtiene evidencia terminal.

### Escritor

`open_writer(path, mode=..., executable=None, transfer_timeout_ms=None)` devuelve un contexto temporal `EIPFileWriter` al que puedes entrar una sola vez. Pasa un `FileWriteMode` generado o su valor de cadena. `write()` acepta bytes, bytearray o memoryview, aplica los límites de transferencia y divide los bloques según el tamaño de trama negociado.

> [!IMPORTANT]
> Invoca `await writer.commit()` para publicar el archivo. Si sales del contexto sin confirmarlo con éxito, se descartan los datos temporales. La confirmación sella el flujo, verifica SHA-256 y el recuento de bytes y después invoca la operación de confirmación del daemon.

Consulta `opened`, `transferred_bytes`, `open_context`, `commit_context` y el `result` posterior a la confirmación para obtener evidencias. Conserva el ID de la operación de confirmación si podrías necesitar recuperarla. Una confirmación ya enviada puede completarse después de que venza el tiempo de espera local; la cancelación puede indicarla como activa o ya completada.

## Leer la salida retenida de un proceso

Usa `open_output(reference, start_offset=0, observed=None)` para leer la salida retenida sin depender de un identificador de proceso activo. La referencia acepta el tipo generado o una cadena. `observed` puede contener un `OutputInfo` previo que corresponda a esa referencia.

```python
reader = session.open_output(output_reference)
while not reader.eof:
    page = await reader.read_page(wait_ms=1000)
    consume_bytes(page.data)
    # Persist offsets only under the Host's own output-retention policy.
```

Proporciona `output_reference` y `consume_bytes` desde tu aplicación. Cada `EIPOutputPage` contiene `start_offset`, `next_offset`, `data`, `output` y `eof`. El lector expone su referencia, el desplazamiento, la última información de salida y el estado de EOF. La iteración asíncrona entrega bloques no vacíos y espera en lecturas paginadas de un segundo.

El lector comprueba la identidad de referencia, la continuidad de los desplazamientos, el avance monótono de los contadores y la finalización, la inmutabilidad del prefijo de vista previa y los recuentos finales de bytes. La evidencia inválida inhabilita la sesión con un error de protocolo. EOF indica que el productor terminó y que se alcanzó el final retenido. Para saber si se retuvieron todos los bytes producidos, consulta `OutputInfo.content_complete` y los contadores de producción y retención.

## Transmitir una pantalla

Usa `session.open_screen_stream()` en una sesión que anuncie ambos métodos de transmisión de pantalla. Se usa por defecto la pantalla principal; pasa `target_id` para elegir otra. Itera sobre valores `ScreenFrame` para leer los bytes `jpeg` de cada cuadro y sus campos `width`, `height`, `sequence` y `captured_at_ms`. Al salir del contexto se detiene la captura y se libera el lector.

```python
async with session.open_screen_stream(max_dimension=1280, min_interval_ms=1000) as stream:
    async for frame in stream:
        print(frame.sequence, frame.width, frame.height)
```

Por defecto, el flujo omite las capturas sin cambios entre actualizaciones periódicas. Pasa `diff_skip=False` para emitir todas las capturas.

## Tiempos de espera, cancelación y confirmaciones

Asigna un `EIPCallContext` a cada operación lógica. Su ID de operación tiene entre 1 y 128 caracteres y es distinto del ID de la solicitud JSON-RPC. El campo opcional `timeout_ms` es un uint64 positivo. Conserva la misma identidad al conciliar una operación según las reglas de confirmación y reproducción del método.

`timeout_ms` explícito fija el plazo de la operación. La admisión local tiene su propio plazo y la espera de la respuesta admite el plazo de la operación más el margen del coordinador: 30 segundos si no se configura un tiempo de espera para la solicitud. Una operación de 60 segundos con ese margen puede esperar 90 segundos por la respuesta. Si no hay plazo para la operación, se aplica el tiempo de espera configurado para la solicitud. La inicialización y la comprobación de disponibilidad conservan sus propios plazos.

Tras cancelar, perder la conexión o agotar el tiempo de espera local, inspecciona una mutación ya enviada antes de decidir cómo continuar. Usa `receipt.get`, una reproducción permitida por el método y por el intervalo de retención de evidencia, o la inspección del estado nativo. El cliente no repite automáticamente operaciones ambiguas. `operation.cancel` solicita la terminación; inspecciona el recurso de destino para confirmar su estado final.

Las integraciones de transporte personalizadas usan `RequestCoordinator` para el lector único del dispositivo, la correlación y la admisión acotada, y `SessionRequester` para las operaciones y transferencias del ámbito de sesión. Las solicitudes enviadas que abandona el invocador conservan su correlación y capacidad hasta una respuesta o un evento terminal del transporte. Si el invocador cancela, una escritura compartida en stdio sigue en curso. Las integraciones habituales usan `EIPSession` y su cliente generado, que se apoyan en estas primitivas.

## Referencia de errores

Usa la excepción y la evidencia que contiene para distinguir el estado local, un fallo de transporte y un error correlacionado del daemon:

| Excepción                 | Significado o evidencia                                                                       |
| ------------------------- | --------------------------------------------------------------------------------------------- |
| `EIPClientError`          | Error base del cliente                                                                        |
| `EIPProtocolError`        | Tramas, correlación o evidencias de protocolo inválidas                                       |
| `EIPTransportError`       | El transporte falló antes de devolver una respuesta correlacionada válida                     |
| `EIPTransportClosedError` | Transporte cerrado, quizá con solicitudes en curso                                            |
| `EIPConnectionError`      | Fallo de conexión o intercambio; consulta la confirmación de la operación antes de reintentar |
| `EIPRequestTimeoutError`  | Venció la espera local; consulta `dispatched`                                                 |
| `EIPMethodError`          | Error EIP válido y correlacionado; consulta `error` tipado                                    |
| `EIPSessionStateError`    | Estado local de sesión o función auxiliar inválido, o método no disponible                    |
| `EIPTransferError`        | Reinicio o fallo de transferencia, con `status` y `offset` como evidencia opcional            |

Los transportes personalizados implementan `EIPTransport` e intercambian valores `ControlFrame` o `DataFrame` binarios generados mediante `EIPTransportFrame`. Conserva el formato de tramas, los límites de tamaño, la serialización y el ciclo de vida. El host sigue a cargo del aprovisionamiento.

## Referencia de métodos generados

Importa los modelos de parámetros y resultados, enumeraciones, códecs, `EIP_PROTOCOL_VERSION` y `EIPClient` de bajo nivel desde `a13n_envd_client.eip.v1`. La tabla sigue los metadatos `METHODS` de ese módulo. El IDL y el generador son la fuente de las definiciones en el protocolo; si cambian los esquemas, actualiza el IDL y vuelve a generar los módulos del cliente.

Consulta el descriptor inicializado antes de invocar un método. La disponibilidad del método generado en Python y su anuncio por parte del daemon configurado se comprueban por separado.

Las lecturas nativas de accesibilidad que aparecen a continuación usan la clase de reproducción `active_only`. Las mutaciones nativas usan los métodos exactos `computer.ax_*`, `computer.uia_*` y `computer.atspi_*` con parámetros tipados y un `AccessibilityMutationResult`; todas usan `terminal_evidence`. El mapa `METHODS` generado enumera cada operación exacta, incluidas 19 mutaciones AX, 32 UIA y 30 AT-SPI. Comprueba el inventario de métodos negociado antes de invocarlas.

| Método EIP                     | Método Python                  | Parámetros                        | Resultado                         | Clase de reproducción |
| ------------------------------ | ------------------------------ | --------------------------------- | --------------------------------- | --------------------- |
| `browser.describe`             | `browser_describe`             | `BrowserDescribeParams`           | `BrowserState`                    | `ledger_external`     |
| `browser.open_cdp`             | `browser_open_cdp`             | `BrowserOpenCdpParams`            | `BrowserState`                    | `ledger_external`     |
| `browser.prepare`              | `browser_prepare`              | `BrowserPrepareParams`            | `BrowserState`                    | `ledger_external`     |
| `browser.stop`                 | `browser_stop`                 | `BrowserStopParams`               | `BrowserState`                    | `ledger_external`     |
| `computer.a11y_describe`       | `computer_a11y_describe`       | `ComputerA11yDescribeParams`      | `AccessibilityDescription`        | `active_only`         |
| `computer.a11y_find`           | `computer_a11y_find`           | `ComputerA11yFindParams`          | `AccessibilityTree`               | `active_only`         |
| `computer.a11y_inspect`        | `computer_a11y_inspect`        | `ComputerA11yInspectParams`       | `AccessibilityTree`               | `active_only`         |
| `computer.a11y_range`          | `computer_a11y_range`          | `ComputerA11yRangeParams`         | `AccessibilityRangeResult`        | `active_only`         |
| `computer.a11y_range_read`     | `computer_a11y_range_read`     | `ComputerA11yRangeReadParams`     | `AccessibilityRangeResult`        | `active_only`         |
| `computer.a11y_read`           | `computer_a11y_read`           | `ComputerA11yReadParams`          | `AccessibilityContent`            | `active_only`         |
| `computer.a11y_roots`          | `computer_a11y_roots`          | `ComputerA11yRootsParams`         | `AccessibilityTree`               | `active_only`         |
| `computer.read_clipboard`      | `computer_read_clipboard`      | `ComputerReadClipboardParams`     | `ComputerReadClipboardResult`     | `active_only`         |
| `computer.write_clipboard`     | `computer_write_clipboard`     | `ComputerWriteClipboardParams`    | `ComputerWriteClipboardResult`    | `terminal_evidence`   |
| `computer.describe`            | `computer_describe`            | `ComputerDescribeParams`          | `ComputerDescribeResult`          | `active_only`         |
| `computer.observe`             | `computer_observe`             | `ComputerObserveParams`           | `ComputerObserveResult`           | `active_only`         |
| `computer.zoom`                | `computer_zoom`                | `ComputerZoomParams`              | `ComputerZoomResult`              | `active_only`         |
| `computer.close_observation`   | `computer_close_observation`   | `FileReaderCloseParams`           | `FileReaderCloseResult`           | `active_only`         |
| `computer.open_screen_stream`  | `computer_open_screen_stream`  | `ComputerOpenScreenStreamParams`  | `ComputerOpenScreenStreamResult`  | `active_only`         |
| `computer.close_screen_stream` | `computer_close_screen_stream` | `ComputerCloseScreenStreamParams` | `ComputerCloseScreenStreamResult` | `active_only`         |
| `computer.click`               | `computer_click`               | `ComputerClickParams`             | `ComputerActionResult`            | `terminal_evidence`   |
| `computer.move`                | `computer_move`                | `ComputerMoveParams`              | `ComputerActionResult`            | `terminal_evidence`   |
| `computer.drag`                | `computer_drag`                | `ComputerDragParams`              | `ComputerActionResult`            | `terminal_evidence`   |
| `computer.scroll`              | `computer_scroll`              | `ComputerScrollParams`            | `ComputerActionResult`            | `terminal_evidence`   |
| `computer.type_text`           | `computer_type_text`           | `ComputerTypeTextParams`          | `ComputerActionResult`            | `terminal_evidence`   |
| `computer.press_keys`          | `computer_press_keys`          | `ComputerPressKeysParams`         | `ComputerActionResult`            | `terminal_evidence`   |
| `device.describe`              | `device_describe`              | `DeviceDescribeParams`            | `DeviceDescribeResult`            | `ledger_external`     |
| `device.metrics`               | `device_metrics`               | `DeviceMetricsParams`             | `DeviceMetricsResult`             | `ledger_external`     |
| `directory.list`               | `directory_list`               | `DirectoryListParams`             | `DirectoryListResult`             | `ledger_external`     |
| `egress.update`                | `egress_update`                | `EgressUpdateParams`              | `EgressUpdateResult`              | `ledger_external`     |
| `environment.describe`         | `environment_describe`         | `EnvironmentDescribeParams`       | `EnvironmentDescribeResult`       | `active_only`         |
| `environment.readiness`        | `environment_readiness`        | `EnvironmentReadinessParams`      | `EnvironmentReadinessResult`      | `active_only`         |
| `file.abort_writer`            | `file_abort_writer`            | `FileWriterAbortParams`           | `FileWriterAbortResult`           | `active_only`         |
| `file.close_reader`            | `file_close_reader`            | `FileReaderCloseParams`           | `FileReaderCloseResult`           | `active_only`         |
| `file.commit_writer`           | `file_commit_writer`           | `FileWriterCommitParams`          | `FileWriterCommitResult`          | `terminal_evidence`   |
| `file.copy`                    | `file_copy`                    | `FileCopyParams`                  | `FileCopyResult`                  | `terminal_evidence`   |
| `file.discover_documents`      | `file_discover_documents`      | `FileDiscoverDocumentsParams`     | `FileDiscoverDocumentsResult`     | `active_only`         |
| `file.find`                    | `file_find`                    | `FileFindParams`                  | `FileFindResult`                  | `active_only`         |
| `file.list`                    | `file_list`                    | `FileListParams`                  | `FileListResult`                  | `active_only`         |
| `file.mkdir`                   | `file_mkdir`                   | `FileMkdirParams`                 | `FileMkdirResult`                 | `terminal_evidence`   |
| `file.move`                    | `file_move`                    | `FileMoveParams`                  | `FileMoveResult`                  | `terminal_evidence`   |
| `file.open_reader`             | `file_open_reader`             | `FileReaderOpenParams`            | `FileReaderOpenResult`            | `active_only`         |
| `file.open_writer`             | `file_open_writer`             | `FileWriterOpenParams`            | `FileWriterOpenResult`            | `active_only`         |
| `file.patch_text`              | `file_patch_text`              | `FilePatchTextParams`             | `FilePatchTextResult`             | `terminal_evidence`   |
| `file.read_text`               | `file_read_text`               | `FileReadTextParams`              | `FileReadTextResult`              | `active_only`         |
| `file.remove`                  | `file_remove`                  | `FileRemoveParams`                | `FileRemoveResult`                | `terminal_evidence`   |
| `file.search`                  | `file_search`                  | `FileSearchParams`                | `FileSearchResult`                | `active_only`         |
| `file.stat`                    | `file_stat`                    | `FileStatParams`                  | `FileStatResult`                  | `active_only`         |
| `file.tree`                    | `file_tree`                    | `FileTreeParams`                  | `FileTreeResult`                  | `active_only`         |
| `file.write_text`              | `file_write_text`              | `FileWriteTextParams`             | `FileWriteTextResult`             | `terminal_evidence`   |
| `initialize`                   | `initialize`                   | `InitializeParams`                | `InitializeResult`                | `ledger_external`     |
| `operation.cancel`             | `operation_cancel`             | `OperationCancelParams`           | `OperationCancelResult`           | `active_only`         |
| `output.read`                  | `output_read`                  | `OutputReadParams`                | `OutputReadResult`                | `active_only`         |
| `output.release`               | `output_release`               | `OutputReleaseParams`             | `OutputReleaseResult`             | `terminal_evidence`   |
| `port.inspect`                 | `port_inspect`                 | `PortInspectParams`               | `PortInspectResult`               | `active_only`         |
| `port.wait`                    | `port_wait`                    | `PortWaitParams`                  | `PortWaitResult`                  | `active_only`         |
| `process.close_stdin`          | `process_close_stdin`          | `ProcessCloseStdinParams`         | `ProcessCloseStdinResult`         | `terminal_evidence`   |
| `process.inspect`              | `process_inspect`              | `ProcessInspectParams`            | `ProcessInspectResult`            | `active_only`         |
| `process.kill`                 | `process_kill`                 | `ProcessKillParams`               | `ProcessKillResult`               | `terminal_evidence`   |
| `process.release`              | `process_release`              | `ProcessReleaseParams`            | `ProcessReleaseResult`            | `terminal_evidence`   |
| `process.resolve_start`        | `process_resolve_start`        | `ProcessResolveStartParams`       | `ProcessStartResult`              | `active_only`         |
| `process.signal`               | `process_signal`               | `ProcessSignalParams`             | `ProcessSignalResult`             | `terminal_evidence`   |
| `process.start`                | `process_start`                | `ProcessStartParams`              | `ProcessStartResult`              | `terminal_evidence`   |
| `process.wait`                 | `process_wait`                 | `ProcessWaitParams`               | `ProcessWaitResult`               | `active_only`         |
| `process.write_stdin`          | `process_write_stdin`          | `ProcessWriteStdinParams`         | `ProcessWriteStdinResult`         | `terminal_evidence`   |
| `receipt.get`                  | `receipt_get`                  | `ReceiptGetParams`                | `ReceiptGetResult`                | `active_only`         |
| `session.attach`               | `session_attach`               | `SessionAttachParams`             | `SessionOpenResult`               | `ledger_external`     |
| `session.close`                | `session_close`                | `SessionCloseParams`              | `SessionCloseResult`              | `ledger_external`     |
| `session.detach`               | `session_detach`               | `SessionDetachParams`             | `SessionDetachResult`             | `ledger_external`     |
| `session.keepalive`            | `session_keepalive`            | `SessionKeepaliveParams`          | `SessionKeepaliveResult`          | `ledger_external`     |
| `session.open`                 | `session_open`                 | `SessionOpenParams`               | `SessionOpenResult`               | `ledger_external`     |
| `shell.exec`                   | `shell_exec`                   | `ShellExecParams`                 | `ShellExecResult`                 | `terminal_evidence`   |

Consulta el esquema de un modelo de solicitud para ver los campos exactos y las restricciones de validación:

```python
from a13n_envd_client.eip.v1 import FileReadTextParams, METHODS

schema = FileReadTextParams.model_json_schema()
assert "context" in schema["properties"]
assert "file.read_text" in METHODS
```

El [contrato de EIP](https://github.com/converge-ai-labs/agent-foundation/tree/main/spec/a13n-envd) explica los resultados, los plazos de las confirmaciones, la integridad de las transferencias y la compatibilidad. Aplica sus reglas de reproducción al recuperar una mutación incierta: un ID de operación nuevo significa trabajo nuevo.

## Validar y elegir una API de mayor nivel

Ejecuta las pruebas del cliente con las fixtures de protocolo desde una copia del repositorio:

```console
uv run --locked pytest packages/a13n-envd-client/tests
```

Estas pruebas cubren las tramas, las sesiones, los errores, las transferencias y la salida. Para la limpieza nativa y la disponibilidad del daemon, ejecuta las pruebas de integración de Envd. El host establece el sandbox externo. Elige [Local Envd](index.md#try-local-envd) para que el host inicie el proceso y configure la ejecución, o [Operaciones de entorno](../environments/operations.md) para las herramientas de aplicación.
