---
title: Agent Composer
description: Crea, prueba y ajusta agentes mediante conversaciones en lenguaje natural, tarjetas seguras para ingresar credenciales y herramientas MCP de la plataforma.
---

**Agent Composer** es el asistente conversacional integrado de Service para crear agentes. Describe en lenguaje natural las responsabilidades del agente, las herramientas que necesita y las pautas que debe seguir. Composer consulta los modelos y las herramientas disponibles en tu espacio de trabajo, redacta una propuesta de configuración completa y te pide aprobación antes de guardar los cambios como una revisión inmutable.

Composer también configura proveedores y programaciones, analiza el uso y los costos de modelos registrados, gestiona webhooks y credenciales de tráfico saliente de los entornos y diagnostica ejecuciones.

## Abre Agent Composer

Abre **Ask Composer** debajo del selector del espacio de trabajo para conversar junto a la página que estás viendo. El campo de mensaje indica a qué página o recurso hará referencia tu próximo mensaje. Pasa el cursor por la etiqueta de la referencia o selecciónala para ver los campos que se enviarán. Quita la referencia para hacer una pregunta general o elige **Reference current page** después de navegar a otra página. En **Run options**, junto al botón para adjuntar archivos, puedes cambiar el modelo, las instrucciones o el entorno de la próxima ejecución. El primer mensaje inicia una conversación. Puedes elegir otras opciones antes de cada mensaje de seguimiento. Desde el panel puedes responder preguntas, aprobar o denegar acciones y completar formularios privados de configuración. Cuando hayas respondido a todas las solicitudes, elige **Submit responses** para continuar en la misma página. Si cierras el panel y vuelves a abrirlo, retomas la misma conversación.

En el panel o en la vista completa de una conversación con un agente, pega una captura de pantalla en el campo de mensaje. Junto al nombre del archivo aparece una miniatura. Selecciona cualquiera de los dos para abrir una vista previa más grande. Puedes enviar la imagen sola o agregar una pregunta antes de enviarla.

Para iniciar Composer, necesitas el permiso `write` en el espacio de trabajo y al menos un modelo configurado y habilitado.

1. En Console, ve a **Agents → Create with AI**.
2. Escribe lo que necesitas, por ejemplo:
   > *«Crea un agente que revise pull requests de GitHub en busca de vulnerabilidades de seguridad. Debe revisar los archivos de dependencias, verificar la validación de las entradas y señalar las comprobaciones de autenticación que falten. Usa un modelo rápido que esté disponible y muéstrame las instrucciones antes de guardar».*
3. Revisa la configuración del agente en la tarjeta interactiva de la propuesta.
4. Aprueba la operación de escritura. Una vez confirmada, Composer guarda la configuración como una revisión inicial inmutable.
5. Selecciona **Try agent** para abrir un hilo de prueba, enviar entradas de ejemplo y comprobar que el agente se comporta como esperas.
6. Para hacer ajustes más adelante, abre el agente y selecciona **Edit with AI**. Composer carga la revisión activa, tiene en cuenta la configuración existente y aplica los cambios sin modificar los demás campos.

## Configura un proveedor

Cuando un agente necesita un nuevo proveedor de modelos, una conexión MCP externa o un entorno en la nube, Composer te guía durante la configuración sin exponer los secretos:

1. Pide a Composer que configure un proveedor (por ejemplo, *«Conecta una cuenta de Anthropic para tareas que requieran razonamiento avanzado»*).
2. Composer muestra una **Private Provider Card** directamente en el chat.
3. Ingresa tu clave de API o tu token secreto en la tarjeta y selecciona **Save provider**.
4. La tarjeta cifra y envía las credenciales directamente al endpoint de Service que gestiona proveedores. Los secretos quedan fuera del contexto de los prompts del LLM, los argumentos de las herramientas y el historial de la conversación.
5. Una vez guardada la credencial, Composer recibe el ID del proveedor recién registrado y completa el resto de la configuración del agente.

## Analiza el uso y los costos

