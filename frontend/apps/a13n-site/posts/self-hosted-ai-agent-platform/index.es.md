---
title: Cómo operar una plataforma autohospedada de agentes de IA
description: Inicia a13n Service con Docker Compose, separa el plano de control de los workers y sigue la recuperación de una ejecución tras el fallo de un worker.
date: '2026-12-18'
authors: [a13n team]
---

Con una plataforma autohospedada de agentes de IA, tú administras las políticas de ejecución, las credenciales y el estado persistente de las tareas. La inferencia del modelo y la ejecución de herramientas pueden ocurrir en lugares distintos. Aunque la plataforma esté en tu clúster, puede enviar instrucciones a un modelo externo y ejecutar comandos en un equipo remoto. Traza esas rutas de datos antes de decidir qué cargas de trabajo alojar en ella.

En la pila de código abierto de a13n, [Harness](/docs/a13n-harness/) ejecuta el ciclo de llamadas al modelo y a las herramientas dentro de un proceso de Python. [Harness UI](/docs/a13n-harness-ui/) ofrece un espacio de trabajo interactivo para una persona o un equipo pequeño de confianza. [Service](/docs/a13n-service/) añade una API compartida, Console, control de acceso a los espacios de trabajo y workers que pueden retomar tareas interrumpidas. Consulta las opciones de despliegue en [Elige cómo empezar](/docs/overview/choose-your-path/).

## Establece un punto de referencia local

Empieza con una conversación que solo use el modelo. Así podrás probar el registro, el almacenamiento de credenciales, la inferencia y un segundo turno con el historial guardado antes de añadir los permisos propios del sandbox.

En un equipo de desarrollo de confianza con Docker Compose y `curl`, sigue la [guía de inicio rápido de Service](/docs/a13n-service/get-started/), que usa la imagen publicada. Revisa el archivo de Compose antes de iniciar los servicios: monta el socket de Docker del host, lo que da a Service el control de ese Docker Engine.

```sh
mkdir a13n-service
cd a13n-service
curl -fL https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/deploy/docker/compose/a13n-service.yaml -o a13n-service.yaml
docker compose -f a13n-service.yaml up -d --wait --pull always
curl -fsS http://127.0.0.1:8080/readyz
```

Busca `"status":"ready"`. Abre Console en `http://127.0.0.1:8080`. Limita el acceso a la interfaz de loopback: la primera persona que se registre tendrá permisos de administrador. Si el despliegue es compartido, inicialízalo según el procedimiento para operadores antes de exponerlo a la red. El archivo de Compose original usa `latest` de forma predeterminada. Fija una versión para poder reproducir el despliegue.

Conecta un proveedor en **Modelos → Añadir modelo**. En **Agentes → Crear manualmente**, selecciona el modelo y pídele al agente que extraiga dos tareas pendientes de las notas de un proyecto. Envía un ejemplo con **Probar agente** y luego pídele que aclare la segunda tarea. Vuelve a abrir el hilo en Console y comprueba que aparezcan ambos turnos. Las llamadas al modelo pueden generar cargos en la cuenta conectada.

## Separa el procesamiento de solicitudes de la ejecución

El despliegue con Compose usa el rol `all`. Para distribuirlo entre varios hosts, coloca las réplicas de `control` detrás del punto de entrada de la aplicación y ejecuta las réplicas de `worker` en una red privada. Ambos roles deben compartir la base de datos PostgreSQL, Redis, el almacenamiento de objetos compatible con S3 y las claves de cifrado. Ejecuta estos comandos en contenedores separados con la [configuración compartida](/docs/a13n-service/configuration/):

```sh
a13n-service --config service.toml run --role control
a13n-service --config service.toml run --role worker
```

| Componente                | Responsabilidad                                                                                         | Qué verificar                                                                                              |
| ------------------------- | ------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| Control                   | API, Console, eventos enviados por el servidor y revisiones periódicas en segundo plano                 | Los clientes acceden a la URL pública prevista y pueden reconectarse al flujo de eventos.                  |
| Worker                    | Intentos de ejecución asignados temporalmente mediante Harness                                          | El worker puede acceder al modelo y al entorno de ejecución elegido. Mantén privadas las sondas de estado. |
| PostgreSQL                | Asignación de entradas, intento activo, puntero al último punto de control confirmado y resultado final | El worker de reemplazo ve el mismo estado confirmado.                                                      |
| Almacenamiento de objetos | Datos de los puntos de control, transcripciones, recursos y paquetes de habilidades                     | Todas las réplicas pueden leer los objetos a los que hace referencia la base de datos.                     |
| Redis                     | Señales de activación y progreso en tiempo real                                                         | Supervisa por separado la degradación de la disponibilidad y las lecturas de datos persistentes.           |

