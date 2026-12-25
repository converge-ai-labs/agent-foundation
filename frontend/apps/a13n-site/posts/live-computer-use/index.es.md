---
title: 'Live Computer Use en a13n: herramientas atómicas, CodeAct y un DSL'
description: Eliminamos computer_batch de Live Computer Use y comparamos las herramientas atómicas y CodeAct con un DSL de una orden por línea en 72 sesiones con tres modelos en tiempo real.
date: '2026-12-25'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

En Agent Foundation (a13n), `a13n-envd` captura la pantalla y envía eventos de entrada nativos. `a13n-harness` controla el flujo en tiempo real y el acceso de las herramientas al escritorio. `a13n-harness-ui` se encarga de la interacción local y `a13n-service`, de las sesiones gestionadas.[^live-arch]

Tras lanzar Live Computer Use nos planteamos cómo debía indicar las acciones de escritorio un modelo multimodal en tiempo real. Implementamos `computer_batch` y luego lo retiramos. Conservamos las herramientas atómicas y el entorno de CodeAct que ya usábamos. Para decidir si valía la pena mantener también un lenguaje de órdenes por líneas, probamos ambas opciones con las mismas tareas.

## Cómo funciona el control del escritorio

El entorno de ejecución tiene tres capas:

- **Captura y entrada (`a13n-envd`).** `computer.open_screen_stream` envía fotogramas binarios `ESF1`. Antes de codificar, muestreamos una cuadrícula de 64×36 para omitir las imágenes sin cambios. Tras cinco segundos sin actividad enviamos una de refresco. El productor retiene como máximo un fotograma codificado y descarta los intervalos vencidos si el consumidor se retrasa. Las operaciones de entrada son `click`, `move`, `drag`, `scroll`, `type_text` y `press_keys`. También ofrecemos `zoom`, lectura y escritura del portapapeles y el árbol de accesibilidad nativo (AX en macOS, UIA en Windows y AT-SPI en Linux).
- **Control compartido (`a13n-harness`).** La persona y el modelo pueden cambiar el mismo escritorio. `Guide` solo permite observar y dibujar anotaciones temporales en el equipo mediante `overlay_set`. En `Control`, cada operación que modifica el escritorio fija `(share_epoch, control_epoch, mount_execution, geometry)` al validarse y vuelve a comprobar esos valores justo antes del envío. Si la persona mueve el ratón, cambia de destino, pulsa `Esc` dos veces o interrumpe por voz, avanza el contador de época. `LiveControlGate` cancela las acciones pendientes sin repetirlas. Las coordenadas `normalized_1000` son enteros de 0 a 1000. Con `observation_id="live"` se convierten cuando hacen falta según las dimensiones del fotograma actual.
- **Ejecución (herramientas atómicas y CodeAct en línea).** Para una acción basta una llamada directa. Para secuencias, bucles, decisiones en función del portapapeles o búsquedas en el árbol antes de hacer clic, el modelo usa `run_code` de `CodeActCapability`.

![El flujo de pantalla va de envd al modelo. Las llamadas directas y las de CodeAct comparten el control de acceso.](control-boundary.svg "Figura 1. Guide permite observar y anotar. Control comprueba cada entrada antes de enviarla. Las acciones interrumpidas no se repiten.")

Es el mismo diseño que en Browser Use. Las declaraciones nativas ya llevan los esquemas de argumentos. El modelo combina llamadas con Python restringido. Con el valor predeterminado de `CodeActConfig`, `catalog_argument_schemas=False`, el catálogo de las instrucciones solo enumera los nombres de las funciones y ocupa alrededor de 1 KB.

## Por qué retiramos `computer_batch` y descartamos el DSL

Para reducir los viajes de ida y vuelta entre clics y pulsaciones, `computer_batch` aceptaba de uno a ocho pasos de seis tipos, representados por una unión discriminada. En la práctica encontramos tres problemas.