Abre **Usage**, selecciona un intervalo de tiempo y los filtros de miembro o de agente que necesites y elige **Ask Composer**. La conversación comienza con esos mismos filtros y la zona horaria del navegador. Pide totales, desgloses por modelo o agente, las sesiones con costos elevados, el uso del contexto o la latencia de las solicitudes. Las estadísticas por miembro requieren permisos de administración del espacio de trabajo. Composer indica los costos registrados de tokens del modelo en USD y el número de solicitudes sin precio asignado. Cada proveedor factura por separado sus propios servicios, incluidos los cargos de cómputo del sandbox.

## Configura webhooks y credenciales

Elige **Ask Composer** desde **Settings → Webhooks** o **Credentials**, incluidas sus páginas de detalles. Consultar o modificar webhooks requiere permisos de administración del espacio de trabajo. Para configurar credenciales necesitas el permiso de escritura. Para usar la conversación también necesitas el permiso de ejecución.

- Webhooks: inspecciona suscripciones y entregas, cambia los filtros de eventos o los endpoints, habilita o deshabilita webhooks, elimínalos y reintenta las entregas que agotaron sus reintentos. Para crear un webhook o reemplazar su clave de firma, usa una tarjeta privada. Al crearlo, guarda la clave de firma que se muestra en tu receptor y selecciona **I saved the secret**. Verifica `webhook-signature` y descarta duplicados mediante `webhook-id`. Las entregas en cola conservan su endpoint y su clave originales.
- Credenciales de entornos: crea credenciales, edita sus metadatos, rótalas, revócalas y solicita su sincronización mediante una tarjeta privada. Los dominios permitidos quedan fijos tras la creación. Si una App gestiona una credencial, cámbiala desde esa App. Una revocación en Service es permanente. Si necesitas revocar el token original, hazlo con el proveedor que lo emitió.

Los tokens y las claves de firma se envían directamente desde la tarjeta a las API existentes de Service. Composer solo recibe el estado, los ID de recursos y las versiones. Después de guardar una credencial, consulta **Session application** para seguir la propagación: las sesiones activas se actualizan de forma asíncrona y las inactivas al volver a usarse.

Si hay un conflicto, vuelve a consultar el recurso y solicita una nueva propuesta. Si no sabes si se guardó un cambio, consulta la página del recurso antes de solicitar otra escritura. Una vez confirmado el guardado, enviar o reintentar la respuesta en esa misma tarjeta abierta no repite la operación. Después de recargar la página, comprueba el estado del recurso antes de volver a crearlo.

## Qué puede hacer

Composer usa herramientas MCP autenticadas de la plataforma. Las operaciones se limitan a tus permisos en el espacio de trabajo:

| Área                        | Operaciones de Composer                                                                                                                          |
| :-------------------------- | :----------------------------------------------------------------------------------------------------------------------------------------------- |
| **Agents**                  | Crear, inspeccionar, renombrar y etiquetar agentes, publicar revisiones y establecer los valores predeterminados activos                         |
| **Models**                  | Detectar modelos existentes, registrar nuevos proveedores de modelos y ajustar la temperatura o los presupuestos de tokens                       |
| **Connections**             | Detectar y probar servidores MCP remotos, configurar la selección de herramientas y comprobar el estado de los servidores                        |
| **Skills**                  | Importar y validar repositorios públicos de Skills en GitHub o paquetes de Skills que se hayan subido                                            |
| **Environment templates**   | Crear y configurar plantillas de contenedores de Docker o de sandbox para ejecutar código de forma aislada                                       |
| **Schedules**               | Preparar programaciones cron, configurar zonas horarias, consultar cuándo tendrán lugar las próximas ejecuciones y probar los disparadores       |
| **Diagnostics & Execution** | Consultar los hilos de una sesión, inspeccionar los intentos de ejecución sin procesar, analizar trazas de pila de errores y registrar hallazgos |

Todas las operaciones de escritura (crear agentes, actualizar modelos o guardar programaciones) requieren aprobación humana explícita mediante tarjetas antes de escribir los cambios en la base de datos.

## Prepara Composer mediante la API

Puedes invocar Composer desde tu aplicación mediante la API HTTP de Service con una clave de API del espacio de trabajo:

```bash
curl --fail-with-body -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/agent-composer" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -o composer.json

jq '{id, source, preset_kind, default_revision_id}' composer.json
```

La respuesta contiene un objeto de agente con `preset_kind: "composer"` y un `id` asignado. Luego puedes enviar mensajes a este agente mediante la API estándar de `/api/v1/sessions` para crear agentes en flujos automatizados.

