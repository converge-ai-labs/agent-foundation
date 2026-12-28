---
title: ¿Qué es Harness Engineering?
description: Un agent harness controla qué ve el modelo, qué acciones se ejecutan y cómo se reanuda el trabajo. Sigue la publicación de un paquete desde el ciclo del modelo hasta la revisión de herramientas, los puntos de control y la evaluación.
date: '2026-12-18'
authors: [a13n team]
---

Un **agent harness** es el software que ejecuta un modelo en un ciclo, le proporciona contexto, interviene en la ejecución de acciones y conserva el estado de una decisión a otra. **Harness Engineering** consiste en diseñar esas condiciones y medir cómo afectan a la capacidad del agente para completar una tarea.

Piensa en un agente que publica un paquete. Necesita conocer el procedimiento de publicación antes de invocar la herramienta correspondiente, acceder al registro correcto durante la carga y poder comprobar si la versión existe cuando se agota el tiempo de espera. Cada requisito se aplica en un momento distinto del ciclo. Incluir los tres en el prompt del sistema orienta al modelo. El harness y la aplicación que lo aloja deciden qué ocurre en la práctica.

## Anatomía de un agent harness

En cada llamada al modelo, el harness reúne las instrucciones, el historial pertinente y las definiciones de las herramientas disponibles. El modelo puede proponer una acción. El sistema de ejecución valida los argumentos, aplica las políticas, envía la llamada autorizada e incorpora el resultado a la siguiente decisión. El ciclo también puede terminar con una salida validada, quedar en espera de una entrada o detenerse por un fallo o al alcanzar un límite.

En [a13n-harness](/docs/a13n-harness/), tres valores cambian a ritmos distintos:

| Valor          | Vigencia                                                    | En el agente de publicación                                                                     |
| -------------- | ----------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| `AgentSpec`    | Definición reutilizable                                     | Instrucciones, selección del modelo y límites de uso                                            |
| `RunBindings`  | La aplicación anfitriona lo proporciona para esta ejecución | Entorno de ejecución, habilidades seleccionadas e integraciones activas                         |
| `HarnessState` | Estado portable para continuar un hilo                      | Historial de mensajes, estado de las capacidades y estado del entorno definido por el proveedor |

La diferencia importa cuando los permisos cambian a mitad de una tarea. Un ingeniero puede aprobar la compilación y revocar el acceso al registro antes de la siguiente ejecución. El agente debe recordar qué artefacto generó y, aun así, necesitar una autorización vigente para publicarlo.

Este ejemplo muestra la transición entre dos turnos completados con éxito, con un ejecutable ya creado y dos conjuntos de recursos vinculados por la aplicación anfitriona. La serialización a JSON y la posterior deserialización indican dónde guardaría y recuperaría la aplicación un punto de control.

```python
from a13n_harness import HarnessState

first = await executable.run("Inspect the release candidate.", bindings=build_bindings)
first.output_or_raise()
saved = first.state.model_dump_json()

second = await executable.run(
    "Check whether this version is already in the registry.",
    previous_state=HarnessState.model_validate_json(saved),
    bindings=inspection_bindings,
)
assert first.thread_id == second.thread_id
assert first.run_id != second.run_id
```

La [guía de inicio rápido sin conexión](/docs/a13n-harness/getting-started/) ejecuta el ciclo de dos turnos con un modelo determinista. Para las interfaces en tiempo real, [a13n-stream-protocol](/docs/a13n-stream-protocol/) convierte observaciones como los fragmentos de texto incrementales y las llamadas a herramientas en eventos AG-UI. El navegador puede mostrar que se inició una carga mientras la aplicación anfitriona aún espera pruebas del resultado.

| Fallo observado                                                        | Capa del harness                 | Cómo verificarlo                                                                                 |
| ---------------------------------------------------------------------- | -------------------------------- | ------------------------------------------------------------------------------------------------ |
| La publicación apunta al registro equivocado.                          | Instrucciones y contexto         | Comprueba las reglas de publicación y el registro resuelto en la solicitud enviada al modelo.    |
| Una ejecución limitada a la compilación propone publicar.              | Autorización de herramientas     | Comprueba la denegación y confirma que el registro no recibió la solicitud de publicación.       |
| El worker se detiene después de que el registro acepta la publicación. | Puntos de control y recuperación | Consulta la versión y el resumen criptográfico del artefacto en el registro antes de reintentar. |

## Distribuye la atención en el momento de decidir

La ingeniería de contexto determina qué información llega al modelo. Aquí importan dos costos: cuánto espacio ocupa la entrada en la ventana de contexto y cuánto material irrelevante debe filtrar el modelo para tomar esta decisión. Un catálogo en caché sigue ocupando contexto. Un resumen conciso de una compilación fallida puede omitir justo la línea que revela que se eligió una arquitectura de destino incorrecta.

Mantén a mano el nombre del artefacto, la versión, el hash y la comprobación que falló para la decisión actual. Deja disponible el registro completo de compilación para consultas puntuales. Si tienes una biblioteca extensa de procedimientos, distingue entre las habilidades vinculadas a la ejecución y el subconjunto que se describe en las instrucciones iniciales.

Una habilidad de publicación puede declarar en `SKILL.md` un comando que la active. Por ejemplo, esta regla reconoce el comando de CLI ficticio `site-cli publish`:

```yaml
expose-in-instructions: false
triggers:
  - shell: [site-cli, publish]
```

