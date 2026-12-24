---
title: Trazas de Harness UI
sidebarTitle: Trazas
description: Exporta trazas y métricas de OpenTelemetry desde Harness UI a Logfire, Langfuse o colectores OTLP para inspeccionar solicitudes, herramientas y uso de tokens.
---

Usa las trazas para saber dónde pasó más tiempo una Ejecución, qué Modelo y herramientas usó y si guardó su continuación correctamente. Por defecto, las trazas están desactivadas. Empieza con una [primera conversación](setup.md) que funcione y un colector OTLP/HTTP, o usa el flujo de desarrollo local que se explica más abajo.

## Activar la exportación automática por OTLP

1. **Comprueba la exportación con `none`.** En una terminal compatible con Bash, configura la URL y las credenciales del colector. Para Langfuse o Logfire, usa el endpoint y los encabezados de la sección correspondiente.

   ```bash
   export A13N_HARNESS_TRACE_LEVEL=verbose
   export A13N_HARNESS_TRACE_CONTENT=none
   export A13N_HARNESS_METRICS=off
   export OTEL_SERVICE_NAME=a13n-harness-ui
   export OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local
   export OTEL_TRACES_EXPORTER=otlp
   export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
   export OTEL_EXPORTER_OTLP_ENDPOINT=https://your-collector.example
   export OTEL_EXPORTER_OTLP_HEADERS='Authorization=YOUR_COLLECTOR_CREDENTIAL'
   ```

   Inicia `a13n-harness-ui` o `a13n-harness-ui webui`, envía un mensaje breve de prueba y busca `harness_ui.root`, `harness.run` y los spans del modelo en el colector. Con `none` verás tiempos e identificadores, sin el texto del mensaje ni de la respuesta.

2. **Inspecciona el contenido con `standard`.** Si la política de exportación permite enviar el historial de conversación y el contenido de las herramientas, ejecuta `export A13N_HARNESS_TRACE_CONTENT=standard`, reinicia Harness UI y envía otro mensaje. Revisa los mensajes del modelo y los resultados de las herramientas en la nueva traza.

Configura las variables de entorno **antes** de iniciar la CLI, la WebUI o la aplicación integrada. `OTEL_EXPORTER_OTLP_ENDPOINT` es una URL base; el endpoint específico de trazas, `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`, debe incluir `/v1/traces`. Al cambiar de colector, elimina los ajustes `OTEL_EXPORTER_OTLP_TRACES_*` que entren en conflicto.

Si el anfitrión no proporciona un proveedor, la aplicación crea uno privado de trazas OTLP/HTTP. La configuración automática admite `OTEL_TRACES_EXPORTER=otlp` o `none` y `http/protobuf`. Se aplican los ajustes estándar de OTel de recursos, muestreo, lotes, TLS y tiempos de espera. `OTEL_SDK_DISABLED=true` impide la configuración automática del SDK. Las métricas requieren su propio proveedor, configurado por separado.

El exportador automático de la aplicación usa gzip y limita cada solicitud a 16 MiB de protobuf sin comprimir. Reduce `A13N_OTLP_TRACES_MAX_REQUEST_BYTES` si el colector o proxy exige un límite menor. Para cambiar la compresión, usa `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` u `OTEL_EXPORTER_OTLP_COMPRESSION`.

