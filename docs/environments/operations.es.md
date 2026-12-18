---
title: Archivos, comandos y límites de operación
sidebarTitle: Archivos, rutas y límites
description: Usa rutas unificadas, transmisión de archivos de texto y binarios, búsquedas glob y grep y políticas de salida acotadas con cualquier proveedor de entornos.
---

Usa las operaciones de entorno para leer y modificar archivos, ejecutar comandos y observar procesos desde Python. Empieza por el ejemplo completo de archivos del [inicio rápido](getting-started.md) y consulta esta página para elegir métodos e interpretar sus resultados.

## Familias de operaciones

Abre un conector y elige la interfaz correspondiente en `execution.operations`. Cada interfaz es opcional. El descriptor de la ejecución enumera las familias disponibles y sus acciones exactas.

| Familia   | Uso                                                     | Qué comprobar antes de usar el resultado                                                                       |
| --------- | ------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| Files     | Leer, escribir, enumerar, buscar y mover archivos       | Las reglas de rutas y los límites de acceso del proveedor                                                      |
| Shell     | Ejecutar un comando en primer plano con salida acotada  | Los ejecutables permitidos, la sintaxis del shell y los límites compatibles                                    |
| Processes | Iniciar, observar o controlar un comando entre llamadas | La compatibilidad de cada acción, incluida la exploración y las señales                                        |
| Outputs   | Leer stdout y stderr retenidos por desplazamiento       | Los intervalos disponibles y si la observación está completa                                                   |
| Ports     | Observar si un destino compatible está escuchando       | La dirección configurada y la lista de puertos permitidos                                                      |
| Computer  | Observar y operar un escritorio habilitado              | Los permisos explícitos de escritorio y los [requisitos de Computer Use en Envd](../a13n-envd/computer-use.md) |

`open()` del conector devuelve una ejecución con las familias anunciadas listas. Llama a `check_ready()` más adelante para una comprobación de solo lectura. Un fallo puede afectar a una familia y dejar las demás utilizables. La comprobación no repara el destino.

