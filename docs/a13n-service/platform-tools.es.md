---
title: Referencia de herramientas internas de la plataforma
description: Consulta cómo los agentes de Service ejecutan herramientas de administración de la plataforma con permisos delegados por quien realiza la llamada y cambios parciales de configuración sujetos a control de versión.
---

Usa esta referencia al configurar [Agent Composer](agent-composer.md) o tus propias herramientas de plataforma. Para conectar un cliente externo, usa [MCP de administración](mcp.md).

## Herramientas internas de los agentes

Los agentes gestionados por Service usan un catálogo independiente de herramientas internas de la plataforma. El host envía la credencial de la ejecución a `/api/v1/platform-tools/`. Las claves externas del espacio de trabajo usan la conexión de administración descrita más adelante. Las herramientas internas reciben directamente los campos de la tarea y cambios parciales sujetos a control de versión. Devuelven los resultados propios de la operación sin recurrir a herramientas que exponen la API sin procesar. Por ejemplo, para cambiar el modelo de un agente, se envían `agent_id`, el `expected_version` que se obtuvo al consultar el agente y `model`. Service conserva el resto de la configuración. Las herramientas de programación construyen la invocación a partir de las instrucciones de la tarea y las opciones de ejecución. Los secretos de conexión se mantienen en la configuración de confianza o en los flujos de autorización. Las credenciales internas de ejecución no permiten eludir estos límites mediante MCP de administración externo ni mediante solicitudes HTTP directas a la API de Service.