Si no llega ninguna traza, revisa el endpoint, las credenciales, los ajustes específicos de la señal, el muestreo y los [diagnósticos locales](automation-and-troubleshooting.md#logs-updates-and-exit). Comprueba la ejecución del modelo con una respuesta correcta y la exportación con la aparición de su traza. Las conversaciones guardadas siguen disponibles con independencia de las trazas y de la retención del colector.

## Langfuse

Usa el endpoint de tu región o la URL de tu propia instancia. Para la autenticación Bearer, introduce el token de Langfuse y el ID del proyecto:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://cloud.langfuse.com/api/public/otel
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=Bearer%20YOUR_TOKEN,langfuse-project-id=YOUR_PROJECT_ID,x-langfuse-ingestion-version=4'
```

Para la autenticación Basic, sustituye los encabezados por la siguiente línea. Codifica `public-key:secret-key` en base64 en una sola línea. Ambos ejemplos usan la ingesta en tiempo real de v4 mediante OTLP.

```bash
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=Basic%20BASE64_PUBLIC_KEY_COLON_SECRET_KEY,x-langfuse-ingestion-version=4'
```

Busca el ID del Hilo como `session.id` en Langfuse. Cada turno tiene su propia traza. Las Ejecuciones secundarias en línea comparten la sesión; las asíncronas inician trazas enlazadas con su propio ID de Hilo como `session.id`. Filtra por `root_thread_id` para ver toda la familia.

## Logfire

Conserva la misma política de trazas y cambia el endpoint y los encabezados:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://logfire-us.pydantic.dev
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=YOUR_LOGFIRE_WRITE_TOKEN'
```

Usa el token de escritura y la región de tu Proyecto. Los Proyectos de la UE usan `https://logfire-eu.pydantic.dev`. Harness ya instrumenta sus Agentes; evita llamar también a `logfire.instrument_pydantic_ai()`.

Si la aplicación anfitriona ya administra un proveedor de Logfire u OTel, pásalo a la aplicación de Harness UI. En el punto de entrada asíncrono de la guía de [integración](embedding.md), después de cargar `settings` y `configuration_path`, usa este fragmento:

```python
from a13n_harness import HarnessInstrumentation, HarnessTraceContent
from a13n_harness_ui.app import open_harness_ui_app

instrumentation = HarnessInstrumentation(
    tracer_provider=provider,
    trace_content=HarnessTraceContent.NONE,
)
async with open_harness_ui_app(
    settings,
    configuration_path=configuration_path,
    instrumentation=instrumentation,
) as app:
    thread = await app.create_thread()
    receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Say hello.")
    operation = await app.wait_root_operation(receipt.receipt_id)
    print(operation.status)
```

`provider` es el proveedor de trazas que ya configuró el anfitrión. La instrumentación explícita tiene prioridad sobre la selección por variables de entorno. El valor explícito `None` desactiva la observación de Harness UI y Harness. Con la selección predeterminada, la política `A13N_HARNESS_*` puede usar un proveedor global de OTel existente. El anfitrión gestiona la exportación y el cierre de cualquiera de los dos tipos de proveedor externo. La aplicación conserva el proveedor y sus exportadores sin sustituirlos ni añadir otros.

El enriquecimiento de metadatos de Harness UI y Harness funciona con ambos mecanismos. Los SDK instrumentados de forma independiente quedan a cargo de la aplicación anfitriona. `HarnessUiSpanProcessor` ya no está disponible.

## Desarrollo desde el repositorio

Desde una [copia de código fuente preparada](installation.md#run-from-source), inicia Langfuse local y ejecuta la prueba de humo de la aplicación:

```bash
make langfuse-up
make harness-ui-smoke
```

La prueba usa un modelo local con respuestas programadas e imprime los IDs de Hilo y Ejecución. Busca dos trazas raíz y una traza secundaria vinculada en Langfuse. La instancia temporal queda en `var/harness-ui-smoke/<id>/` y la prueba no requiere credenciales de un modelo real.

Para generar trazas de tu trabajo interactivo, ejecuta `make cli`. Usa configuración y datos locales de esa copia del repositorio y carga explícitamente `dev/harness-ui/.env`, un archivo que Git ignora. Si no existe, el iniciador lo crea a partir del ejemplo. Si ya existe, lo conserva. Revisa su política de captura de contenido antes de usar conversaciones reales. `CLI_ARGS` reenvía las opciones normales de la CLI y `HARNESS_UI_ENV` elige otro archivo privado de variables de entorno.

El flujo independiente de desarrollo de Harness usa `dev/harness/.env` y `make harness-dev HARNESS_ARGS=summary`. Ese iniciador configura su proveedor con `opentelemetry-instrument`. El iniciador de Harness UI usa la configuración automática de la aplicación.

## Entorno de despliegue

Define `OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local` para etiquetar nuevas observaciones como `local`. La plantilla de desarrollo ya incluye ese valor. Combínalo con los demás atributos de recursos del archivo privado de entorno y reinicia la aplicación. Las variables exportadas en el shell tienen prioridad sobre el archivo.

La etiqueta identifica el despliegue de forma independiente de los perfiles de Entorno y los nombres de montajes. Las trazas existentes conservan sus etiquetas. Si usas un proveedor externo, la aplicación anfitriona debe configurar ese atributo en el proveedor.

## Leer la Ejecución desde la raíz

1. Abre `harness_ui.root` o `harness_ui.subagent` para un segmento secundario. Comprueba el estado de la operación y los IDs de Hilo y Ejecución. El span de aplicación incluye preparación, ejecución y guardado de la continuación.
2. Expande `configuration` para ver el Agente, el Modelo, las capacidades, las integraciones y el Entorno capturados. Este resumen acotado omite solicitudes, credenciales, endpoints y raíces de archivos.
3. Sigue `harness.run` y sus spans de modelo y herramientas para revisar tiempos, recuperación, uso y costos. Los campos de modelo por solicitud muestran los cambios que hizo el mecanismo de resolución del Modelo.
4. Para el trabajo delegado, filtra por `root_thread_id`. Identifica el segmento secundario con `parent_thread_id`, `subagent_role`, `execution_id` y `segment_index`. Una Ejecución secundaria reanudada conserva su ID de Hilo y de sesión, agrega `resumed_from_execution_id` e inicia otra traza.

El Link de despacho de una Ejecución secundaria apunta al contexto de traza activo cuando sigue siendo válido. La relación persistente entre Ejecuciones puede durar más que ese contexto. Si al reanudarse ya no hay un contexto padre activo, la Ejecución secundaria inicia una traza nueva. Una cancelación normal queda registrada como cancelación, sin marcar el span como error.

### Fases del anfitrión e inspección de habilidades

| Span o campo                                                  | Qué permite saber                                                                   |
| ------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| `harness_ui.prepare`                                          | Si se completaron la configuración, la carga de estado y la preparación del Entorno |
| `harness_ui.finalize`                                         | Si se finalizó el Entorno y se guardó la continuación                               |
| `a13n.phase.step`                                             | Qué paso de preparación o finalización falló                                        |
| `a13n.ui.continuation.status`                                 | Si se seleccionó una continuación para la siguiente Ejecución                       |
| Resúmenes de habilidades en la operación raíz y `harness.run` | Qué habilidades estaban disponibles y cuáles se leyeron en este Hilo                |

Si ves una respuesta, pero la operación de la aplicación falló, revisa la finalización antes de reintentar la tarea. Una Ejecución de Harness puede terminar correctamente aunque falle el guardado. El span registra la lectura de `SKILL.md`; revisa las llamadas a herramientas posteriores y sus resultados para ver cómo aplicó el Agente el procedimiento.

## Contenido y límites

Elige una política de captura antes de exportar conversaciones reales:

| `A13N_HARNESS_TRACE_CONTENT` | Contenido capturado                                                                                       |
| ---------------------------- | --------------------------------------------------------------------------------------------------------- |
| `none`                       | Diagnósticos estructurales; omite los cuerpos habituales de la Ejecución                                  |
| `standard`                   | Entrada actual y salida final de las operaciones raíz, más contenido nativo del modelo y las herramientas |
| `full`                       | Contenido estándar más datos binarios y parámetros de solicitudes capturados en capas anteriores          |

La entrada y salida de cada operación raíz tienen un límite de 8 KiB cada una. Consulta `a13n.input.capture`, `a13n.output.capture` y los indicadores de truncamiento si falta un valor o está incompleto. Los spans raíz describen el contenido multimedia nativo sin copiar datos binarios, el historial completo, credenciales, excepciones sin procesar ni cuerpos de puntos de control. Los spans del modelo y las herramientas aplican sus propias reglas de captura. Incluso con `none`, pueden aparecer excepciones, descripciones de Agentes, metadatos y esquemas de herramientas. Consulta [Trazas de Harness](../a13n-harness/observation.md) para elegir una política de exportación.

Durante el cierre, una vez que terminan el trabajo activo y los componentes colaboradores, la aplicación vacía su exportador fuera del bucle de eventos y dentro de su presupuesto de espera. La exportación se intenta en la medida de lo posible. Para reanudar el trabajo, la fuente de referencia es el estado del Hilo guardado localmente.
