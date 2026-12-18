---
title: Modo de voz Live
description: Configura el chat de voz de Codex en la WebUI, coordina tareas mediante el Hilo Live y escucha los resultados mientras sigue el trabajo.
---

En el **modo de voz Live** puedes hablar con un Agente mediante audio bidireccional por WebRTC mientras navegas en la WebUI. Codex Live se encarga de la conversación. Un Hilo Live persistente ejecuta las tareas delegadas o coordina el trabajo en otros Hilos. Al detener la voz, las tareas siguen en curso. Consulta el resultado de cada una en el Hilo que la ejecutó.

## Activar Live

Configura un [Modelo nativo con suscripción de Codex](models-and-authentication.md#codex-model-example) e inicia sesión con una cuenta que tenga acceso a Codex Live. Abre la WebUI por HTTPS o en `localhost` desde un navegador con acceso al micrófono.

1. Abre **Settings → Chats → Live voice** (`/settings/chats#live`) y activa **Live**.
2. Abre **Voice settings** y elige un **Codex model** existente. Live requiere `authentication.kind: codex_subscription`.
3. Elige una voz compatible, como `cove` o `juniper`. Usa **Workspace files** para decidir si el ejecutor de Live puede leer y editar archivos en su propio espacio de trabajo.
4. Guarda los ajustes y pulsa **Open Live**, o abre **Live** desde el menú del espacio de trabajo.
5. Pulsa **Start voice** y concede acceso al micrófono. Espera a que aparezca **Connected** y habla con naturalidad. Puedes interrumpir la respuesta hablada.
6. Prueba una petición breve, por ejemplo: «Crea una tarea para revisar los últimos cambios de mi proyecto». Consulta los subtítulos y escucha la respuesta.
7. Pulsa **Stop** en la cabecera del espacio de trabajo o **Stop voice** en la página de Live para finalizar la llamada.

También puedes configurar Live en el archivo raíz `a13n-harness-ui.yaml`:

```yaml title="a13n-harness-ui.yaml"
live:
  enabled: true
  model: model-codex
  voice: cove
  files_enabled: true
  instructions: "Keep spoken answers concise and natural."
```

Sustituye `model-codex` por el ID de tu Modelo con suscripción de Codex y ejecuta `a13n-harness-ui config validate`. El Modelo elegido ejecuta las tareas de Live y proporciona el grupo de cuentas de suscripción para la voz. El audio usa el perfil de ejecución de Codex Live. El micrófono permanece apagado al guardar los ajustes o abrir la página de Live; se activa al pulsar **Start voice**.

## Hablar y trabajar

El Hilo Live recibe las solicitudes que requieren herramientas, archivos, conocimientos del Proyecto o coordinación. Inicia una Ejecución si está en espera o pasa las indicaciones adicionales a una Ejecución activa compatible.

1. Describe la tarea e indica el Proyecto o Hilo si forma parte de un trabajo existente.
2. El ejecutor de Live usa notas, tareas, colaboración entre Hilos, archivos opcionales del espacio de trabajo y la memoria global en archivos si está activada. Su espacio de trabajo es `<configuration-directory>/live-workspace`. No hereda el Proyecto, el shell, los servidores MCP, los plugins, las habilidades, CodeAct ni la lista de subagentes del Agente predeterminado. Para tareas más amplias, usa otros Hilos raíz o Coordinadores que dispongan de las herramientas necesarias.
3. Pulsa **Open tasks & decisions** para abrir el Hilo Live, consultar el progreso de la coordinación y resolver decisiones pendientes. Abre el Hilo de una tarea delegada para ver su ejecución y resultados en detalle.
4. Sigue navegando en la misma pestaña de la WebUI mientras hablas. El indicador **Microphone on** y el control **Stop** permanecen disponibles en la cabecera.
5. Detén la voz cuando quieras. Si también necesitas detener una tarea, cancélala en su propio Hilo.

Cada proceso de la aplicación admite un solo navegador a cargo de la voz. Si recargas la página, sales de la WebUI o pierdes la conexión, la llamada termina. Pulsa **Start voice** para volver a conectar. Si cambias los ajustes de Live durante una llamada, reinicia la voz antes de enviar otra tarea.

## Resultados e informes

Cuando el ejecutor de Live guarda un resultado correcto, envía el texto final a Codex Live para que lo lea en voz alta. Si hay decisiones pendientes, Live te dirige a su Hilo. La voz solo recibe el resultado final: la salida parcial, el razonamiento privado y la actividad de herramientas quedan fuera.

Otros Hilos raíz y Coordinadores pueden informar a una llamada activa mediante la herramienta de mensajería entre Hilos:

```python
send_thread_message(
    thread_id="live",
    message="The requested unit tests passed. Review the results in this Thread.",
    kind="report",
)
```

- `kind="report"` envía al modelo de voz texto con atribución de origen, como contexto para una actualización hablada.
- `kind="task"` envía trabajo al ejecutor de Live, sujeto a su Ejecución actual y sus decisiones pendientes.
- Los Agentes supervisados y Hilos secundarios informan mediante el Hilo o Coordinador responsable. No envían mensajes directamente a Live.
- Si la voz está desconectada, se omite el mensaje con `live_offline`. La reconexión no lo reproduce. Los resultados siguen disponibles en el Hilo de origen.

Las transcripciones finales se guardan por separado del historial de tareas. Una llamada nueva puede usar transcripciones recientes como contexto. Consulta el Hilo de origen para ver el resultado completo de la tarea.

## Privacidad y errores de conexión

El audio viaja directamente entre el navegador y OpenAI mediante WebRTC cifrado. Harness UI controla la conexión, los subtítulos y la delegación de tareas. Las credenciales de suscripción permanecen en el servidor. OpenAI procesa la voz y el contexto de conversación suministrado. El contenido de los archivos leídos por un ejecutor puede incorporarse a las solicitudes de su modelo. Los resultados enviados para una respuesta hablada pasan al contexto de voz. Ten en cuenta estos flujos al elegir el acceso a archivos y los permisos de las tareas.

| Problema habitual                       | Solución                                                                                                      |
| --------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| **Start voice** aparece desactivado     | Activa Live en **Settings → Chats → Live voice** y elige un Modelo con suscripción de Codex.                  |
| **Permiso de micrófono bloqueado**      | Permite el acceso al micrófono y usa HTTPS o `localhost`.                                                     |
| **Otro navegador controla Live**        | Detén la voz en su pestaña antes de iniciarla en otro navegador o pestaña.                                    |
| **Conexión con Codex rechazada**        | Comprueba la cuenta de suscripción elegida, su acceso a Codex Live y la conexión con ChatGPT y OpenAI.        |
| **Voz incompatible**                    | Elige una voz vigente, como `cove`. Los valores anteriores `marin` y `cedar` no permiten iniciar una llamada. |
| **Conexión interrumpida**               | Revisa el acceso a la red e inicia otra llamada manualmente.                                                  |
| **Una tarea requiere una decisión**     | Pulsa **Open tasks & decisions** y resuelve la decisión pendiente en el Hilo Live.                            |
| **El audio se cortó durante una tarea** | Consulta la tarea en su propio Hilo. La Ejecución continúa tras detener o perder el audio.                    |