Con más workers, el sistema puede mantener más llamadas al modelo y operaciones de sandbox en curso. Ajusta el número de workers a las cuotas del proveedor y a la capacidad de los entornos. Añadir réplicas de Control resuelve otro problema: atender más solicitudes y mantener más conexiones de clientes abiertas.

## Qué ocurre con una ejecución cuando falla un worker

Una **ejecución (Run)** es la unidad lógica de trabajo. Un **intento (Attempt)** otorga a un worker el derecho temporal a hacerla avanzar. Para una ejecución de texto normal, el [protocolo de ejecución](/docs/a13n-service/architecture/) distingue cuatro transiciones:

1. **Aceptación.** Cuando puede comenzar la ejecución, Service le asigna la entrada y fija la revisión del agente y la configuración de ejecución.
2. **Asignación.** Un worker obtiene una concesión renovable y libera la conexión a la base de datos antes de llamar al modelo.
3. **Ejecución.** El worker guarda un punto de control con una nueva clave de objeto. Una transacción breve de PostgreSQL verifica el intento activo y actualiza el puntero al punto de control.
4. **Cierre.** Service registra el resultado, la entrada consumida y el uso acumulado hasta ese momento.

En un entorno de preproducción, detén abruptamente un worker desechable después de que suba el objeto y antes de que actualice el puntero. El objeto nuevo existe, pero el punto de control anterior sigue siendo la referencia válida. Una vez que expire la concesión y se permita otro intento, un worker de reemplazo podrá reanudar la ejecución con el mismo ID. Una escritura tardía del intento anterior no podrá mover el puntero.

Esto protege el historial de la conversación. Sin embargo, es posible que una API de gestión de incidencias ya haya aceptado una solicitud cuando el worker deje de funcionar. Asigna una clave de negocio estable a la creación de cada incidencia y consulta el sistema antes de reintentar una escritura cuyo resultado desconoces. Conserva la misma clave en todos los intentos.

| Interrupción                                                      | Registro de referencia                                              | Acción de recuperación                                                                                                              |
| ----------------------------------------------------------------- | ------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| Punto de control cargado, actualización del puntero sin confirmar | Puntero confirmado en PostgreSQL                                    | Tras vencer el arrendamiento, un nuevo intento que cumpla los requisitos reanuda desde el punto de control confirmado.              |
| Resultado incierto de una escritura externa                       | Registro del sistema externo asociado a la clave de negocio estable | Consulta el efecto antes de reintentar y conserva la misma clave entre intentos.                                                    |
| El cliente pierde el flujo de progreso                            | Nueva instantánea de sesión y elementos de la ejecución guardados   | Reconecta, reconstruye la vista en directo y lee los elementos guardados de las ejecuciones que finalizaron durante la desconexión. |

## Separa el inicio de sesión, el acceso de las aplicaciones y las credenciales de las herramientas

Para los usuarios, usa [OIDC y el control de acceso basado en roles](/docs/a13n-service/identity/). Registra la URL de retorno del despliegue en el proveedor de identidad, asigna roles según los atributos de identidad y prueba el acceso con un usuario sin privilegios. Los permisos de la organización se aplican a todos los espacios de trabajo y se suman a los de cada espacio. Un rol más limitado en un espacio de trabajo no puede revocar un permiso de toda la organización.

Si una aplicación envía tareas, crea una cuenta de servicio en el espacio de trabajo con el rol `runner` y guarda su clave de API en el backend. El rol `builder` permite modificar las definiciones de los agentes y los proveedores; `admin` permite gestionar miembros y claves. Para probar la clave de la aplicación, ejecuta un agente y comprueba que se deniegue una operación administrativa.

Mantén separadas tres credenciales: la clave con la que la aplicación se autentica ante Service, la credencial del proveedor del modelo a cuya cuenta se cobra la inferencia y la que necesite una herramienta para acceder a un sistema externo. Rotar la clave de la aplicación no debería afectar a las otras dos integraciones.

## Controla el tráfico saliente y el gasto

