---
title: Configura tu primer Agente
description: Conecta una suscripción a un modelo o una clave de API, elige entre control total y sandbox, y ejecuta tu primera tarea de repositorio en Harness UI.
---

Al terminar esta guía, tendrás un Agente que puede responder a un mensaje. Para empezar, [instala Harness UI](installation.md) y ten a mano una suscripción compatible o una clave de API del proveedor.

Inicia Harness UI desde el directorio donde quieras trabajar:

```console
cd your-repository
a13n-harness-ui
```

Sustituye `your-repository` por tu directorio. El asistente de configuración se abre si falta el Agente predeterminado o si no tiene un Modelo. Si ya configuraste un Agente y quieres volver a usar el asistente, sal de la interfaz de terminal y ejecuta `a13n-harness-ui setup` en el shell. Para hacerlo desde la WebUI, abre el enlace de inicio de sesión que muestra `a13n-harness-ui webui` y sigue las pantallas de configuración.

## 1. Conecta un Modelo

Un **Modelo** es una conexión guardada con un proveedor de modelos. Elige una de estas opciones para tu primera sesión:

- **Suscripción:** elige ChatGPT, Codex, Grok o GitHub Copilot. Reutiliza una cuenta que se haya detectado o sigue las instrucciones de inicio de sesión. Si quieres probar una respuesta ahora, inicia sesión antes de continuar.
- **Clave de API:** elige el proveedor o el protocolo y escribe tu clave en el campo oculto del asistente. Si usas un endpoint personalizado, indica también la URL base de su API y selecciona el protocolo que admite.

El asistente guarda la clave de API por separado del YAML del Modelo. Si ya gestionas tus credenciales, introduce `env:OPENAI_API_KEY` para leer una variable de entorno o `key:key-primary` para reutilizar una clave guardada. La variable de entorno debe estar disponible para el proceso que inicia Harness UI. Introduce las claves solo en el campo destinado a ellas. No las envíes como mensajes de conversación.

