---
title: Automatización y solución de problemas
description: Ejecuta tareas puntuales de Agentes sin interfaz desde CI o scripts, revisa los registros de diagnóstico, actualiza instalaciones y retoma Hilos interrumpidos.
---

Usa `a13n-harness-ui run` para ejecutar tareas puntuales desde scripts y CI, sin interfaz. Si se interrumpe un trabajo, consulta el estado de la operación y los puntos de control guardados antes de repetirlo.

## Automatización y diagnóstico

Después de la [configuración](setup.md), ejecuta tareas no interactivas desde el directorio del Proyecto de destino. Coloca las opciones globales antes del subcomando:

```console
# Print final text answer
a13n-harness-ui run "Review the current diff"

# Emit structured JSON operation receipt (exit 0 = completed, nonzero = failed/suspended)
a13n-harness-ui run "Review the current diff" --format json

# Continue a saved Thread or force Sandbox mode
a13n-harness-ui run "Summarize the next step" --resume thread-id --format json
a13n-harness-ui --environment-mode sandbox run "Inspect the repository"
```

Las ejecuciones puntuales funcionan en modo desatendido. Harness UI oculta las herramientas que requieren intervención externa o aprobación de antemano. La revisión del shell y las demás comprobaciones que dependen de los argumentos siguen activas. Las llamadas que requieren aprobación fallan sin suspender la Ejecución. `run --resume` conserva el Proyecto y las raíces guardadas en el Hilo. Si una decisión pendiente impide reanudarlo, respóndela con `a13n-harness-ui --resume thread-id` en una terminal interactiva.

| Síntoma                                                   | Solución                                                                                                                                                    |
| --------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Un cambio de configuración parece no aplicarse            | Ejecuta `a13n-harness-ui config validate` y `config show`. Si la edición no es válida, la configuración anterior sigue activa.                              |
| El Agente no inicia                                       | Revisa los IDs de Modelos, las claves de capacidades, los IDs de la lista de subagentes y los nombres duplicados entre los integrados y los personalizados. |
| Sandbox no supera la comprobación inicial                 | Ejecuta `a13n-harness-ui doctor` y resuelve los requisitos que indique.                                                                                     |
| Se rechaza el envío o se cierra el borrador               | Recupera el texto con `/recover`, corrige el problema indicado y vuelve a enviarlo.                                                                         |
| `[System] Retrying model request…`                        | Interrupción transitoria del proveedor. Reintenta hasta cinco veces por turno y conserva las llamadas a herramientas ya completadas.                        |
| Errores de importación al ejecutar desde el código fuente | Ejecuta `make sync` (o `make a13n-harness-ui`) después de cambiar de rama.                                                                                  |

Para controlar una sesión desde un editor u otro programa, usa [ACP](agent-client-protocol.md).

Consulta [Trazas](observation.md) para telemetría OTLP, [WebUI](webui.md) para recuperar una sesión tras reiniciar el servidor y la [referencia de comandos](command-reference.md) para la sintaxis completa de la CLI.

## Registros, actualizaciones y salida

### Informes de diagnóstico y recuperación desde puntos de control

1. **Registros e informes de fallos:** Los fallos inesperados generan `a13n-harness-ui-error-*.json` en el directorio temporal del sistema. Revísalo antes de compartirlo; Harness UI no lo sube automáticamente. Los registros interactivos se rotan en `<data-root>/logs/terminal.log` (5 MiB, tres copias) y se relacionan mediante el ID de Ejecución.
2. **Reanudar tras un cierre o un fallo:** Reabre el Hilo con el comando `a13n-harness-ui --resume <thread-id>` que aparece en la terminal y consulta `/status` y `/history`. Se conservan los resultados de herramientas completadas. Las llamadas pendientes que admiten reintentos siguen la política [`tool_recovery="declared"`](../a13n-harness/state-and-resume.md#resume-unanswered-tool-calls), con una nueva comprobación de permisos.

### Actualizar Harness UI y el entorno de ejecución de Envd

Cierra las sesiones activas de TUI y WebUI antes de actualizar una instalación de `uv tool`:

```console
a13n-harness-ui update
```

Si uv muestra `Failed to clone` al actualizar un directorio de herramientas en ZFS en Linux, usa el modo de copia. `a13n-harness-ui update` lo activa automáticamente, salvo que hayas definido un valor no vacío de `UV_LINK_MODE`. En scripts o versiones anteriores que todavía presenten ese error, ejecuta uv directamente en modo de copia:

```bash
UV_LINK_MODE=copy uv tool upgrade a13n-harness-ui
```

En la WebUI, abre **Settings → Diagnostics → About** para consultar la versión instalada, las versiones disponibles y los avisos de seguridad aplicables. La terminal muestra las nuevas versiones en un aviso del sistema. Actualiza con el gestor de paquetes con el que instalaste Harness UI.

Para omitir la comprobación de avisos una vez, pasa `--no-update-check` antes del subcomando `webui` o al iniciar la terminal. Para desactivar las comprobaciones en ambas interfaces, añade lo siguiente a `a13n-harness-ui.yaml`:

```yaml title="a13n-harness-ui.yaml"
process:
  update_check: false
```

Usa `process.terminal_update_check: false` si solo quieres desactivar el aviso en la terminal.

Para comprobar u obtener el binario `a13n-envd` que requiere Sandbox (o actualizar un daemon independiente), detén primero todas las instancias que estén usando ese directorio raíz de datos:

```console
a13n-harness-ui envd update --check
a13n-harness-ui envd update
a13n-harness-ui envd update --executable /absolute/path/to/a13n-envd
```

En macOS, si después de reemplazar el binario tienes que volver a conceder permisos de grabación de pantalla o accesibilidad, consulta [Restaurar permisos de macOS](../a13n-envd/computer-use.md#restore-macos-permissions-after-an-upgrade).
