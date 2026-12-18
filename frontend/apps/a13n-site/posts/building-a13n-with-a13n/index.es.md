---
title: Cómo desarrollamos a13n con a13n
description: Desarrollo en abierto, contratos compartidos y herramientas de colaboración que mejoramos con el uso diario.
date: '2026-11-05'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

## Principios de desarrollo

Al desarrollar a13n seguimos dos principios:

- Desarrollar y debatir en público.
- Trabajar en ciclos de reflexión, debate, práctica y validación.

### Desarrollar y debatir en público

Usamos issues y PR para que cualquiera pueda conocer los problemas, los debates sobre diseño, las tareas pendientes y los resultados de la implementación. La comunidad puede participar en todas las etapas: plantear necesidades, cuestionar diseños, aportar información, implementar cambios y validar los resultados.

También debatimos en reuniones de coordinación. Publicamos las conclusiones y sus motivos en los issues para que los desarrolladores y miembros de la comunidad que no asistieron puedan seguir los avances y retomar el trabajo con la misma información. Las tareas que surgen del debate quedan en el mismo issue, junto a la conversación que les dio origen.

### Reflexionar, debatir, poner en práctica y validar

En este ciclo colaboramos a través de issues y PR. En los issues analizamos los problemas, seguimos debatiendo y anotamos nuevas tareas. En las PR presentamos y revisamos la implementación. La reflexión y el debate nos permiten definir los objetivos, las restricciones y las responsabilidades de cada iteración. La práctica y la validación ponen a prueba esas decisiones.

Cuando llegamos a una conclusión, asignamos el issue a una persona para que se encargue de llevarla a la práctica. Esa persona elige las herramientas y los agentes que mejor se adaptan a su trabajo. Dispone de tiempo sin interrupciones y de autonomía para analizar, implementar y verificar lo que le corresponde. Si surgen dudas, puede retomar el debate en el issue o conversar por Slack o Lark.

Los problemas que detectamos al trabajar vuelven al issue. Si la práctica demuestra que nos equivocamos en una decisión anterior, reabrimos el debate y ajustamos el enfoque a la luz de los nuevos datos. Cada ronda de debate debe incorporar lo aprendido y dar paso a la siguiente acción.

Revisamos las implementaciones en las PR. Podemos integrar una PR y seguir probando los cambios en condiciones reales, o devolver la propuesta al issue para debatirla más a fondo. Los hallazgos y las nuevas tareas que surgen de la validación alimentan el siguiente ciclo de reflexión, debate y práctica.

![El ciclo de desarrollo a través de issues y PR](development-cycle.svg "Figura 1. El issue reúne el debate de la comunidad y las conclusiones de las reuniones de coordinación. La persona responsable elige herramientas y agentes para implementar y verificar los cambios y luego abre una PR. La revisión puede reabrir el debate. Tras la integración, las pruebas y el uso continúan y dan lugar a nuevos hallazgos y tareas.")

## Especificaciones y responsables

Para mantener la calidad del código nos apoyamos en las especificaciones y en los responsables de cada área. Las especificaciones definen el comportamiento, las responsabilidades y los límites del sistema. Los responsables toman decisiones de diseño y revisan los cambios en sus áreas. Tanto las personas como los agentes trabajan dentro de esos límites.

En el repositorio guardamos los diseños de producto y arquitectura aceptados en `spec/`, las propuestas y los debates en los issues y las revisiones de la implementación en las PR. Cuando cambia un contrato de diseño, actualizamos a la vez las especificaciones, la implementación, las pruebas y la documentación afectadas. Así, el diseño de referencia refleja el comportamiento real y quienes se incorporan más adelante pueden usarlo para entender, modificar y validar el sistema.

En `MAINTAINERS.md` figuran los responsables del mantenimiento por área. Elegimos a los revisores según el propósito del cambio y los límites arquitectónicos que afecta. Las rutas de los archivos sirven de referencia adicional. Si un cambio abarca varias áreas, deben revisarlo los responsables de todas ellas. Cuando cambian los límites de los módulos, también cambia el reparto de responsabilidades.

`DEVELOPMENT.md` establece nuestros criterios de calidad del código: usar conceptos de dominio coherentes, delimitar bien las responsabilidades, definir dónde reside cada regla compartida y mantener rutas de ejecución directas. Así resulta fácil seguir el estado, los efectos secundarios, el ciclo de vida de los recursos y el manejo de errores. Introducimos abstracciones para necesidades actuales y procuramos reducir la cantidad de código que hay que entender o modificar a la vez. Corregimos cada problema donde corresponde definir la regla y luego verificamos el código que la utiliza.

Exigimos lo mismo al código escrito por personas y al generado por agentes. Un cambio merece incorporarse si encaja en el diseño, resuelve un problema real y justifica sus costos de ejecución y mantenimiento. La IA no sustituye ese criterio. Al evaluar la deuda técnica, primero examinamos qué se ganó y qué se sacrificó con el diseño, si las responsabilidades están claras y si alguien sigue a cargo del mantenimiento.

