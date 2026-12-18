---
title: Cómo iniciar la inferencia antes de que se active el sandbox
description: a13n Service reutiliza observaciones acotadas del espacio de trabajo para iniciar la inferencia mientras se activa el sandbox. Un modelo ilustrativo de latencia compara la preparación anticipada, el arranque en paralelo y la activación bajo demanda.
date: '2026-12-11'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Solo las operaciones que necesitan el sandbox deberían tener que esperar a que esté listo. Las tareas de cómputo intensivo cuyo espacio de trabajo es sensible a la latencia de E/S pueden usar almacenamiento NVMe local del sandbox para evitar la latencia de red de un montaje NFS. Con esa decisión, el acceso al espacio de trabajo depende de que el sandbox esté listo. Si se precarga el contexto inicial desde el sistema de archivos activo, la primera solicitud al modelo debe esperar a que termine toda la activación: entre 0,5 y 5 s en los ejemplos que veremos a continuación.

[a13n Service](/docs/a13n-service/) puede iniciar la inferencia con las últimas observaciones autorizadas del espacio de trabajo mientras prepara el sandbox en paralelo. La primera herramienta que lo necesita solo espera el tiempo de preparación restante. Si una ejecución puede completarse solo con texto, el modo bajo demanda permite dejar el sandbox apagado.

## Prepara el sandbox cuando lo necesite la ejecución

La [guía de entornos de ejecución](/docs/environments/) explica cómo preparar y reutilizar los entornos. Para conocer el recorrido de un comando tras la preparación, consulta [cómo se ejecuta un comando en un entorno de ejecución](/blog/es/how-an-execution-environment-runs-a-command/).

Service fija los montajes del entorno para toda la ejecución y valida la selección antes de crear las fuentes de Harness. El valor efectivo de `lazy_environment` determina cuándo prepara Service las instancias. Cuando necesita acceso en tiempo real, Harness abre una ejecución a través de su fuente.

| `lazy_environment` | Cuándo comienza la preparación                                                                                                                                                                                | De dónde procede el contexto del espacio de trabajo para la primera solicitud al modelo         |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| `eager`            | Antes de iniciar Harness. Service espera a que estén listas todas las instancias seleccionadas.                                                                                                               | Del sistema de archivos activo.                                                                 |
| `warmup`           | En paralelo con la inferencia si el agente raíz o uno de sus agentes secundarios integrados tiene habilitado Files, Shell o Computer. La herramienta se suma a la misma operación persistente de preparación. | De las observaciones admitidas de la instantánea, mientras aún no se haya abierto la ejecución. |
| `on_demand`        | Con la primera operación que necesita la instancia. Si hay que colocar datos de entrada obligatorios, la preparación puede comenzar antes de la inferencia.                                                   | De las observaciones admitidas de la instantánea, mientras aún no se haya abierto la ejecución. |

El valor predeterminado es `on_demand`. Si el proceso de arranque en paralelo ya se ha hecho cargo de una operación del proveedor, puede continuar incluso después de que finalice una ejecución de solo texto. Reducir la latencia de esta forma tiene un costo: Service puede consumir recursos del sandbox antes de saber si el modelo llamará a una herramienta.

## Inicializa el contexto con observaciones acotadas

`EnvironmentBootstrapSnapshot` de Harness es un registro autónomo, independiente del proveedor y relativo a la raíz de un único montaje. Service lo guarda en PostgreSQL para la instancia de entorno seleccionada y el directorio de trabajo canónico. Harness procesa cada solicitud de observación por la ruta habitual de acceso a archivos y aplica el límite de permisos del montaje. Así, la misma ruta que rige las lecturas en tiempo real rige también el contexto de la instantánea.

Una `FileBootstrapObservation` registra un fragmento inicial de texto de longitud limitada y un indicador de truncamiento, o bien la ausencia confirmada del archivo. Si hay un fragmento, deben coincidir la ruta y los límites de lectura. La ausencia confirmada se aplica a esa ruta con cualquier límite de lectura. Si falta la entrada, el estado es **desconocido**. Una `ProjectGuidanceObservation` registra un índice superficial de rutas de `AGENTS.md` y directorios de habilidades e indica si está incompleto. Una `WorkspaceOutlineObservation` registra la estructura del espacio de trabajo para un perfil de exploración específico.