Si tienes agentes guardados con una versión anterior, sigue el [procedimiento de migración de herramientas de plataforma](upgrade-notes.md#internal-platform-tools) antes de actualizar.

Al aplicar cambios parciales a la configuración de un agente, si indicas `base_revision_id` también debes indicar `make_default` de forma explícita. Si lo omites, se devuelve `invalid_argument`. Si falta una versión obligatoria, falla la validación. Si la versión ya no está vigente, se devuelve `precondition_failed`. Si hay un conflicto de versión, vuelve a leer la configuración actual y revisa el cambio antes de enviarlo de nuevo.

Los clientes externos usan [MCP de administración](mcp.md), con envoltorios HTTP y argumentos `request_body`.

## Uso, webhooks y credenciales de entorno

El conjunto de herramientas `usage` expone nueve operaciones de consulta ya disponibles. Requieren acceso de lectura al espacio de trabajo y, para atribuir el uso a miembros, verifican los permisos de administrador. El conjunto `subscriptions` expone tres operaciones de lectura y tres de escritura que no manejan secretos y requieren revisión. Las seis requieren que los permisos delegados al aceptar la ejecución incluyan los de administrador. El conjunto `egress_credentials` solo expone cuatro consultas sobre metadatos y aplicación de credenciales. Estos conjuntos son opcionales para los agentes ordinarios y están habilitados en la definición actual de Composer.

Las herramientas nativas de cliente `configure_webhook` y `configure_egress_credential` de Composer pausan la ejecución para mostrar formularios privados en Console. El usuario actual realiza las escrituras mediante las API HTTP existentes. Las claves y los tokens quedan fuera de los argumentos y resultados de las herramientas. Las escrituras de credenciales están excluidas tanto del MCP interno como del externo. Consulta [Composer](agent-composer.md#configure-webhooks-and-credentials) para ver el flujo de usuario, cómo se resuelven los conflictos de versión y cómo se aplican los cambios de forma asíncrona.

## Gestiona conversaciones independientes

Habilita `execution_control` para usar `create_thread`, `send_thread_message` e `interrupt_run`. Este conjunto está deshabilitado de forma predeterminada, incluso en Composer, y sus operaciones de escritura requieren revisión por defecto. Habilita `execution` para consultar el progreso y los resultados, y selecciona la skill integrada `platform-operations` para orientar al agente en el flujo de trabajo. Las llamadas requieren el permiso `run` vigente en el espacio de trabajo, dentro del alcance de los permisos registrados para la ejecución que realiza la llamada.

```json
{
  "toolsets": {
    "execution": { "enabled": true },
    "execution_control": { "enabled": true }
  },
  "builtin_skills": ["platform-operations"]
}
```

Inicia una tarea con `create_thread(agent_id="agent_...", message="Investigate the failed deployment", idempotency_key="investigation-1")`. Para elegir una revisión exacta, indica `agent_revision_id`. Omite `session_id` para crear una sesión, con `title` y `labels` opcionales. Para agregar un hilo a una sesión existente, indica `session_id` y omite los metadatos de creación de sesión. El campo opcional `environments` admite los montajes iniciales habituales. Si lo omites, se aplican los valores de entorno predeterminados del agente seleccionado.

El acuse devuelve `session_id`, `thread_id`, `entry_id`, `entry_status`, `run_id` y `run_status`. Confirma que se recibió la solicitud. Si el ID de ejecución es nulo, la entrada sigue en cola. Consulta la entrada con `get_inbox_entry` y revisa con `get_thread` los ID de la ejecución actual y de la más reciente. Luego, usa `get_run` y `list_run_items` para seguir la ejecución. Lee los resultados que te interesen mediante las referencias de `read_content`.

| Herramienta           | Comportamiento                                                                                                                                                                                                     |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `create_thread`       | Crea un hilo independiente y envía su primer mensaje de texto.                                                                                                                                                     |
| `send_thread_message` | Recibe `thread_id`, el agente o la revisión, el texto y una clave de idempotencia. `delivery="steer"` puede incorporar el mensaje a una ejecución activa compatible; `next_run` lo deja en cola para más adelante. |
| `interrupt_run`       | Recibe `run_id`. Cancela de inmediato las tareas aceptadas o solicita que las tareas en curso se detengan en un punto seguro. Consulta la ejecución para confirmar la cancelación.                                 |

Conserva la clave de idempotencia original y todos los argumentos al reintentar la creación o el envío de un mensaje si desconoces el resultado del intento anterior. Si cambias la solicitud y reutilizas la misma clave, se devuelve `idempotency_key_reused`. Si repites la solicitud exacta, se devuelve la misma entrada con su asignación y su estado actuales, siempre que sigas teniendo permiso. Puedes repetir la interrupción. Si la ejecución terminó, falló o está en espera, se devuelve un conflicto.

Los hilos independientes no están subordinados a otro agente ni entregan resultados de forma automática. No copian el historial, los encabezados MCP ni la identidad de bot de quien realiza la llamada. Usa subagentes configurados para delegar tareas entre un agente principal y sus subagentes. Enviar un mensaje no resuelve una ejecución en espera. La cancelación impide que la cola avance automáticamente hasta que una acción explícita reanude el hilo. La interrupción no archiva el hilo ni establece una pausa persistente propia del bot. El bot conserva el control de su propia asignación de sesiones y de sus pausas.

## Conecta un entorno existente

Habilita el conjunto `environments` para ofrecer `list_connectable_environments` y `connect_environment`. Las herramientas actúan con los permisos delegados de la ejecución actual sin exponer las credenciales. La consulta devuelve las instancias existentes que se pueden usar y las operaciones configuradas, sin iniciar las instancias ni verificar que estén listas.

Conecta el entorno con su ID y un alias nuevo, por ejemplo, `connect_environment(environment_id="env_...", alias="dev")`. Esto agrega un montaje con nombre a la ejecución actual. Para guardarlo también para futuras ejecuciones ordinarias, indica `persist_to_thread=true` y pasa el `expected_version` del hilo que obtuviste con `get_thread`. Si la versión ya no está vigente o el alias está en uso, se rechazan ambas escrituras. Se conservan los montajes existentes y el entorno predeterminado.

El nuevo alias solo queda disponible en la siguiente solicitud al modelo principal, cuando termine el lote actual de herramientas. No lo uses en el mismo lote, ni siquiera en una secuencia orquestada de llamadas. En el siguiente turno del modelo, comprueba el contexto de entorno actual antes de llamar a las herramientas Shell, Files o Computer con ese alias. No se requiere otro mensaje del usuario. Al usar el alias por primera vez, puede que todavía haya que preparar el entorno o que se informe que el destino no está disponible. Se siguen aplicando la configuración de herramientas del agente y los permisos del entorno.

Consulta los valores predeterminados del hilo en `get_thread.environment_mounts`, que se devuelve junto con el `version` correspondiente del hilo. Para ver los montajes aceptados de una ejecución, usa `get_run` y consulta `content.environment_mounts` con `read_content`. Los montajes exclusivos de una ejecución no aparecen en los valores predeterminados del hilo. Estas consultas leen registros; no comprueban la conexión en vivo. La recuperación conserva los montajes aceptados. Las operaciones en segundo plano ya iniciadas mantienen su alcance de entorno original.

Actualiza todas las instancias del plano de control y los workers, y aplica la migración de protección de la base de datos antes de habilitar este conjunto de herramientas. Los workers antiguos pueden leer los registros de montaje, pero no pueden aplicar las incorporaciones en vivo.
