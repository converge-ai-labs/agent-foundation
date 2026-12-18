---
title: Trazas de Harness UI
sidebarTitle: Trazas
description: Exporta trazas y métricas de OpenTelemetry desde Harness UI a Logfire, Langfuse o colectores OTLP para inspeccionar solicitudes, herramientas y uso de tokens.
---

Usa las trazas para saber dónde pasó más tiempo una Ejecución, qué Modelo y herramientas usó y si guardó su continuación correctamente. Por defecto, las trazas están desactivadas. Empieza con una [primera conversación](setup.md) que funcione y un colector OTLP/HTTP, o usa el flujo de desarrollo local que se explica más abajo.

## Activar la exportación automática por OTLP

1. Abre una terminal compatible con Bash. Configura la política de trazas y la URL base y credenciales del colector:

   ```bash
   export A13N_HARNESS_TRACE_LEVEL=verbose
   export A13N_HARNESS_TRACE_CONTENT=none
   export A13N_HARNESS_METRICS=off
   export OTEL_SERVICE_NAME=a13n-harness-ui
   export OTEL_TRACES_EXPORTER=otlp
   export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
   export OTEL_EXPORTER_OTLP_ENDPOINT=https://your-collector.example
   export OTEL_EXPORTER_OTLP_HEADERS='Authorization=YOUR_COLLECTOR_CREDENTIAL'
   ```

2. Sustituye los valores de ejemplo del endpoint y los encabezados. Para Langfuse o Logfire, sigue la sección correspondiente. Conserva `trace_content=none` para la primera comprobación.

3. Inicia Harness UI desde esa terminal:

   ```console
   a13n-harness-ui
   ```

4. Envía un mensaje breve de prueba. Tras la respuesta, busca `harness_ui.root` en el colector y expande `harness.run` y los spans del modelo. Para probar con la WebUI, inicia `a13n-harness-ui webui` desde el mismo entorno.

Configura las variables de entorno **antes** de iniciar la CLI, la WebUI o la aplicación integrada. `OTEL_EXPORTER_OTLP_ENDPOINT` es una URL base; el endpoint específico de trazas, `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`, debe incluir `/v1/traces`. Al cambiar de colector, elimina los ajustes `OTEL_EXPORTER_OTLP_TRACES_*` que entren en conflicto.

Si el anfitrión no proporciona un proveedor, la aplicación crea uno privado de trazas OTLP/HTTP. La configuración automática admite `OTEL_TRACES_EXPORTER=otlp` o `none` y `http/protobuf`. Se aplican los ajustes estándar de OTel de recursos, muestreo, lotes, TLS y tiempos de espera. `OTEL_SDK_DISABLED=true` impide la configuración automática del SDK. Las métricas requieren su propio proveedor, configurado por separado.

El exportador automático de la aplicación usa gzip y limita cada solicitud a 16 MiB de protobuf sin comprimir. Reduce `A13N_OTLP_TRACES_MAX_REQUEST_BYTES` si el colector o proxy exige un límite menor. Para cambiar la compresión, usa `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` u `OTEL_EXPORTER_OTLP_COMPRESSION`.

Si no llega ninguna traza, revisa el endpoint, las credenciales, los ajustes específicos de la señal, el muestreo y los [diagnósticos locales](automation-and-troubleshooting.md#logs-updates-and-exit). Comprueba la ejecución del modelo con una respuesta correcta y la exportación con la aparición de su traza. Las conversaciones guardadas siguen disponibles con independencia de las trazas y de la retención del colector.

## Langfuse

Conserva la política de trazas anterior y cambia el endpoint y los encabezados:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=https://cloud.langfuse.com/api/public/otel
export OTEL_EXPORTER_OTLP_HEADERS='Authorization=Basic%20BASE64_PUBLIC_KEY_COLON_SECRET_KEY,x-langfuse-ingestion-version=4'
```

Codifica `public-key:secret-key` de tu Proyecto en una sola línea en base64 y sustituye el valor de ejemplo. Elige el endpoint de la región del Proyecto o del servidor autohospedado. El encabezado `x-langfuse-ingestion-version=4` selecciona la ingestión v4 en tiempo real. La integración usa OTLP directamente, sin el SDK de Langfuse.

Después de una Ejecución de prueba, busca el ID de su Hilo como ID de sesión en Langfuse. Cada turno tiene su propia traza. Las Ejecuciones secundarias asíncronas tienen sus propios IDs de Hilo y de sesión. Filtra los metadatos por `root_thread_id` para verlas juntas. Harness agrega nombres, etiquetas y metadatos de correlación a determinados spans secundarios, y mantiene las observaciones nativas de modelos, tokens y herramientas.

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