Si una observación opcional es desconocida, se espera a la activación para obtenerla. Si se exige explícitamente el contexto de un archivo y no hay un fragmento inicial utilizable, se puede abrir el montaje antes de la inferencia. Si la caché indica que ese archivo no existe, se comprueba directamente en el sistema de archivos. Para el contexto opcional se puede usar de inmediato la última observación y contrastarla con el espacio de trabajo activo después de la activación.

Service también crea el catálogo de habilidades del agente raíz de la conversación a partir de manifiestos fijados en PostgreSQL. Así, la primera solicitud al modelo puede incluir el catálogo junto con las observaciones del espacio de trabajo aunque el montaje principal siga cerrado. Los archivos de las habilidades se materializan cuando se abre ese montaje para usarlo.

## Modelo de ejecución en paralelo

Los siguientes tiempos son ilustrativos. Suponemos un único sandbox y que, en los dos modos de activación diferida, todo el contexto de la primera solicitud está disponible sin abrirlo. El tiempo empieza a contar cuando ya se podría iniciar la preparación o enviar la solicitud al modelo. Supongamos que **el modelo tarda 0,7 s en generar el primer token (TTFT)** y que **pasan 1,5 s desde el envío hasta que el modelo tiene lista la primera llamada a una herramienta del sandbox**. Sea `W` el tiempo que tarda el sandbox en estar listo desde que comienza la preparación. El cálculo excluye los costos comunes de envío, la apertura de la ejecución, las comprobaciones del directorio de trabajo y el tiempo de ejecución de la propia herramienta. El tiempo de inicio de la herramienta indica cuándo están listos tanto la llamada del modelo como el sandbox.

En modo `eager`, el envío al modelo se retrasa `W`, así que el primer token llega en `W + 0.7 s` y la herramienta puede iniciarse en `W + 1.5 s`. En `warmup`, ambos procesos comienzan a la vez: el primer token llega en `0.7 s` y la herramienta puede iniciarse en `max(W, 1.5 s)`. En `on_demand`, el primer token también llega en `0.7 s`, pero la herramienta inicia la preparación en `1.5 s` y puede ejecutarse en `1.5 s + W`.

| Ejemplo de sandbox         | Activación | Anticipada: token / herramienta | En paralelo con instantánea: token / herramienta | Bajo demanda: token / herramienta |
| -------------------------- | ---------- | ------------------------------- | ------------------------------------------------ | --------------------------------- |
| Contenedor ya inicializado | 0,5 s      | 1,2 / 2,0 s                     | 0,7 / 1,5 s                                      | 0,7 / 2,0 s                       |
| MicroVM en pausa           | 2,0 s      | 2,7 / 3,5 s                     | 0,7 / 2,0 s                                      | 0,7 / 3,5 s                       |
| Reanudación en frío        | 5,0 s      | 5,7 / 6,5 s                     | 0,7 / 5,0 s                                      | 0,7 / 6,5 s                       |

![Tres tiempos de activación simulados con preparación anticipada, en paralelo con instantánea y bajo demanda. Cada fila señala cuándo llega el primer token del modelo y cuándo puede iniciarse la primera herramienta.](startup-timeline.svg "Figura 1. En este escenario, el arranque en paralelo permite aprovechar el primer turno del modelo para completar hasta 1,5 s de preparación del sandbox.")

El tiempo que se aprovecha en paralelo es el menor de dos valores: el tiempo de activación y lo que tarda el modelo en solicitar la primera herramienta del sandbox. En este ejemplo, si la activación tarda 2,0 s, la herramienta aún debe esperar 0,5 s; si tarda 5,0 s, debe esperar 3,5 s. Si el modelo solicita una herramienta tras solo 0,5 s, el arranque en paralelo ahorra como máximo 0,5 s en ambos casos. Para tareas de solo texto que no requieren contexto en tiempo real, el modo bajo demanda permite iniciar la inferencia igual de pronto y omitir por completo la preparación.