## Elige su modelo

Cuando inicializas Composer por primera vez, Service selecciona un modelo de tu espacio de trabajo siguiendo este orden:

1. Compara los modelos configurados con la lista de preferencias del despliegue (por ejemplo, modelos avanzados de razonamiento recientes).
2. Si ninguno coincide, selecciona el primer modelo habilitado en el espacio de trabajo.

Si el espacio de trabajo aún no tiene modelos configurados, la inicialización devuelve `409 conflict` para indicar que debes agregar uno antes de continuar.

## Reglas del agente integrado

Composer es un agente integrado con control de versiones. Puedes personalizar sus parámetros de funcionamiento:

- Abre la página de configuración del agente Composer para ajustar el esfuerzo de razonamiento, la temperatura o los límites máximos de tokens.
- Para que todas las personas del espacio de trabajo tengan un entorno predeterminado, guarda una instancia compartida o una plantilla en la configuración de Composer. Los hilos sin un entorno principal montado usan este valor predeterminado. Composer puede leer los archivos del proyecto, incluido `AGENTS.md`. En Run options, elige **No primary environment** para omitir ese entorno en una ejecución.
- En **Environment preparation**, elige cuándo debe preparar Composer el entorno. Expande **Default Session configuration** para ajustar opciones como el acceso a la red saliente de las nuevas vinculaciones al entorno principal. Las vinculaciones existentes conservan la configuración guardada.
- Agrega **Supplemental Instructions** en el editor de configuración para aplicar las normas de toda la organización (por ejemplo, *«Usa siempre snake_case en los identificadores de las herramientas»*).
- Las reglas adicionales se combinan con las directrices oficiales del sistema al iniciar la ejecución.
- Si necesitas modificar los prompts sin restricciones y mantener un entorno auditable, puedes duplicar Composer como un agente totalmente personalizado en tu espacio de trabajo.

## Usa el conjunto de herramientas en tus propios agentes

Puedes vincular a tus agentes personalizados las herramientas MCP de la plataforma que usa Composer para crear metaagentes internos especializados, como bots de monitoreo con recuperación automática o agentes que auditen el espacio de trabajo:

1. Abre la configuración del agente y expande **Advanced / Platform Features**.
2. Habilita los conjuntos de herramientas que necesites (como `agents`, `models`, `schedules` o `execution`).
3. Vincula la Skill integrada `platform-operations` para proporcionar al agente las pautas operativas estándar.
4. Habilita las herramientas básicas de consulta de archivos (`view`, `ls`, `glob`) para que el agente pueda leer los esquemas operativos:

```json title="agent_config.json"
{
  "toolsets": {
    "agents": {
      "enabled": true,
      "tools": {
        "archive_agent": { "enabled": false }
      }
    },
    "models": { "enabled": true },
    "execution": { "enabled": true }
  },
  "builtin_skills": ["platform-operations"]
}
```

Las llamadas a las herramientas de la plataforma se ejecutan dentro del ámbito de seguridad de la identidad que hace la llamada. Así se mantiene el aislamiento entre organizaciones.

### Modo de coordenadas del escritorio

Si tu agente personalizado combina la automatización del escritorio (Computer Use) con operaciones de la plataforma, indica en la configuración del entorno si las coordenadas se expresan como porcentajes normalizados o como valores absolutos en píxeles.

## Preparación del agente integrado

Antes de enviar el primer mensaje de una conversación nueva de Composer sin revisión fijada, Console prepara el agente preconfigurado si el usuario actual tiene permiso de escritura. Una definición actualizada crea una revisión candidata y conserva la revisión predeterminada elegida, la configuración del modelo y las instrucciones adicionales. Selecciona explícitamente la nueva revisión para usar sus herramientas nuevas. Las conversaciones existentes y las reanudaciones de llamadas pendientes conservan la configuración que se aceptó.

Despliega Control, Worker y Console en conjunto antes de preparar la nueva definición. Los conjuntos de herramientas `usage`, `subscriptions` y `egress_credentials` están habilitados en la nueva revisión candidata de Composer y deshabilitados de forma predeterminada en los demás agentes. No se requiere una migración de la base de datos ni completar datos históricos. Es posible que los binarios anteriores no reconozcan las nuevas claves de los conjuntos de herramientas.
