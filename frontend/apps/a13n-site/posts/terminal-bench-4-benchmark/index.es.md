---
title: 'Terminal-Bench 4.0: evaluación de a13n Harness'
description: a13n superó 36 de 62 tareas de Terminal-Bench 4.0. El costo de inferencia se estimó en 61 tareas con las tasas de aciertos de caché de Codex para cada tarea.
date: '2026-11-03'
authors: [a13n team]
report:
  title: 'a13n Harness × Terminal-Bench 4.0: Comparable pass rate and inference cost'
  url: https://github.com/converge-ai-labs/agent-foundation/discussions/1015
  author:
    name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Ejecutamos 62 tareas de Terminal-Bench 4.0 en [a13n Harness](/docs/a13n-harness/) con GPT-6.1 Sol y el esfuerzo de razonamiento al máximo. a13n superó **36 tareas (58.06%)**, frente al **58.77% de Codex 0.159.0**, cifra que recalculamos a partir de sus resultados publicados para las mismas tareas. La diferencia observada fue de unos **0.7 puntos porcentuales**.

Para las 61 tareas con registros oficiales de uso completos, estimamos un costo de inferencia de **$98.73 para a13n** y **$97.70 por ronda de Codex**. **Para estimar el costo de a13n, supusimos que la tasa de aciertos de caché de cada tarea era la de Codex.** La estimación no mide el rendimiento real de la caché de a13n ni el importe facturado. [Informe de evaluación](https://github.com/converge-ai-labs/agent-foundation/discussions/1015)

![Tasas de éxito y costos de inferencia de a13n y Codex](results.svg "Figura 1. La tasa de éxito se calcula sobre las 62 tareas comunes y el costo sobre las 61 con registros oficiales de uso completos. Para estimar el costo de a13n se aplican las tasas oficiales de aciertos de caché de cada tarea. Se excluyen los demás intentos y el costo de los equipos.")

Los costos corresponden a las ejecuciones seleccionadas o finales y excluyen los demás intentos y el costo de los equipos.

## Comparación de las mismas 62 tareas

| Condición             | a13n Harness                                                   | Codex (datos oficiales)               |
| --------------------- | -------------------------------------------------------------- | ------------------------------------- |
| Modelo y esfuerzo     | GPT-6.1 Sol, `max`                                             | GPT-6.1 Sol, `max`                    |
| Conjunto de tareas    | 62 de las 66 tareas de Terminal-Bench 4.0.0                    | Las mismas 62 tareas                  |
| Resultados puntuados  | 36 éxitos y 26 fallos                                          | 181 éxitos en 308 registros puntuados |
| Ejecuciones incluidas | Un resultado final por tarea                                   | Cinco registros finales por tarea     |
| Compilación           | Versión de desarrollo basada en `4eb06e8`, con cambios locales | Codex 0.159.0                         |

De los 310 registros finales oficiales, 308 tenían puntuaciones válidas. Excluimos del denominador de Codex los dos registros sin puntuación, pero mantuvimos las 62 tareas en la comparación. Como el número de ejecuciones incluidas difiere entre ambos sistemas, los resultados observados no permiten establecer equivalencia estadística.

## Qué mide la estimación de costos

Una de las cinco ejecuciones oficiales de `cumulative-layout-shift` carece de registro de uso. Excluimos esa tarea de la comparación de costos para ambos sistemas. En las 61 tareas restantes, el costo estimado de a13n es **$1.03 mayor por ronda**, una diferencia de aproximadamente **1.1%**.

Conservamos los recuentos de tokens de entrada y salida de a13n, aplicamos la tasa oficial de aciertos de caché de la tarea correspondiente y sumamos los importes resultantes. Al mantener constante el supuesto sobre la caché, la comparación refleja el consumo de tokens con esas tasas. La similitud de las estimaciones respalda la comparación bajo ese supuesto, pero no demuestra que el rendimiento observado de la caché ni el gasto real en inferencia sean iguales. [Método de cálculo de costos](https://github.com/converge-ai-labs/agent-foundation/discussions/1015)

Para las 62 tareas, el costo estimado de a13n es de $106.88 y el costo oficial conocido por ronda es de $102.53. Como los datos oficiales de uso están incompletos para este conjunto más amplio, los totales tienen distinta cobertura.

## Cuatro tareas excluidas por limitaciones del equipo

Terminal-Bench 4.0 contiene 66 tareas. Nuestro equipo tenía 12 hilos de CPU, unos 32 GiB de memoria y ninguna GPU NVIDIA que cumpliera los requisitos de las tareas excluidas. Omitimos estas cuatro tareas en ambos sistemas:

| Tarea excluida          | Limitación de recursos                               |
| ----------------------- | ---------------------------------------------------- |
| `fp8-rmsnorm-gemm`      | No se disponía de una GPU con la capacidad necesaria |
| `jax-speedrun-gpu`      | No se disponía de una GPU con la capacidad necesaria |
| `math-eval-grader`      | No se disponía de una GPU con la capacidad necesaria |
| `live-database-cutover` | Requiere 16 CPU; el equipo tenía 12 hilos            |

## Cómo se ejecutaron las tareas

Harbor 0.23.0 preparó el contenedor Docker de cada tarea. Usamos la propia aplicación Harness UI para dirigir el modelo con herramientas nativas de archivos y shell y conectar, cuando era necesario, las habilidades y los servicios MCP declarados en cada tarea. El verificador de cada tarea determinó si se había superado. La compilación de a13n que evaluamos incluía cambios locales sobre el commit base `4eb06e8`. **El informe público no incluye el parche ni un manifiesto de compilación completo que detalle esos cambios.** El commit base por sí solo no permite reconstruir la versión evaluada. Para repetir la evaluación con exactitud se necesitan los datos de compilación que faltan y la configuración de ejecución.

Usamos el conjunto de datos de Terminal-Bench 4.0.0. Los cambios en los recursos, los entornos, las instrucciones y los verificadores hacen que la versión del benchmark sea un factor que debe tenerse en cuenta al comparar resultados. [Notas de la versión 4.0 de Terminal-Bench](https://www.tbench.ai/news/terminal-bench-4-0)

## Ejecuta a13n

Usa [Harness UI](https://a13n.dev/docs/a13n-harness-ui/) para resolver una tarea de forma interactiva o sigue la [documentación de Harness](https://a13n.dev/docs/a13n-harness/) para integrar un agente en tu aplicación de Python.

El [informe de evaluación completo](https://github.com/converge-ai-labs/agent-foundation/discussions/1015) detalla los resultados, las exclusiones y el cálculo de costos. Para ver una evaluación con otro modelo y otras tareas, consulta [a13n Harness en FrontierHarness Eval con Kimi K3](/blog/es/frontierharness-eval-kimi-k3/).

El [entorno de trabajo para agentes de programación (en inglés)](/use-cases/coding-agent-workbench/) muestra el flujo interactivo. [Qué es la ingeniería de harness](/blog/es/what-is-harness-engineering/) explica cómo un harness ejecuta el ciclo del modelo, revisa las llamadas a herramientas y reanuda el trabajo.