## Captura al cierre y reutilización entre ejecuciones

Harness registra solicitudes de captura para las rutas y los perfiles que usa al inicializar el contexto. Al final de cada ejecución, si se abrió el entorno, se vuelven a leer esas observaciones mientras el sandbox y el cliente de archivos siguen activos, con los permisos de archivo habituales y la autorización del intento en curso. El ciclo de captura tiene un **plazo máximo de 2 s con protección frente a cancelaciones**. Durante el cierre de la ejecución, Service vuelve a comprobar la autorización de escritura e intenta guardar las observaciones recopiladas en PostgreSQL, sin garantía de éxito. Si más tarde el proveedor pausa o detiene la instancia por inactividad, lo hace en una operación independiente de su ciclo de vida. Si la captura y el guardado tienen éxito, el registro ya está en PostgreSQL antes de que comience esa operación.

En la siguiente ejecución, ese registro puede aportar contexto antes de abrir el entorno, incluso durante el arranque en paralelo. Cuando una herramienta abre el montaje, Harness actualiza el contexto de los archivos con datos en tiempo real al recibir la siguiente entrada o los siguientes resultados de herramientas. Harness añade los bloques modificados en `REQUEST_EPILOGUE`, después de los resultados habituales si se trata de una respuesta de herramientas. Para los bloques sin cambios, reutiliza el historial conservado. Así mantiene estable el prefijo de la solicitud anterior para aprovechar la caché de prompts. Esta actualización única del prompt y la captura posterior al cierre cumplen funciones distintas: la primera actualiza la conversación actual y la segunda registra el estado final del espacio de trabajo para una ejecución futura.

![La ejecución N captura datos al cerrarse y los guarda en PostgreSQL antes de la pausa o detención por inactividad. La ejecución N+1 usa las observaciones guardadas para la inferencia durante el arranque en paralelo y actualiza el contexto con los archivos activos tras la apertura.](lifecycle-loop.svg "Figura 2. La captura al cierre se conserva durante el período de inactividad. Tras la activación se actualiza el contexto con datos en tiempo real y en el siguiente cierre se puede registrar otra observación.")

## Limita la retención y evita escrituras obsoletas

Service limita el JSON serializado de cada instantánea a **256 KiB** y conserva los **ocho directorios de trabajo observados más recientemente** por instancia. Dentro de una misma generación, una captura parcial conserva las observaciones anteriores si la instantánea combinada cabe en el límite. Los cambios pueden guardarse de inmediato. Si el contenido efectivo no cambia, Service solo actualiza `observed_at` y lo hace como máximo una vez cada **5 s**. Este intervalo afecta a la antigüedad que se usa para decidir qué conservar. La observación guardada sigue disponible entre actualizaciones.

Service bloquea la fila principal para comprobar la generación actual de la instancia. Dentro de la misma generación, descarta las capturas anteriores al valor de `observed_at` de la fila. Si una captura nueva supera el límite o no se puede representar en JSONB de PostgreSQL, Service guarda una instantánea vacía y adelanta la marca que delimita las escrituras válidas. El registro vacío indica un estado **desconocido** e impide que una captura anterior restaure contexto obsoleto mientras se conserve la fila. La eliminación lógica borra las observaciones en la misma transacción. Una instancia de reemplazo comienza sin observaciones.

![Las observaciones de presencia, ausencia y estado desconocido se escriben con controles de generación y hora de observación. Si no se puede representar una captura, se guarda una instantánea vacía y se adelanta la marca de escritura.](snapshot-fencing.svg "Figura 3. Los límites de almacenamiento se aplican a las observaciones. La marca de escritura ordena las capturas, incluido el registro vacío de una captura que no se puede representar.")

El [PR #1866](https://github.com/converge-ai-labs/agent-foundation/pull/1866) permite iniciar la inferencia sin esperar a que estén listos los entornos opcionales. La elección depende de las necesidades operativas: la preparación anticipada espera a que el entorno esté listo antes de cada primera solicitud, el arranque en paralelo aprovecha el primer turno del modelo para preparar el entorno y el modo bajo demanda solo consume tiempo de sandbox cuando alguna operación lo requiere.
