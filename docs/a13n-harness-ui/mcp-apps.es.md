---
title: Aplicaciones MCP interactivas
description: Muestra los resultados de herramientas MCP como tarjetas interactivas en la WebUI y configura orígenes de sandbox aislados para despliegues remotos.
---

Las aplicaciones MCP convierten resultados de herramientas en tarjetas interactivas de la WebUI. Por ejemplo, un contador puede seguir respondiendo a clics después de que el Agente termine, mediante la misma conexión al servidor MCP. Esta interfaz muestra resultados y funciona por separado del [control del navegador del anfitrión](host-browser.md#browse-on-the-host).

## Activar aplicaciones para los servidores seleccionados

Necesitas una WebUI operativa y un servidor MCP que genere aplicaciones. Al activar esta opción se muestran tarjetas para las herramientas MCP que devuelven metadatos `ui.resourceUri` y un recurso `text/html;profile=mcp-app` (perfil estándar de aplicaciones MCP). El HTML del formato anterior MCP-UI no es compatible.

1. [Agrega el servidor MCP](mcp.md) en `mcp/`, dentro del directorio de configuración seleccionado. Anota su ID de recurso exacto.

2. Incorpora el siguiente fragmento al archivo raíz `a13n-harness-ui.yaml` seleccionado. Sustituye `mcp-counter` por el ID del servidor.

   ```yaml
   webui:
     mcp_apps:
       enabled: true
       servers: [mcp-counter]
   ```

3. Ejecuta `a13n-harness-ui config validate` con la misma selección de configuración. Corrige los errores antes de continuar.

4. Reinicia la WebUI, abre una conversación y pide al Agente que llame a la herramienta del servidor que genera la aplicación.

5. Comprueba que aparezca una tarjeta junto al resultado normal de la herramienta. Si no aparece, consulta [Solución de problemas](#troubleshooting).

Las aplicaciones están desactivadas por defecto. En la WebUI, los servidores seleccionados quedan disponibles para todos los Agentes raíz y subagentes sin editar sus YAML. Se mantienen los filtros y permisos de herramientas existentes. La TUI y el comando puntual `run` usan sus selecciones de MCP habituales.

Para una prueba sin cuenta, prepara el [entorno de desarrollo desde el código fuente](installation.md#run-from-source) y ejecuta desde la raíz del repositorio:

```bash
make mcp-apps-demo
```

Abre la URL de inicio de sesión que aparece, inicia una conversación y envía `[mcp-app] Open the counter.`. Activa la tarjeta y pulsa **Add one** cuando termine el Agente. El valor debería cambiar sin iniciar otro turno. Ctrl+C detiene la demostración y elimina su estado temporal. La demostración usa un modelo con respuestas programadas y un servidor stdio real. Consulta `examples/mcp-apps/README.md` en el repositorio para ver los requisitos de compilación y cómo configurar el servidor por separado.

## Abrir e interactuar

Un resultado en vivo puede mostrar su aplicación de inmediato. En el historial guardado, elige **Open App** para mostrar el resultado original conservado. Al abrirlo se usa la copia guardada, sin repetir la llamada ni conectar al servidor.

1. Elige **Activate interactions** en la tarjeta de la WebUI para crear una Vista con controles activos para esa presentación.
2. Usa los controles de la aplicación. Las solicitudes de herramientas y recursos del mismo servidor se verifican con la selección actual del Agente, la visibilidad de herramientas y sus permisos.
3. Si se requiere aprobación, inspecciona el servidor, la herramienta y sus argumentos exactos en la tarjeta de la WebUI, fuera del iframe. Después aprueba o deniega.
4. Si el resultado de una operación es incierto, usa **Check result** para consultar su acuse. Evita repetir una escritura que tal vez se haya completado.

Las llamadas desde la aplicación se bloquean con `deny` y requieren aprobación con `ask`. Una regla `review` permite ejecutar la llamada sin consultar a un modelo revisor ni a un revisor personalizado del Agente. Las llamadas del Agente conservan la política de revisión habitual. Las aplicaciones de subagentes también requieren que siga seleccionada su ruta de delegación original.

Una solicitud de una aplicación puede requerir [intervención humana de MCP](mcp.md#human-input-from-mcp-servers). Responde en la interfaz anfitriona fuera del iframe para continuar. La aplicación solo puede guardar una captura del resultado cuando la operación termina por completo.

Cada acción afecta a elementos distintos:

| Acción                                                                         | Resultado                                                                                          |
| ------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------- |
| Cerrar una Vista                                                               | Cierra los controles y las confirmaciones pendientes. Las operaciones ya enviadas pueden terminar. |
| Recargar y elegir Open App                                                     | Muestra el resultado original guardado. Los cambios interactivos de la Vista son transitorios.     |
| Reactivar                                                                      | Comprueba los permisos actuales y permite que la aplicación lea el estado actual del servidor.     |
| Finalizar una Ejecución o desconectar el navegador                             | Conserva activa la conexión al servidor si la gestiona el anfitrión y cumple los requisitos.       |
| Apagar el anfitrión, cerrar la conexión, retirar el vínculo o eliminar el Hilo | Termina la conexión. La WebUI no restaura el estado privado del servidor.                          |

Las conexiones no caducan por inactividad. Si un servidor falla, la aplicación no lo reinicia en silencio ni vuelve a ejecutar sus operaciones. Si quitas una selección MCP genérica del Agente, el servidor sigue disponible mientras esté seleccionado para aplicaciones MCP. Si lo quitas de esa selección, se retira el vínculo con capacidad de aplicaciones. Una selección genérica independiente sigue `mcp.host_owned_servers`. Los cambios se aplican al capturar la configuración de nuevas Ejecuciones.

## Incluir contexto de forma explícita

Para incluir en una solicitud un valor de la aplicación:

1. Usa la acción de la aplicación que ofrece texto o contexto estructurado.
2. Inspecciona y selecciona el valor en la tarjeta de la WebUI.
3. Escribe un mensaje en el cuadro de redacción y envíalo.

El envío incorpora los valores seleccionados de las aplicaciones montadas en la conversación de la pestaña actual. El contexto no seleccionado queda fuera y la interfaz informa si falta una selección o quedó obsoleta. El límite es de 64 KiB por valor y ocho Vistas por envío. El Modelo recibe los datos externos con su atribución de origen en las solicitudes habituales; los mensajes para orientar una Ejecución excluyen ese contexto.

Una aplicación también puede proponer un mensaje por separado. Revisa el texto y su destino, y selecciona **Send once** o **Decline** fuera del iframe. Una aplicación secundaria propone enviarlo a la conversación raíz que la controla. Si esa conversación está ocupada, rechaza la propuesta de inmediato y conserva tu borrador. Cuando no sepas si se aceptó la solicitud, revisa el acuse antes de actuar.

## Enlaces externos

Revisa el destino en la tarjeta de la WebUI y pulsa para abrirlo. La WebUI abre los enlaces HTTP(S) confirmados en otra pestaña, sin acceso de vuelta al entorno de trabajo. Rechaza enlaces con credenciales incluidas o al origen del anfitrión o del sandbox. Para abrir un enlace basta con que la tarjeta esté visible; la conexión MCP puede estar cerrada.

## Orígenes locales, de Docker y de proxy inverso

Las aplicaciones se ejecutan en un iframe de origen opaco, dentro de un proxy de sandbox de otro origen. Ese servidor pertenece a la WebUI y funciona por separado del Entorno del Agente. No sirve la API autenticada del anfitrión ni la página de acceso. Mantén los encabezados de autenticación y las cookies del anfitrión fuera de ese servidor.

### Desarrollo en el mismo equipo

Si el navegador y la WebUI se ejecutan en el mismo equipo, bastan los valores predeterminados: `127.0.0.1` y un puerto libre elegido de forma automática. Otros dispositivos no pueden acceder a esa URL local. Para acceso remoto, define un origen al que pueda llegar el navegador.

### WebUI remota o en contenedor

Si publicas la WebUI en `https://chat.example.com`, configura otro origen para el sandbox, por ejemplo, `https://apps.example.net`:

1. Incorpora este fragmento al YAML raíz con el ID de tu servidor y el nombre de host real del sandbox.

   ```yaml
   webui:
     mcp_apps:
       enabled: true
       servers: [mcp-counter]
       sandbox:
         bind: 0.0.0.0
         port: 8766
         public_url: https://apps.example.net
   ```

2. Permite que el proxy inverso acceda al puerto 8766. Dirige `https://apps.example.net/sandbox.html` al servidor del sandbox y conserva las cadenas de consulta y los encabezados de seguridad de la respuesta.

3. Usa HTTPS en los dos orígenes públicos. Mantén el tráfico del sandbox separado de los endpoints de API y autenticación del anfitrión, y no le reenvíes sus credenciales.

4. Reinicia la WebUI. Desde el navegador remoto, llama a una herramienta que genere una aplicación y verifica que su tarjeta se abra y se active.

`public_url` acepta un origen con esquema, host y puerto (por ejemplo, `https://apps.example.net`, sin ruta) distinto del origen de la WebUI. Elige un nombre de host que no reciba las cookies de dominio del anfitrión. Para un proxy en el mismo equipo, conserva `bind: 127.0.0.1` y reenvía el puerto fijo. Para pruebas HTTP locales con Docker, publica puertos distintos para la WebUI y el sandbox, e indica el origen del sandbox accesible desde el navegador.

| Ajuste               | Valor predeterminado | Cuándo cambiarlo                                                           |
| -------------------- | -------------------- | -------------------------------------------------------------------------- |
| `enabled`            | `false`              | Usa `true` para alojar aplicaciones.                                       |
| `servers`            | `[]`                 | Selecciona los IDs exactos de los recursos de servidor de aplicaciones.    |
| `sandbox.bind`       | `127.0.0.1`          | Para un proxy fuera del anfitrión, usa una dirección IP literal accesible. |
| `sandbox.port`       | `0`                  | Elige un puerto fijo para reenviarlo.                                      |
| `sandbox.public_url` | `null`               | Obligatorio si la WebUI escucha fuera de la dirección de bucle local.      |

Los wheels y sdists instalados incluyen el sandbox y los recursos compilados del anfitrión. Node.js solo hace falta para preparar los recursos desde el repositorio, no para ejecutar una WebUI instalada ni reconstruir su wheel desde un sdist.

## Solución de problemas

| Síntoma                                                                              | Comprobación o acción                                                                                                                                                                                                                                                                                                                 |
| ------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| No aparece la tarjeta                                                                | Verifica el indicador de activación y el ID del servidor, reinicia la WebUI e invoca una herramienta que genere una aplicación. El historial anterior sin metadatos de aplicación no puede mostrar tarjetas retroactivamente.                                                                                                         |
| Sandbox no disponible                                                                | Revisa la dirección de escucha, los conflictos de puerto y el origen público. Después reinicia. Los resultados de texto siguen disponibles; no hay una alternativa de HTML en el mismo origen.                                                                                                                                        |
| Falló la inicialización                                                              | El intercambio inicial del SDK entre navegador y sandbox superó los 15 segundos (las conexiones a servidores MCP no caducan por inactividad). Revisa los errores del navegador y los orígenes declarados de recursos y de la CSP.                                                                                                     |
| La activación falla tras un cambio                                                   | Puede haber cambiado un permiso, el vínculo al servidor, la ruta del subagente o el contrato original de la herramienta. Si procede, vuelve a invocarla con la configuración actual.                                                                                                                                                  |
| Se alcanzó el límite de operaciones                                                  | Cierra y vuelve a abrir la Vista expresamente. Cada Vista retiene hasta 128 solicitudes de herramientas de hasta 256 KiB cada una.                                                                                                                                                                                                    |
| Fallan recursos externos                                                             | Comprueba los orígenes exactos declarados para recursos y conexiones. No se permite el origen del anfitrión ni permisos con comodines. Los recursos externos también pueden impedir que se muestre la aplicación sin conexión.                                                                                                        |
| La aplicación requiere almacenamiento del navegador u otras funciones no disponibles | El perfil admite visualización en línea, herramientas y recursos del mismo servidor, contexto de texto o estructurado, mensajes, enlaces externos y cambios de tema. Quedan fuera el almacenamiento de origen estable, el contexto de imágenes, las herramientas para el modelo que proporciona la aplicación y la pantalla completa. |