El modo de archivos y shell nativos cubre archivos, comandos, procesos y salida. Envd ofrece funciones adicionales como observación de puertos. Direct Local también permite activar la observación de puertos de bucle local con `allowed_ports`; consulta [Puertos y ciclo de vida](commands.md#ports-and-lifecycle).

## Rutas según la capa de ejecución

Usa el formato de ruta de la API que invoques:

| Proveedor          | Ejemplo de ruta de archivo                                    | Significado                                   |
| ------------------ | ------------------------------------------------------------- | --------------------------------------------- |
| Local o E2B nativo | `/hello.txt`                                                  | Ruta dentro de la raíz configurada            |
| Docker nativo      | `/workspace/hello.txt`                                        | Ruta del contenedor                           |
| Envd               | `/home/user/hello.txt`                                        | Ruta POSIX absoluta del dispositivo           |
| Envd en Windows    | `/C:/Users/example/hello.txt` o `/UNC/server/share/hello.txt` | Ruta absoluta de unidad o UNC del dispositivo |

Harness añade selección de montaje y resolución de rutas relativas sobre estas API de proveedor. Pasa rutas locales al proveedor cuando uses un operador de archivos de bajo nivel. Una ruta agregada de Harness solo sirve ahí si también cumple las reglas del proveedor.

Una raíz asignada delimita las rutas de archivos. No aísla los comandos permitidos a nivel del sistema operativo. En Envd, el directorio de trabajo fijo tampoco cambia el acceso a archivos: lo rigen el sandbox y el modo de salida de red con los que se inicia el dispositivo, dentro de los permisos que concede el host externo.

## Operaciones y herramientas de entorno

Usa las interfaces tipadas del proveedor cuando tu aplicación ejecute operaciones directamente. Para delegarlas a un agente, configura las entradas de ejecución de Harness y `DynamicEnvironmentCapability` como muestra [Usar entornos desde Harness](../a13n-harness/environments.md).

Harness proporciona nombres de montaje, enrutamiento, límites máximos de acceso, tiempos de espera de operación y agregación de estado. Para que el modelo disponga de herramientas de archivos y shell, combina el entorno montado con `DynamicEnvironmentCapability`. El proveedor se encarga de aplicar las operaciones que anuncia.

## Referencia de operaciones de archivos

Tras abrir la ejecución, obtén `execution.operations.files` y comprueba que esté disponible. Elige el método según la tarea:

| Método                                                                 | Entradas y resultado                                                                        |
| ---------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `read_text(path, line_offset=0, line_limit=200, max_line_length=2000)` | Texto, `lines_read`, `has_more` e indicación de líneas truncadas                            |
| `read_bytes(path, offset=0, length=None)`                              | Bytes dentro del límite de tamaño del proveedor                                             |
| `read_bytes_stream(path, chunk_size=65536)`                            | Iterador asíncrono para transferencia binaria; itera sin aplicar `await` al propio iterador |
| `write_bytes_stream(path, stream, mode=...)`                           | Iterable asíncrono de bytes, modo de escritura explícito y `FileWriteResult`                |
| `write_text(path, text, mode=...)`                                     | Modo de escritura explícito, bytes escritos y confirmación de mutación                      |
| `write_archive(path, FileArchive(...))`                                | Extrae un ZIP con manifiesto a un directorio que aún no existe                              |
| `batch(operations)`                                                    | Operaciones de archivos ordenadas con resultados en el mismo orden                          |
| `patch_text(path, patch)`                                              | Parche de texto y confirmación de los bloques aplicados                                     |
| `stat(path)`                                                           | Tipo, tamaño opcional y posibilidad de escritura                                            |
| `list(path, max_results=..., offset=0, include_hidden=False)`          | Entradas del nivel inmediato y `has_more`                                                   |
| `query(FileQueryRequest(...))`                                         | Metadatos seleccionados por patrón                                                          |
| `search_text(FileTextSearchRequest(...))`                              | Coincidencias de texto con números de línea y contexto que empiezan en uno                  |
| `mkdir(path, parents=False, exist_ok=False)`                           | Comportamiento explícito para directorios padre y existentes                                |
| `move(source, destination, replace=False)`                             | Movimiento dentro del mismo entorno                                                         |
| `copy(source, destination, replace=False)`                             | Copia dentro del mismo entorno con recuento de bytes copiados                               |
| `remove(path, recursive=False)`                                        | Política explícita de eliminación recursiva                                                 |

Al escribir, elige `create` para un archivo nuevo, `replace` para uno existente, `upsert` para cualquiera de los dos casos, o `append` para añadir al final. El modo es obligatorio. `copy` y `move` operan dentro del mismo entorno. La copia entre montajes corresponde al host o a la capa agregada.

Para una secuencia corta de cambios, pasa operaciones `FileStatOperation`, `FileMkdirOperation`, `FileWriteTextOperation` o `FileRemoveOperation` a `batch`. Un lote acepta hasta 128 operaciones y 64 KiB de JSON en un mismo ámbito de archivos. Las escrituras por lote admiten `create`, `replace` y `upsert`; para añadir al final, usa una llamada individual. Las operaciones de consulta y eliminación admiten `missing_ok=True`. La ejecución se detiene con el primer error y conserva las operaciones completadas. Inspecciona esos efectos antes de continuar: un fallo o una cancelación no revierten ni repiten operaciones.

Para un directorio de archivos, construye `FileArchive(content=zip_bytes, entries=(("SKILL.md", size),), root="")` con rutas relativas y tamaños descomprimidos. `root` selecciona un prefijo opcional dentro del ZIP. Extrae en un directorio nuevo con `write_archive` y publica el candidato completo con un `move` aparte. La extracción solo escribe contenido de archivos normales, sin copiar enlaces ni permisos del archivo comprimido. Una implementación de `FileOperator` personalizada debe proporcionar `batch` y `write_archive`.

Para lecturas y búsquedas acotadas:

1. Establece el límite de resultados requerido: `max_results` para `FileQueryRequest` o `max_matches` para `FileTextSearchRequest`. Ambas solicitudes requieren también `root` y `pattern`.
2. Elige los filtros de exploración. Las consultas son recursivas por defecto. Ambas solicitudes excluyen entradas ocultas y usan `ignore_mode="none"`. Selecciona `"git"` para aplicar las exclusiones del repositorio. La búsqueda de texto usa `include="**/*"` por defecto.
3. Lee `has_more`. Avanza el desplazamiento de la solicitud según el recuento de entradas o coincidencias devueltas, o según `lines_read` para las lecturas de texto. Mantén estables los filtros y el sistema de archivos entre páginas.
4. Verifica si se truncaron datos antes de considerar que el texto está completo. La búsqueda de texto usa por defecto un límite de 64 MiB por archivo y 2000 caracteres por línea, con hasta 20 líneas de contexto. Si se definen, `max_matches_per_file` y `max_files` deben ser positivos.

Para ejecutar comandos, continúa con [Ejecutar comandos y observar procesos](commands.md).

## Patrones de búsqueda de archivos

Usa la misma sintaxis de rutas para las consultas de archivos y los filtros `include` de búsqueda de texto en Local, Docker y E2B nativos, y en Envd:

| Patrón                     | Selección                                                          |
| -------------------------- | ------------------------------------------------------------------ |
| `*.py`                     | Nombres base de Python a cualquier profundidad recorrida           |
| `/*.py`                    | Nombres de Python inmediatamente debajo de la raíz seleccionada    |
| `src/*.py`                 | Nombres de Python en el nivel directo de `src`                     |
| `{src,tests}/**/*.{py,rs}` | Archivos Python o Rust debajo de cualquiera de los dos directorios |

Usa un segmento completo `**` para la recursividad. Los grupos entre llaves admiten dos o más alternativas no vacías sin anidamiento y se expanden a un máximo de 256 patrones. Cada patrón puede ocupar hasta 16 KiB. No se aplica la expansión de shell de escapes con barra invertida ni de intervalos numéricos.

La búsqueda de texto en la API de entornos usa por defecto coincidencia literal y distingue mayúsculas de minúsculas. `grep` para modelos de Harness usa `regex=true` por defecto. Elige `regex=false` para fragmentos de código literales y `case_sensitive=false` cuando corresponda. Las expresiones regulares portables usan literales, clases, agrupaciones, alternativas, anclas y cuantificadores. Local, Docker y E2B nativos usan `re` de Python. Envd usa `regex` de Rust, que rechaza las aserciones de contexto y las referencias hacia atrás. Las extensiones específicas y algunos casos de Unicode pueden diferir entre motores.

Un resultado vacío es válido. Un patrón inválido devuelve `environment_request_invalid` con un campo, un motivo y una sugerencia de corrección. Acota la raíz y el filtro de inclusión antes de elevar los límites. Un límite de coincidencias por archivo acota las de ese archivo. Si se supera el máximo de archivos elegibles que pueden examinarse, se emite un error de límite para que el truncamiento sea explícito.

## Tiempos de espera y límites de comandos

Elige un tiempo de espera para acotar cuánto esperará la aplicación a una observación. Elige un límite de comando compatible para detener la ejecución al vencer un plazo. Por ejemplo, E2B tiene un TTL de sandbox y plazos de solicitudes del SDK, pero rechaza `limits.wall_time_seconds` por comando antes de iniciarlo.

Continúa leyendo desde los desplazamientos devueltos y comprueba los intervalos disponibles y la evidencia de integridad. Repetir la espera conserva el mismo cupo de observación. Si necesitas la salida completa más allá de ese cupo, escríbela en un archivo de registro de la aplicación con una política de retención explícita.

## Recuperación y portabilidad

Conserva cada identificador de proceso con la ejecución que lo controla. Volver a abrir el mismo destino crea otro ámbito de observación y no valida los identificadores anteriores. El adaptador nuevo solo puede descubrir lo que su proveedor retuvo y permite descubrir. Inspecciona el resultado de un comando interrumpido antes de decidir si lo vuelves a iniciar.

Consulta los [límites de cada proveedor](cloud-providers.md#cloud-providers) para ver las diferencias por backend y [Herramientas de entorno de Harness](../a13n-harness/environments.md) para las firmas y políticas de las herramientas disponibles para el modelo.