![Relación entre las especificaciones, los responsables y la revisión de cambios](spec-owner.svg "Figura 2. Las especificaciones sirven de base común para implementar y revisar los cambios. Los responsables los revisan según sus atribuciones y los límites de la arquitectura. Cuando cambia un contrato de diseño, se actualizan a la vez las especificaciones, el código, las pruebas y la documentación afectados. El código escrito por personas y el generado por agentes se rigen por el mismo criterio de calidad.")

## Creamos herramientas para colaborar y mejoramos a13n al usarlas

Llevamos a cabo este ciclo de desarrollo en [a13n Harness UI](/docs/a13n-harness-ui/). El artículo complementario sobre [cómo distribuir la atención en un mismo repositorio](/blog/es/partitioning-attention-in-one-repository/) sigue un cambio desde el diseño y la implementación hasta su revisión con una mirada nueva.

Para colaborar mejor, creamos nuestro propio bot con a13n y lo conectamos a Lark, Slack y GitHub. Lo usamos en el desarrollo diario y así detectamos qué aspectos de a13n debemos mejorar.

Queremos acceder al contexto del proyecto de la misma forma desde cualquier plataforma. Podemos debatir en distintos lugares, pero al cambiar de plataforma deberíamos poder retomar las conversaciones y el trabajo sin volver a explicar los antecedentes. Nuestro bot conecta el contexto del proyecto entre conversaciones. A la vez, seguimos mejorando la forma en que a13n comparte el contexto y permite la comunicación entre hilos para que la información acompañe al trabajo.[^shared-context]

Queremos ofrecer una excelente experiencia de uso: un canal principal siempre disponible, respuestas oportunas y resultados de calidad. Ese objetivo nos impulsa a mejorar la ejecución asíncrona y la gestión del contexto. Por ejemplo, las herramientas que tardan mucho pasan automáticamente a segundo plano, podemos recibir nuevas indicaciones durante la ejecución y compactar el contexto en segundo plano. El canal principal sigue disponible para conversar mientras los agentes encargados de las tareas cuentan con el espacio y el contexto necesarios para trabajar.[^responsive-entry]

También queremos que el sistema crezca al ritmo de nuestros proyectos y tareas y siga funcionando a largo plazo. Por eso seguimos mejorando la memoria y la gestión de entornos e hilos: acumulamos conocimiento del proyecto, asignamos entornos de ejecución explícitos a las tareas y facilitamos la organización, el seguimiento y la reanudación del trabajo repartido entre varios hilos. Estas capacidades permiten colaborar a diario con el bot y se convierten en componentes reutilizables de a13n.[^long-running]

![Canales de conversación del bot, coordinación de tareas y contexto compartido del proyecto](bot-architecture.svg "Figura 3. Las conversaciones tienen lugar en Lark, Slack y GitHub. El Main de cada conversación planifica y coordina sus propios hilos Work. Un único Core por proyecto conecta el conocimiento de los distintos Main y mantiene la memoria compartida. Cada hilo conserva su propio contexto de trabajo y colabora con los demás mediante el conocimiento compartido del proyecto.")

Así ponemos a prueba nuestras propias herramientas. Las necesidades de colaboración marcan los objetivos y el uso real pone a prueba el diseño. Los problemas vuelven a los issues para debatirlos, los responsables de cada área impulsan las mejoras y, tras la revisión de las PR, volvemos a usarlas. El ciclo de reflexión, debate, práctica y validación también se aplica a nuestras herramientas y a nuestro proceso de desarrollo.

![Ciclo de retroalimentación entre las necesidades de colaboración, las mejoras de a13n y el uso diario](dogfooding-workflow.svg "Figura 4. Al colaborar buscamos mantener la continuidad del contexto, responder a tiempo y operar a largo plazo. En los issues, los problemas dan lugar a debates y tareas. La persona asignada elige las herramientas y los agentes para realizar el trabajo y abre una PR para que los responsables lo revisen. Las mejoras de a13n se incorporan al bot y al desarrollo diario, donde el uso aporta nuevos datos y plantea nuevas preguntas.")

[^shared-context]: Memoria compartida: [PR #711](https://github.com/converge-ai-labs/agent-foundation/pull/711). Coordinación entre hilos: [PR #672](https://github.com/converge-ai-labs/agent-foundation/pull/672).

[^responsive-entry]: Ejecución asíncrona e indicaciones durante la ejecución: [Issue #1130](https://github.com/converge-ai-labs/agent-foundation/issues/1130), [PR #1140](https://github.com/converge-ai-labs/agent-foundation/pull/1140), [PR #1162](https://github.com/converge-ai-labs/agent-foundation/pull/1162). Compactación en segundo plano: [PR #1241](https://github.com/converge-ai-labs/agent-foundation/pull/1241), [PR #1250](https://github.com/converge-ai-labs/agent-foundation/pull/1250).

[^long-running]: Presupuestos de memoria: [Issue #873](https://github.com/converge-ai-labs/agent-foundation/issues/873), [PR #874](https://github.com/converge-ai-labs/agent-foundation/pull/874). Ciclos de vida de los entornos: [PR #584](https://github.com/converge-ai-labs/agent-foundation/pull/584). Recuperación de recursos de los hilos: [PR #1339](https://github.com/converge-ai-labs/agent-foundation/pull/1339).