De forma predeterminada, Service exige HTTPS para los destinos de proveedores, MCP y webhooks. Si un endpoint interno de confianza necesita HTTP, autoriza su origen exacto en la [configuración de solicitudes salientes](/docs/a13n-service/configuration/#outbound-requests). La shell del sandbox usa otra ruta de red. Aplica la política en el [entorno de ejecución](/docs/environments/) o en el perímetro de la red y pruébala desde la propia carga de trabajo. [Envd](/docs/a13n-envd/) permite controlar el tráfico saliente en despliegues de Linux compatibles.

En **Estadísticas → Uso → Presupuestos**, establece un presupuesto diario o mensual en USD o tokens para un espacio de trabajo, agente o cuenta de servicio. Elige una zona horaria y una hora de reinicio. **Solo notificar** permite seguir admitiendo tareas. **Bloquear y notificar** impide iniciar nuevas ejecuciones cuando el uso registrado alcanza el límite.

La diferencia importa si envías un lote justo antes del reinicio. Las tareas admitidas en paralelo pueden hacer que el contador supere el límite. Además, un presupuesto en USD solo contabiliza el uso con precio conocido. Revisa por separado el uso sin precio y consulta la [guía de presupuestos y supervisión](/docs/a13n-service/monitoring/) para dirigir las alertas al equipo que pueda intervenir.

## Decide qué debe saber la próxima sesión

Un punto de control permite recuperar la tarea actual. Un [Memory Space](/docs/a13n-service/memory/) permite compartir conocimientos seleccionados con otras conversaciones. En un flujo de soporte, guarda la política de escalamiento en `global/` y las notas de cada caso en `sessions/{session_id}/`. Las ejecuciones normales ven los archivos compartidos y las notas de su propia sesión. El organizador puede leer datos de varias sesiones, así que revisa su alcance antes de activar la organización automática.

Empieza por dar acceso de lectura a los agentes que consultan la política. Concede acceso de escritura al flujo de trabajo que la mantiene. El archivo que siempre se carga de forma predeterminada es `global/MEMORY.md`. Mantenlo breve e incluye referencias a los procedimientos detallados. Haz una prueba con dos sesiones y números de caso distintos. Revisa qué archivos de memoria se usaron en cada respuesta.

## Integra el backend y ensaya la recuperación

Usa **Conectar a la aplicación** para obtener la URL de Service y el ID del agente. Los [SDK](/docs/a13n-service/sdks/) permiten implementar el flujo en Python, TypeScript, Go y Rust. Si usas [HTTP directamente](/docs/a13n-service/connect-application/), guarda en el registro de tu aplicación la clave de la solicitud y los ID del hilo, de la entrada en la bandeja y de la ejecución.

- Envía la entrada inicial a `POST /api/v1/threads`. Si se pierde la respuesta, vuelve a intentarlo con el mismo cuerpo y la misma `Idempotency-Key`.
- Sigue la entrada de la bandeja hasta que pase a `consumed` y usa su `assigned_run_id` para consultar `GET /api/v1/runs/{run_id}`. El resultado `waiting` indica que falta una decisión o el resultado de una herramienta. Envía las respuestas con una clave de solicitud nueva y sigue la ejecución sucesora.
- Consulta el progreso en el flujo de eventos en tiempo real. Cuando un cliente se reconecte, lee el resultado guardado antes de ofrecer la opción de volver a enviar la tarea.

Antes de actualizar, restaura PostgreSQL, el almacenamiento de objetos y las claves de cifrado en un mismo despliegue aislado. Lee una conversación antigua, abre un artefacto al que haga referencia y verifica la conexión con un proveedor de prueba. Cada comprobación pone a prueba una parte distinta de la copia de seguridad.

De forma predeterminada, `control` y `all` ejecutan las migraciones con un bloqueo consultivo de PostgreSQL. Los workers nunca ejecutan migraciones. Si las gestiona una tarea dedicada, desactiva `database.auto_migrate` en las réplicas que atienden solicitudes y ejecuta primero esa tarea. La [guía de operaciones](/docs/a13n-service/operations/) explica cómo comprobar si el servicio está listo, los períodos de gracia para el apagado y el orden de despliegue. Incluye en el ensayo la prueba de interrupción de una ejecución: así verificarás el mecanismo del que dependen los usuarios si un despliegue interrumpe una tarea real.

El [caso de uso de agentes gestionados en infraestructura propia (en inglés)](/use-cases/self-hosted-managed-agents/) sigue una ejecución desde el envío hasta la lectura de resultados guardados. [Claude Managed Agents y a13n Service (en inglés)](/blog/claude-managed-agents-vs-a13n-service/) compara dónde guarda ese historial cada despliegue y dónde ejecuta sus workers.