Si el modelo propone ese comando sin haber leído la habilidad, Harness pausa la llamada antes de enviarla. El modelo puede leer el procedimiento, verificar el destino y cambiar los argumentos. La [inyección de habilidades bajo demanda](/blog/es/just-in-time-skill-injection/) reduce el prompt inicial a cambio de trabajo adicional en la primera coincidencia. Una regla demasiado amplia que active una docena de procedimientos vuelve a crear el problema de atención justo al llamar a la herramienta.

Cuando quien escribe un parche también lo revisa, surge otro problema. Comprimir el historial del autor conserva los supuestos en los que se basa el parche. En cambio, un revisor puede empezar con el contrato, el diff y los resultados de las pruebas. En [Cómo repartir la atención en un mismo repositorio](/blog/es/partitioning-attention-in-one-repository/) explicamos cómo usamos conversaciones independientes en [Harness UI](/docs/a13n-harness-ui/) para separar ambas tareas.

## Concede a la herramienta solo los permisos que necesita

Un procedimiento de publicación puede pedirle al modelo que compruebe la URL de un registro. La herramienta decide qué argumentos son válidos. La aplicación anfitriona decide si la llamada requiere aprobación. El [entorno de ejecución](/docs/environments/) determina a qué archivos y destinos de red puede acceder realmente el comando.

Supongamos que durante la compilación se ejecutan scripts de paquetes incluidos en un pull request. Revisar a fondo la llamada de publicación sirve de poco si esos scripts ya tienen el token de publicación. Ejecuta la compilación sin esa credencial. Pasa el artefacto revisado y su hash a una etapa de publicación independiente. En despliegues de Linux compatibles, el [control de tráfico saliente de Envd](/docs/a13n-envd/egress/) puede inyectar un secreto en una solicitud HTTPS autorizada fuera del proceso del comando.

Queda por determinar qué acepta el endpoint autorizado. Una regla de destino puede permitir el acceso a un registro que aloja muchos paquetes. Limita la credencial a la operación prevista y verifica la identidad del paquete antes de enviar la solicitud.

## Recupera el resultado de la operación, no solo la conversación

La herramienta de publicación envía un paquete. El registro lo acepta. El worker deja de funcionar antes de que el resultado de la herramienta se guarde en un punto de control persistente. El worker de reemplazo ve la misma llamada sin respuesta que vería si la solicitud nunca hubiera salido del equipo.

> La ausencia de un resultado de la herramienta te dice qué sabe el agente. No te dice qué cambios confirmó el registro.

Harness usa la declaración `recovery_retryable()` de la herramienta y la política de reanudación para determinar qué llamadas sin respuesta puede reintentar con permisos actualizados. Si se interrumpe una publicación, consulta el registro por paquete y versión. Si el hash coincide, registra la operación como exitosa. Si difiere, detente y resuelve el conflicto. Si el registro no puede dar una respuesta definitiva, deja el resultado pendiente de confirmación.

La aplicación anfitriona se encarga de la [persistencia de los puntos de control](/docs/a13n-harness/state-and-resume/). Una aplicación de un solo proceso puede guardar el estado al final de cada turno. Si usa varios workers, también debe impedir que uno con información desactualizada sobrescriba avances posteriores y guardar las aprobaciones pendientes junto con el estado al que corresponden. [Del harness a la aplicación de agentes](/blog/es/from-harness-to-agent-app/) muestra cómo se reparte esa responsabilidad en [Service](/docs/a13n-service/).

## Evalúa el ciclo completo

Un sistema de evaluación proporciona al agente un estado inicial, un presupuesto y un método independiente para calificar el resultado. Para esta tarea de publicación, provoca un fallo entre la confirmación del registro y la respuesta de la herramienta. Después de la recuperación, inspecciona el registro de paquetes y el historial de solicitudes. Si hubo un segundo intento de carga, la prueba debe fallar aunque la respuesta final sea correcta.

Cambia una sola condición a la vez. Con las mismas tareas y el mismo modelo, compara la entrega anticipada de habilidades con la entrega por activación. Registra el éxito de las tareas, los tokens de entrada, la latencia hasta la primera acción útil y las llamadas detenidas para revisión. Incluye tareas que nunca llegan a publicar: pagan el costo inicial del catálogo sin aprovecharlo.

Dos evaluaciones publicadas ilustran por qué conviene indicar junto a la puntuación qué se incluyó en la medición:

- En [Terminal-Bench 4.0](/blog/es/terminal-bench-4-benchmark/), GPT-6.1 Sol superó 36 de 62 tareas. La estimación del costo de inferencia se basó en las 61 tareas con registros oficiales de uso completos y en los supuestos de Codex sobre los aciertos de caché por tarea.
- En [FrontierHarness Eval](/blog/es/frontierharness-eval-kimi-k3/), Kimi K3 superó 21 de las 30 tareas seleccionadas. Tres pruebas locales de DeepSWE superaron los 3600 segundos, un límite que se observa en los datos de referencia. Las fases que se incluyen al medir el tiempo afectan a la comparación.

Para el agente de publicación, la prueba de regresión más útil puede ser una sola carga interrumpida. Obliga a precisar en el diseño de dónde proceden los permisos, qué se conserva tras un fallo y qué observación basta para dar la operación por exitosa.

El [entorno de trabajo para agentes de programación (en inglés)](/use-cases/coding-agent-workbench/) aplica las mismas comprobaciones al trabajo con un repositorio.
