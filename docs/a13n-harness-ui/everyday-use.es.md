---
title: Uso de la TUI
description: Recorre repositorios, orienta al Agente, adjunta archivos, revisa aprobaciones de herramientas y retoma el trabajo guardado desde la terminal.
---

Después de completar la [configuración](setup.md), abre la interfaz de terminal de Harness UI (TUI) desde el directorio de tu repositorio:

```bash
a13n-harness-ui
```

Ejecuta `/status` para comprobar el Agente, el Modelo y el espacio de trabajo activos. Escribe una tarea y pulsa **Ctrl+O** para mostrar u ocultar los argumentos completos de las herramientas, sus resultados y los diffs.

## Cuadro de redacción, atajos y ajustes

La tecla **Enter** actúa según el estado de la Ejecución:

| Estado                 | Al pulsar Enter                                                     | Atajos de redacción y visualización                                                                                                                                                  |
| :--------------------- | :------------------------------------------------------------------ | :----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **En espera**          | Envía el borrador como un nuevo turno                               | **Ctrl+J** / **Alt+Enter**: inserta un salto de línea; **Ctrl+G**: edita el borrador en `$VISUAL`/`$EDITOR`; **Tab**: autocompleta; `$`: abre el selector de habilidades             |
| **Agente trabajando**  | Envía una indicación al Agente durante la Ejecución                 | **Ctrl+O**: muestra u oculta detalles de herramientas; **F2**: abre o cierra el panel de tareas; **Ctrl+C**: cancela la Ejecución; **Ctrl+End**: salta al final de la salida en vivo |
| **Decisión pendiente** | Confirma tu selección en la tarjeta de aprobación o pregunta activa | **Ctrl+T** / `/history`: abre la transcripción completa; **Alt+E**: muestra el texto pegado contraído (`> 1,000` caracteres); **Ctrl+D** / `/exit`: sale                             |

Cambia de Modelo o nivel de razonamiento y consulta el estado sin salir de la sesión (consulta la [referencia de comandos](command-reference.md)):

| Tarea                          | Comando                                                                      |
| :----------------------------- | :--------------------------------------------------------------------------- |
| **Cambiar de Agente o Modelo** | `/agent <agent-id>`, `/model <model-id>`, `/model default`                   |
| **Razonamiento y velocidad**   | `/thinking`, `/pro on\|off\|reset`, `/fast on\|off\|reset`                   |
| **Inspeccionar la ejecución**  | `/status`, `/environment`, `/subagents`, `/ps`, `/notes`, `/usage [details]` |
| **Pantalla y borradores**      | `/theme auto\|dark\|light`, `/mouse on\|off`, `/recover`                     |

## Aprobaciones y preguntas

En un chat guardado, `/model`, `/thinking`, `/fast` y `/pro` guardan tu selección para futuras Ejecuciones. Usa `/model default` para volver al Modelo del Agente. Al iniciar un chat nuevo, se usa el Modelo que recuerda el Proyecto.

Las preguntas asíncronas se anuncian en el cuadro de redacción mientras el Agente sigue trabajando. Pulsa **F3** o **Alt+Q**, o escribe `/questions` para abrir la tarjeta. Si hay varias solicitudes abiertas, elige una de la lista.

- Usa **Up/Down** para elegir una opción, **Space** para marcar o desmarcar una opción múltiple, o **Tab** para escribir una respuesta propia. **Enter** confirma y avanza; al confirmar la última respuesta, se envía incluso durante una Ejecución.
- Desde la lista de opciones, usa **Left/Right** para pasar de una pregunta a otra o **Ctrl+P/Ctrl+N** para cambiar de solicitud. **Esc** vuelve del editor a las opciones y, si lo pulsas de nuevo, minimiza la tarjeta. **Ctrl+C** también la minimiza. Se conservan el borrador y las respuestas sin enviar.
- Pulsa **Ctrl+X** para descartar la solicitud sin despertar al Agente. En scripts, usa `/questions list` para consultar las solicitudes abiertas y copiar el comando de respuesta.

Las aprobaciones de herramientas y las preguntas en modo `sync` ponen en pausa la Ejecución y abren una tarjeta de decisión:

- **Aprobaciones de herramientas:** Revisa el nombre, los argumentos y el resumen de riesgos. Selecciona **Approve once** para aprobar una vez, **Deny** para rechazar o **Deny with reason** para rechazar con una explicación que ayude al modelo a ajustar su plan.
- **Preguntas estructuradas:** Navega con **Up/Down**, usa **Space** para marcar o desmarcar opciones múltiples y pulsa **Enter**. Pulsa **Tab** si prefieres escribir una respuesta libre.

Personaliza los ajustes de interacción integrados en el YAML raíz o en el del Proyecto y compruébalos con `a13n-harness-ui config validate`:

```yaml
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  interaction_timeout_seconds: 120
  enable_codeact: true
```

## Adjuntos, Hilos guardados, objetivos y shell del anfitrión

- **Adjuntar archivos y capturas:** Ejecuta `/attach "path/to/file"` o pega imágenes del portapapeles con **Ctrl+V** o `/paste-image`. Los archivos del Hilo se guardan en `attachments/` (se conservan entre turnos), `tmp/` (se reutiliza entre turnos) y `tmp/tool-results/` (se limpia al terminar la Ejecución).
- **Retomar conversaciones:** Ejecuta `/resume` para recorrer los Hilos con **Up/Down** y **PageUp/PageDown**. Usa **Ctrl+A** para ver todos los Proyectos, **F2** para cambiar el nombre y **Enter** para cargar el Hilo.
- **Objetivos autónomos en varios turnos:** Empieza con `/goal` para que el Agente ejecute la tarea y verifique y audite los criterios de finalización a lo largo de varios turnos:
  ```text
  /goal Refactor the database connection pool, run the test suite, and resolve any regressions.
  ```
- **Comandos directos del shell del anfitrión:** Antepon `!` al comando (por ejemplo, `!git status` o `!pytest -q`) para ejecutarlo de inmediato en tu shell local sin consumir tokens del modelo.