- **Esquema y validación.** Los seis tipos daban un valor predeterminado a `kind`. Gemini Live lo dejaba fuera de `required` y, si el modelo lo omitía, se producía `union_tag_not_found`.[^pr-2547] Sin `extra="forbid"` en pasos y coordenadas, se ignoraba `mouse_button: "right"` y se hacía clic con el botón izquierdo.[^pr-2557] Solo `computer_press_keys` documentaba nombres en minúsculas como `enter`, `control` y `meta`. Al enviar `Return` o `Enter` en un lote, el modelo no recibía indicaciones para corregirlo.[^pr-2569]
- **Dos vías para una secuencia.** Una vez corregidos esos fallos seguíamos teniendo `computer_batch` y `run_code`. Un noveno paso o una decisión tras leer el portapapeles o el árbol ya exigían CodeAct.
- **Mantenimiento repartido.** El contrato también figuraba en las instrucciones de Harness UI, el catálogo de herramientas de Service y la configuración guardada.

En [PR #2570](https://github.com/converge-ai-labs/agent-foundation/pull/2570) eliminamos `computer_batch` y los seis modelos `*Step`. Service ignora `computer.tools.batch` solo al leer configuraciones de confianza ya guardadas. En solicitudes nuevas lo rechaza como herramienta desconocida.

¿Convenía un lenguaje específico de dominio (DSL) como `commands: list[str]` para secuencias fijas? Estudiamos una reconstrucción del protocolo de Skydive y las implementaciones abiertas `freefall` y `MiniSkydive`. `freefall` agrupa acciones con `act(lines)` y carece de un entorno aislado de Python de uso general. Harness ya lo tiene. Otro lenguaje requeriría su propio analizador, reglas de alias y diagnósticos. Las lecturas y bifurcaciones seguirían necesitando otro mecanismo. Medimos si los modelos escribían ese DSL con más fiabilidad que Python en `run_code`.

## La prueba core12: 72 sesiones

El conjunto de pruebas se puede reproducir sin conexión y está en `dev/harness/live_computer_bench/`, en la rama independiente [`bench/live-computer-formats`](https://github.com/converge-ai-labs/agent-foundation/tree/bench/live-computer-formats/dev/harness/live_computer_bench).

- **Cuatro escritorios sintéticos de 1280×720.** Con Chrome sin interfaz generamos PNG fijos y extrajimos del DOM los límites en píxeles de cada objetivo. Usamos una tabla SaaS con casillas de 16×16 y botones de reintento parecidos, un IDE oscuro con seis nombres de archivo similares, un tablero kanban de tres columnas con tarjetas parecidas y un área desplazable, y un formulario de aprobación translúcido.
- **Doce tareas (`core12`), tres por nivel.**
  - **L1:** pulsar con el botón derecho en el archivo correcto, arrastrar durante 350 ms o introducir texto literal con comillas, barras inversas, saltos de línea y caracteres chinos.
  - **L2:** seguir secuencias explícitas de cuatro y ocho pasos o cumplir un objetivo en el tablero.
  - **L3:** marcar cinco filas `Failed` y elegir el botón de reintento correcto, rellenar un formulario en diez pasos o editar varios campos.
  - **L4:** decidir si aprobar según el portapapeles, buscar en el árbol de accesibilidad antes del clic o anotar dos zonas con `overlay_set` antes de escribir.
- **Evaluación en el envío.** La imagen permanece fija. El verificador compara el orden de las acciones nativas enviadas, los intervalos semiabiertos de píxeles, las teclas y el texto exacto. Registra distancias al objetivo, nombres de argumentos distintos y acciones sobrantes o desordenadas. No puntúa la respuesta en lenguaje natural.

Ambas variantes partieron de `a54dd07dc`, que incorporó la PR #2570:

- **`atomic_codeact`** usa la configuración de producción: herramientas atómicas y CodeAct en línea con `catalog_argument_schemas=False`, sin `computer_batch`.
- **`dsl_batch_v2`** sustituye las seis herramientas de entrada por `computer_batch(observation_id, commands: list[str])`. Si hay más de 12 órdenes, se rechaza todo el lote (`none ran`). `type <literal>` conserva todo lo que sigue al primer espacio. El analizador admite `click(x, y)`, `double X Y`, `right_click X Y`, `press ctrl+shift+p` y alias habituales. Valida el lote completo antes de enviarlo a través del mismo `LiveControlGate`.

Un acierto en el primer turno exige terminar en el intercambio inicial sin errores de herramienta. Puede haber varias llamadas encadenadas. El resultado final se calcula sobre toda la secuencia. Contamos llamadas de trabajo de primer nivel, sin las internas de CodeAct. La latencia E2E va desde que se abre la sesión hasta que termina el intercambio.

Ejecutamos **72 sesiones reales**, 24 por modelo, una por tarea y variante. No repetimos sesiones y mantuvimos en el denominador tres fallos `RealtimeError` al inicio.

| Modelo                  | Variante         | L1 / L2 / L3 / L4     | Primer turno | Aciertos finales | P50 E2E |
| ----------------------- | ---------------- | --------------------- | -----------: | ---------------: | ------: |
| `gemini-4-live` (`low`) | `atomic_codeact` | 2/3 · 3/3 · 3/3 · 2/3 |        83.3% |            10/12 |  16.74s |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   | 3/3 · 3/3 · 2/3 · 3/3 |        83.3% |            11/12 |  14.38s |
| `gemini-3.8-live`       | `atomic_codeact` | 2/3 · 2/3 · 2/3 · 1/3 |        58.3% |             7/12 |   9.76s |
| `gemini-3.8-live`       | `dsl_batch_v2`   | 1/3 · 3/3 · 2/3 · 2/3 |        33.3% |             8/12 |   5.82s |
| `gpt-realtime-2.1`      | `atomic_codeact` | 1/3 · 0/3 · 0/3 · 0/3 |         8.3% |             1/12 |   9.75s |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   | 1/3 · 0/3 · 0/3 · 0/3 |         0.0% |             1/12 |   9.21s |

Los tokens en caché se indican aparte, sin sumarlos a la entrada. Los paréntesis tras la salida indican cuántas sesiones informaron del uso; la raya indica ausencia de datos.

| Modelo                  | Variante         | Uso de CodeAct | Media de llamadas de trabajo | Tokens observados de entrada (caché) / salida |
| ----------------------- | ---------------- | -------------: | ---------------------------: | --------------------------------------------: |
| `gemini-4-live` (`low`) | `atomic_codeact` |            75% |                         1.17 |                   416,326 (—) / 6,307 (11/12) |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   |             0% |                         1.42 |                   342,287 (—) / 4,781 (12/12) |
| `gemini-3.8-live`       | `atomic_codeact` |            50% |                         2.50 |                    917,999 (219,136) / 23,514 |
| `gemini-3.8-live`       | `dsl_batch_v2`   |             0% |                         2.42 |                    761,505 (217,088) / 19,438 |
| `gpt-realtime-2.1`      | `atomic_codeact` |            25% |                         3.58 |             455,740 (373,682) / 8,774 (10/12) |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   |             0% |                         1.58 |                     228,101 (154,047) / 7,653 |

![Aciertos finales, tasa de aciertos inicial, mediana de latencia y tokens de entrada observados para los tres modelos.](core12-results.svg "Figura 2. Con el DSL, cada Gemini acertó una tarea más al final. En el primer turno hubo empate en Gemini 4 y tres aciertos más con herramientas atómicas y CodeAct en Gemini 3.8.")

- **Los resultados finales fueron similares. Las herramientas atómicas con CodeAct acertaron más en el primer turno.** `atomic_codeact` logró 18/36 (18/33, 54,5 %, al excluir los fallos de inicio) y `dsl_batch_v2`, 20/36 (55,6 %). En 16 pares acertaron ambos, en 14 ninguno, en dos solo el primero y en cuatro solo el DSL. En el primer turno fueron 18/36 (50,0 %) frente a 14/36 (38,9 %). Hubo seis errores `dsl_validation`, cinco en `gemini-3.8-live`. Las correcciones cerraron la brecha. En los 33 inicios correctos de la otra variante hubo un error `codeact_runtime`.
- **`gemini-4-live` eligió según la tarea.** Hizo llamadas directas en las sesiones L1 que arrancaron y usó `run_code` en todas las de L2 a L4. Completó las seis de L2 y L3 sin errores ni correcciones y acertó 10 de las 11 que arrancaron. La media fue de 1,17 llamadas frente a 1,42 con el DSL.
- **El DSL redujo el contexto y la latencia.** En Gemini, las declaraciones pasaron de 22,7 KB a 13,1 KB. La entrada total observada bajó un 17,8 % en Gemini 4 (11 sesiones con datos frente a 12) y un 17,0 % en Gemini 3.8. La mediana de latencia bajó 2,4 y 3,9 segundos respectivamente. El ahorro no justificaba mantener otro lenguaje junto a CodeAct.

Los tres fallos de inicio (dos en OpenAI y uno en Gemini 4) ocurrieron con las 20 herramientas de `atomic_codeact`. No hubo ninguno con las 11 del DSL. Tres casos no bastan para atribuirlos al número de herramientas. Conviene observar los tiempos de espera y las reconexiones durante la negociación inicial.

## Los límites del modelo y del protocolo

1. **Localización en pantallas de alta resolución.** `gpt-realtime-2.1` acertó 1/12 en cada variante, siempre `l1_extreme_literal`, que no requiere coordenadas. Hubo 15 errores `point_miss`. En la búsqueda de cuatro pasos el primer clic quedó a 116 px y 58 px del objetivo. Algunas aplicaciones usan referencias de accesibilidad o un modelo de localización aparte.
2. **Entrada, salida y control en tiempo real.** Las API Realtime y Live evaluadas usaban `function_call` por turnos. Skydive transmite `computer.commands` por un canal de datos WebRTC. Cada orden lleva la hora de captura del fotograma. Los estados `begin`, `delta`, `ready` y `cancel` permiten mostrar la orden mientras se genera y retirar la vista previa si hay una interrupción.
3. **Planificación y recuperación.** Las interfaces densas, las secuencias de diez pasos y la recuperación de estado entre herramientas siguen siendo difíciles. En ambas variantes, `gemini-3.8-live` hizo un clic de más tras seleccionar las cinco filas fallidas y pulsar el botón de reintento. En la tarea de accesibilidad se saltó `find` y pulsó directamente.

Estos problemas requieren diseñar juntos el entrenamiento de los modelos y los protocolos de transmisión. Con las API Live actuales, mantenemos las herramientas atómicas y el entorno de CodeAct que ya teníamos.

[^live-arch]: `a13n-envd` [PR #2313](https://github.com/converge-ai-labs/agent-foundation/pull/2313) · Harness Live Desktop [PR #2321](https://github.com/converge-ai-labs/agent-foundation/pull/2321) · Harness UI `/computer` [PR #2323](https://github.com/converge-ai-labs/agent-foundation/pull/2323) · Service / Console [PR #2325](https://github.com/converge-ai-labs/agent-foundation/pull/2325) · [Issue #2391](https://github.com/converge-ai-labs/agent-foundation/issues/2391).

[^pr-2547]: Discriminador obligatorio en los pasos: [PR #2547](https://github.com/converge-ai-labs/agent-foundation/pull/2547).

[^pr-2557]: Validación estricta de pasos y coordenadas: [PR #2557](https://github.com/converge-ai-labs/agent-foundation/pull/2557) sustituyó a [PR #2552](https://github.com/converge-ai-labs/agent-foundation/pull/2552).

[^pr-2569]: Nombres de teclas en minúsculas en el esquema y las instrucciones: [PR #2569](https://github.com/converge-ai-labs/agent-foundation/pull/2569).