Puedes configurar la conexión ahora e iniciar sesión más tarde con `a13n-harness-ui login <provider>`. La [guía de autenticación](models-and-authentication.md#subscription-login-and-api-keys) describe cómo iniciar sesión y dónde se guardan las credenciales de cada proveedor.

## 2. Selecciona el modelo y sus opciones

Elige un modelo sugerido del catálogo integrado o introduce el ID que usa su API, respetando mayúsculas y minúsculas. Después de guardar, envía un mensaje de prueba para confirmar que tu cuenta tiene acceso. Los Modelos nuevos de la API de OpenAI usan GPT-6.2 Sol inicialmente, tanto en Responses como en Chat Completions. GPT-6.3 Astra también está disponible como opción inicial en OpenAI Responses y Codex. Los Modelos guardados conservan su configuración.

Para la primera sesión, conserva las opciones sugeridas salvo que necesites algún ajuste concreto. Puedes cambiar más adelante los [presupuestos de razonamiento y contexto](models-and-authentication.md#context-and-modality-policy). En las conexiones de Codex, **Fast** solicita el nivel de servicio prioritario. Está sujeto a la capacidad del proveedor y puede consumir más cuota.

Al configurar una conexión con clave de API, también puedes elegir un modelo de revisión de comandos (**Shell review model**). Selecciona un modelo para revisar los comandos del shell, o salta el paso para dejar la revisión desactivada. Si seleccionas uno, se crea un Modelo independiente con el mismo endpoint y la misma referencia a la clave. Cada revisión envía una solicitud adicional al modelo. La revisión de comandos y el aislamiento de la ejecución se configuran de forma independiente.

## 3. Elige los permisos de ejecución

Esta opción determina los permisos que tendrán las herramientas de archivos y comandos:

| Opción                           | Uso y efecto                                                                                                                                                        |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Full Control** (control total) | Las herramientas se ejecutan con los permisos de acceso al sistema de archivos y a la red de tu cuenta en el Host. La ejecución directa no necesita descargar Envd. |
| **Sandbox**                      | El asistente prepara el aislamiento local y verifica sus requisitos antes de guardar. Si falla una comprobación, no cambia a **Full Control**.                      |

Si eliges Sandbox, consulta los [requisitos de la plataforma](environments-and-projects.md#execution-permissions). En Windows se usa el aislamiento nativo experimental de MXC.

En el asistente de terminal, la configuración se guarda cuando terminas de elegir las opciones. En la WebUI, espera a que terminen las comprobaciones de **Workspace** y selecciona **Save and start chatting**. La preparación del sandbox puede descargar y verificar Envd. El progreso y los errores aparecen junto a la opción de ejecución y en el pie de página. Puedes cancelar la preparación o reintentar una comprobación fallida.

La terminal usa el directorio desde el que se inició. Cuando envías el primer mensaje, selecciona o crea un Proyecto de una sola raíz, sin que tengas que crear un archivo de Proyecto.

## 4. Comprueba que responde

Al terminar la configuración inicial en la terminal, se abre el cuadro de redacción. Si ejecutaste el comando `setup` directamente, volverás al shell: ejecuta `a13n-harness-ui` de nuevo. La WebUI abre una conversación vacía al guardar. La primera solicitud al modelo se envía cuando escribes y envías un mensaje.

Envía un mensaje que no requiera herramientas de archivos ni del shell:

```text
Reply with one short greeting. Do not use tools.
```

Si recibes una respuesta, el Modelo seleccionado puede atender solicitudes. Prueba ahora una tarea de solo lectura en tu repositorio:

```text
Read the README and summarize what this project does. Do not modify files.
```

Si falla el saludo, verifica el ID del modelo y la autenticación antes de revisar las herramientas. Si el saludo funciona pero la tarea de lectura falla, comprueba el directorio de trabajo y los [permisos del entorno](environments-and-projects.md). La [guía de uso cotidiano](everyday-use.md) explica cómo enviar mensajes de seguimiento, detener el trabajo y abrir conversaciones guardadas.

## Revisa la configuración guardada

Sal de la interfaz de terminal antes de ejecutar estos comandos en el shell:

```console
a13n-harness-ui config path
a13n-harness-ui config show --format json
a13n-harness-ui config validate
```

`config path` muestra las rutas de configuración y datos seleccionadas. El YAML principal contiene los valores predeterminados. Los directorios `models/` y `agents/`, ubicados junto a ese archivo, contienen los recursos de Modelo y Agente. `config validate` comprueba los archivos y sus referencias. Para verificar que el modelo responde, usa por separado la prueba anterior.

El asistente agrega el Modelo seleccionado para la conversación a `agent_creation.allowed_models`. Deja sin definir un modelo predeterminado fijo, de modo que los subagentes dinámicos heredan el Modelo de la conversación actual. Para cambiar esa política, abre **Settings → Agents** y usa **New chats & workers**, **Subagents** o **Allowed models**.

**Actualización de una instalación existente.** Revisa **Settings → Agents → Allowed models**. Las claves antiguas `subagents.dynamic.allowed_models` y `subagents.dynamic.default_model` se trasladaron a `agent_creation` en el nivel superior. Los archivos YAML existentes se siguen cargando: el cargador traslada automáticamente los valores y emite un aviso de obsolescencia. Si los valores de las claves antiguas y las canónicas no coinciden, rechaza la configuración. Al guardar en la WebUI los Modelos disponibles para la creación de agentes, los valores se migran automáticamente a `agent_creation`. Si omites `agent_creation.allowed_agents`, se permiten todos los Agentes nativos y ACP configurados. Si estableces una lista vacía, los agentes ya no podrán iniciar conversaciones ni crear workers. Con `agent_creation.allowed_models` vacío, las conversaciones nuevas y los workers usan el Modelo de su Agente configurado, y los subagentes pueden usar el Modelo de la conversación actual. Habilita la creación dinámica para activar `spawn_subagent`; su Modelo predeterminado es opcional. Si algún Agente permite explícitamente `run_thread` o `steer_thread` en `tools`, elimina esas entradas obsoletas: el cargador las rechaza. Agrega `send_thread_message` solo si quieres permitir ambos comportamientos: iniciar una ejecución en un Hilo inactivo y dar instrucciones a una ejecución activa. Si antes seleccionabas un modelo mediante `webui.sidekick`, selecciónalo ahora en esta sección y elimina el ajuste obsoleto. El cargador registra el nombre del campo antiguo si lo encuentra.

## Agrega otra conexión u otro Agente

Cuando ya funcione el primer Agente, ejecuta uno de estos comandos en el shell:

```console
a13n-harness-ui add model
a13n-harness-ui add agent
```

`add model` crea un Modelo reutilizable y puede abrir un flujo independiente para crear un Agente. `add agent` te permite reutilizar un Modelo o crear uno y, después, asignarle un nombre al Agente. Al reutilizar un Modelo se guarda una referencia, sin copiarlo ni modificarlo. Los valores predeterminados y las conversaciones existentes conservan las selecciones que ya tenían.

En la terminal, usa `/agent` para cambiar de Agente. Usa `/model` para cambiar el Modelo del Proyecto actual sin alterar las instrucciones ni las herramientas del Agente. `/model default` elimina esa selección. Para modificar la configuración en archivos, consulta las [recetas de configuración](configuration-recipes.md).

## Configuración avanzada

Ejecuta `a13n-harness-ui setup --advanced` para elegir opciones de contexto, razonamiento, revisión de comandos del shell, subagentes e instrucciones durante la configuración. Las opciones se guardan en archivos YAML editables.

La configuración normal incluye tres roles de subagente integrados que heredan el Modelo del Agente padre. En la configuración avanzada puedes habilitarlos todos o ninguno. Para seleccionar roles individuales más adelante, usa `subagents.include`. Para importar roles de Codex o Claude Code, usa el flujo independiente `/import`.

Si eliges la revisión de comandos del shell, el asistente inicializa las opciones de revisión que falten para revisar el inicio de comandos del shell y pedir aprobación cuando el riesgo sea `extra_high`. En una conexión con clave de API, si no eliges un revisor, el atajo queda deshabilitado. La configuración de Codex crea un Modelo revisor independiente y habilita la vinculación de créditos de Guardian. Los ajustes de revisión existentes se conservan. Consulta la [revisión de comandos del shell](configuration-recipes.md#configure-shell-review) para cambiar de revisor o modificar la política.

El asistente guarda las capacidades conocidas de entrada multimedia de la ruta seleccionada. Si quieres agregar imágenes, audio o video a un endpoint personalizado, primero verifica que el endpoint admita esas entradas. Consulta la [política de entrada de los Modelos](models-and-authentication.md#context-and-modality-policy).

## Cancela o recupera la configuración

En el asistente de terminal, usa las flechas arriba y abajo y la tecla Enter, o escribe el número de la opción. Esc vuelve al paso anterior; Ctrl+C o Ctrl+D cancela. Si cancelas la configuración inicial, volverás al shell.

Al cancelar, los inicios de sesión completados y las claves guardadas siguen disponibles. Si falla el guardado de varios archivos, revisa las rutas indicadas en el error antes de reintentar. Los directorios antiguos `.a13n-harness-ui-setup-recovery-*` quedan intactos.
