---
title: a13n Harness en FrontierHarness Eval con Kimi K3
description: a13n superó 21 de las 30 tareas seleccionadas. Analizamos dos formas de calcular el costo de inferencia, los registros por tarea y las limitaciones al comparar los tiempos de la ejecución local.
date: '2026-11-03'
authors: [a13n team]
report:
  title: 'a13n Harness × FrontierHarness Eval: 21/30 tasks with Kimi K3'
  url: https://github.com/converge-ai-labs/agent-foundation/discussions/1064
  author:
    name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Ejecutamos las 30 tareas de FrontierHarness Eval con a13n Harness y Kimi K3. El agente superó **21 tareas (70.0%)**. Según el informe, la mediana del costo por tarea fue de **$0.41** y el costo total dividido entre el número de tareas superadas fue de **$2.93**. Disponemos de datos de uso sin procesar completos para **22 de las 30 tareas**. [Informe de evaluación](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

Queda una duda sobre la comparación de tiempos: los registros públicos no permiten determinar si la ejecución local y las evaluaciones de referencia publicadas tuvieron los mismos límites de tiempo en DeepSWE. Presentamos los resultados observados sin asignarles un puesto en la clasificación.

El conjunto fijo de la versión v1.0 combina **21 tareas de Terminal-Bench 2.1** y **nueve de DeepSWE v1.1**. a13n superó **15/21** y **6/9**, respectivamente. Esta selección de tareas difiere de la evaluación de Terminal-Bench 4.0 que presentamos en el otro informe. [Manifiesto de la versión fija del benchmark](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/benchmark.json)

## Una duda sobre el límite de tiempo y la puntuación

En los datos de referencia de la versión fija, **20 intentos fallidos de DeepSWE duraron exactamente 3,600 segundos**. Todos los demás intentos de referencia registrados terminaron antes. El patrón concuerda con un límite de una hora, pero las duraciones por sí solas no permiten determinar qué fases de la ejecución abarca ese límite. Según la metodología del proyecto original, el proceso de supervisión de cada celda registra el límite configurado. [Registros de referencia](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/results/eval-data.json) · [Definición de los tiempos](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/SKILL.md)

Tres intentos locales de a13n en DeepSWE duraron más de 3,600 segundos:

| Tarea                                        | Resultado conservado | Duración total del intento |
| -------------------------------------------- | -------------------- | -------------------------: |
| Referencias de esquemas JSON en Arktype      | Éxito                |                  4,902.6 s |
| Declaraciones de recursos en Meriyah         | Fallo                |                  4,834.6 s |
| Ámbito de los estados en Python statemachine | Fallo                |                  5,555.7 s |

Los tiempos locales incluyen la preparación y la verificación en Apple Silicon con emulación de amd64. Para cotejar estos datos con los de referencia se necesitan dos datos que el informe público no detalla: la duración de cada fase y la configuración de los límites de tiempo. La emulación podría explicar parte del tiempo adicional, pero no demuestra que el agente dispusiera del mismo tiempo.

Como análisis de sensibilidad, si contáramos el éxito en Arktype como fallo, obtendríamos **20/30 (66.7%)**, el mismo número de éxitos que Codex en la versión fija. Si mantuviéramos el total publicado de $61.4333, el costo sería de **$3.07 por tarea superada**. Es un recuento hipotético, no una nueva ejecución ni una corrección verificada por exceso de tiempo. Antes de atribuir al harness la diferencia de una tarea, hay que aclarar el límite de tiempo y la duración de cada fase.

## Tasa de éxito y dos formas de medir el costo

El gráfico muestra la **mediana del costo por tarea**, incluidas las tareas superadas y las fallidas. La mediana publicada de a13n es de $0.4137 y la de Codex en la versión fija es de $0.2305. Once de las doce configuraciones de referencia publicadas tienen una mediana inferior a la indicada para a13n, aunque la cobertura y las condiciones de ejecución varían.

![Tasa de éxito y mediana del costo por tarea publicada para a13n y las 12 configuraciones de referencia de la versión fija](comparison.svg "Figura 1. La mediana se calcula con los costos disponibles del primer intento en frío de cada tarea, incluidos los fallos. La ejecución local de a13n queda fuera de la clasificación: faltan datos de uso y aún no se sabe si los tiempos son comparables. Los puntos huecos indican configuraciones de referencia sin datos de costo para algunas tareas. El eje de costos usa una escala logarítmica.")

La tabla muestra el **costo por tarea superada** junto a la mediana porque responde a otra pregunta: ¿cómo se reparte el costo total publicado, incluidos los fallos, entre las tareas superadas?

<details>
<summary>Las 13 configuraciones y la cobertura de los datos de costos</summary>

| Harness                 | Superadas | Mediana por tarea | Costo por tarea superada | Datos de costos                             |
| ----------------------- | --------: | ----------------: | -----------------------: | ------------------------------------------- |
| **a13n Harness, local** | **21/30** |       **$0.4137** |              **$2.9254** | 30 estimaciones; **22 con datos completos** |
| Codex                   |     20/30 |           $0.2305 |                  $3.4683 | 30/30 tareas                                |
| Claude Code             |     19/30 |           $0.3941 |                 $18.3368 | 29/30 tareas                                |
| DSH Creator             |     19/30 |           $0.1697 |                  $3.2849 | 27/30 tareas                                |
| DSH PTC                 |     18/30 |           $0.1648 |                  $4.5774 | 27/30 tareas                                |
| DSH Standard            |     18/30 |           $0.3088 |                  $3.4589 | 27/30 tareas                                |
| Pi                      |     18/30 |           $0.2347 |                  $2.4330 | 30/30 tareas                                |
| DSH Minimal             |     17/30 |           $0.3385 |                  $4.7180 | 26/30 tareas                                |
| Kimi Code               |     17/30 |           $0.2564 |                  $3.6471 | 30/30 tareas                                |
| Oh My Pi                |     17/30 |           $0.2392 |                  $4.7455 | 30/30 tareas                                |
| Exo Harness             |     16/30 |           $0.3142 |                  $1.0452 | 30/30 tareas                                |
| Hermes                  |     15/30 |           $0.4331 |                  $2.9043 | 28/30 tareas                                |
| OpenCode                |     15/30 |           $0.0870 |                  $3.2443 | 29/30 tareas                                |

Recalculamos las medianas de referencia a partir de los valores canónicos no nulos de `cost_first_cold_usd` de la versión fija, incluidos los fallos. Excluimos de la mediana las tareas sin datos de costo. La mediana de a13n procede de las 30 estimaciones por tarea del informe, ocho de ellas con datos de uso sin procesar incompletos. El total y el costo por tarea superada de a13n excluyen nueve solicitudes de importe desconocido. Las cifras parciales reflejan el uso del que hay constancia, por lo que su cobertura difiere de la de las filas con mediciones completas.

Pi, Exo Harness y Hermes registraron costos por tarea superada inferiores a los de a13n, con menos éxitos. Hermes tiene datos de costos para 28 de las 30 tareas. La mediana de la duración total de los intentos exitosos fue de 7 min 03 s en la ejecución local y de 6 min 43 s en Codex. Estos tiempos incluyen la preparación y la verificación.

La versión fija de las directrices del proyecto original contiene convenciones contradictorias para denominar los costos. Entre ellas hay una regla posterior que, para ajustarse al sitio web, usa el costo total dividido entre el número de tareas superadas. Aquí, **mediana** siempre designa la mediana estadística de los costos por tarea y **costo por tarea superada**, el total publicado dividido entre el número de tareas superadas. [Directrices del proyecto original](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/SKILL.md)

</details>

Las nueve tareas de DeepSWE concentraron la mayor parte del costo publicado. La diferencia de costos cambia de signo según el subconjunto:

| Subconjunto seleccionado      | Costo publicado de a13n | Costo de Codex en la versión fija |
| ----------------------------- | ----------------------: | --------------------------------: |
| DeepSWE, 9 tareas             |                  $54.80 |                            $64.51 |
| Terminal-Bench 2.1, 21 tareas |                   $6.63 |                             $4.86 |

Las configuraciones de referencia usaron entornos restaurados de Runta y Fireworks. a13n usó OrbStack en local, otras versiones del ejecutor y la ruta `bailian-kimi-k3` a través de una puerta de enlace interna. No se hizo una prueba de control en condiciones idénticas. Estas diferencias también afectan a la velocidad, al uso de la caché y al costo.

## Tres registros de tareas que conservamos

**a13n superó en unos 3,065 segundos la tarea de SCC que consistía en volcar datos a disco con memoria limitada.** a13n completó `datacurve/scc-bounded-memory-spilling`. Ninguna de las 12 configuraciones la superó en los resultados publicados de la versión fija. Siguen vigentes las salvedades anteriores sobre los tiempos y el entorno. [Resultados por tarea](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

**Merge-diff siguió contando como fallo pese al éxito de un intento posterior.** El intento original superó el límite de 900 segundos del agente, aunque un error de limpieza ocultó ese hecho en el estado que devolvió el ejecutor. Conservamos el primer resultado válido y excluimos el intento posterior que sí tuvo éxito.

**Para Meriyah conservamos la primera repetición válida en condiciones limpias.** En un intento previo, el agente obtuvo una respuesta de referencia del proyecto original, por lo que aislamos ese intento. Tras un fallo limitado a la preparación, la ejecución limpia superó 48 de las 49 pruebas que debían dejar de fallar y las 51,469 que debían seguir pasando. El único fallo se produjo en un bucle `for-of` con `using` y `of` como nombre de la variable. Conservamos el fallo sin seleccionar otro intento para mejorar el resultado.

En la repetición de Meriyah usamos una caché local de dependencias sin conexión, limitamos el tráfico saliente del agente a la puerta de enlace del modelo y usamos un verificador independiente sin conexión. Las demás tareas mantuvieron las políticas de cada tarea o conjunto de pruebas. [Auditoría de la selección y de la repetición en condiciones limpias](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

## Cómo calculamos los costos publicados

Aplicamos a los tokens las tarifas de la [tabla `kimi-k3-2026-08-20`](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/scripts/pricing.json) de la versión fija del proyecto original: $3.00 por millón de tokens de entrada nuevos o escritos en caché, $0.30 por millón de tokens leídos de la caché y $15.00 por millón de tokens de salida. Son tarifas estandarizadas para la evaluación, no los importes de una factura real del proveedor.

Para normalizar el costo del arranque en frío, aplicamos la tarifa de entrada nueva a las lecturas de caché de la primera generación del agente raíz incluida en cada tarea. Esto eleva el total publicado de $60.91 a **$61.4332878**. Al dividirlo entre las 21 tareas superadas se obtienen **$2.9254 por tarea superada**. La mediana de las 30 estimaciones publicadas es de **$0.4137 por tarea**.

El cálculo incluye **1,110 de los 1,119 registros de solicitudes conservados**. Nueve solicitudes no devolvieron respuesta ni datos de uso, por lo que desconocemos su costo. Excluimos las pruebas preliminares, los intentos invalidados por problemas de infraestructura, los intentos aislados, los reintentos sustituidos por otros y el costo de los equipos. Hay datos de uso sin procesar completos para **22/30 tareas**. Los totales publicados incluyen los datos disponibles de las 30. [Desglose del cálculo](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

<details>
<summary>Condiciones de ejecución y límites de reproducibilidad</summary>

| Parámetro                  | Ejecución local de a13n                                                                                                                                  |
| -------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Commit de Agent Foundation | [`c7e2871`](https://github.com/converge-ai-labs/agent-foundation/commit/c7e287142188dd581ef37daea8fdcfa59f310857)                                        |
| Versión fija del benchmark | FrontierHarness Eval v1.0 en [`e837a70`](https://github.com/frontier-harness-eval/eval/tree/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63)                    |
| Origen de las tareas       | Selección de Terminal-Bench 2.1 y de DeepSWE v1.1                                                                                                        |
| Acceso al modelo           | Kimi K3 mediante `bailian-kimi-k3` a través de una puerta de enlace interna compatible con OpenAI, sin cambios explícitos en la configuración del modelo |
| Aplicación                 | La propia aplicación Harness UI con herramientas nativas de archivos, shell y lectura de imágenes                                                        |
| Ejecutores                 | Harbor 0.23.0 para Terminal-Bench; Pier 0.3.1 para DeepSWE                                                                                               |
| Equipo anfitrión           | Apple Silicon y macOS con OrbStack; imágenes de tareas Linux amd64 bajo emulación                                                                        |
| Fechas de evaluación       | 15 y 16 de octubre de 2026                                                                                                                               |

Usamos las instrucciones de propósito general de Harness UI y las mismas indicaciones fijas del adaptador para todas las tareas. No ajustamos las instrucciones al benchmark para reducir el consumo de tokens ni el costo de inferencia. Enviamos las instrucciones de cada tarea como solicitud del usuario y el adaptador mantuvo intacto el bucle del agente. El [procedimiento de reproducción](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/README.md) del proyecto original exige una prueba de control en las mismas condiciones para establecer la comparabilidad.

El informe público incluye los resultados seleccionados, el desglose de costos y los identificadores de los artefactos. Los artefactos originales de la ejecución local siguen siendo privados y no se han publicado los datos de tiempos necesarios para comparar las ejecuciones en condiciones equivalentes. El informe no constituye un paquete público de reproducción.

</details>

## Ejecuta a13n

Usa [Harness UI](https://a13n.dev/docs/a13n-harness-ui/) para resolver una tarea de forma interactiva o sigue la [documentación de Harness](https://a13n.dev/docs/a13n-harness/) para integrar un agente en tu aplicación de Python.

Para ver los resultados de GPT-6.1 Sol en otra versión del benchmark, consulta [Terminal-Bench 4.0: evaluación de a13n Harness](/blog/es/terminal-bench-4-benchmark/).
