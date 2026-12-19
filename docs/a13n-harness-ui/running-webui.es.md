---
title: Ejecutar y reiniciar la WebUI
description: Despliega la WebUI detrás de un proxy inverso, gestiona las claves de instancia, reanuda Ejecuciones tras reinicios ordenados y consulta los registros.
---

Usa esta guía para operar una instancia de Harness UI para ti o para colaboradores de confianza. Primero [inicia la WebUI y verifica una conversación](webui.md#start-the-server). Quien accede a la instancia comparte los permisos del espacio de trabajo. Usa [Service](../a13n-service/index.md) para gestionar usuarios y ejecutar tareas de forma duradera entre workers.

## Autenticación y almacenamiento de claves

Al iniciar, el servidor imprime la dirección habitual. Si genera una clave, también imprime la clave y el enlace de acceso que la lleva en un fragmento. El navegador elimina el fragmento y, tras autenticar correctamente, guarda la clave en `localStorage` del mismo origen para las solicitudes de API. **Log out** borra la clave y cierra las vistas protegidas. Los recursos estáticos no incluyen la clave.

La clave se selecciona en este orden: `--apikey`, `A13N_HARNESS_UI_API_KEY` o una clave nueva que genera el proceso. El servidor no imprime claves proporcionadas, aunque el sistema operativo puede ver los argumentos de la línea de comandos. Se rechazan claves vacías y valores repetidos que entren en conflicto.

`--dangerous-skip-permissions` desactiva únicamente la autenticación web. Los permisos de los Agentes y las restricciones de acceso compartido siguen vigentes. No se puede combinar con una clave proporcionada. `--api-key` y `--dangerously-bypass-permission` se mantienen como alias de compatibilidad. Revisa las [opciones de la CLI](command-reference.md#webui) antes de exponer el servidor.

## Proxies inversos y direcciones públicas

1. Agrega la dirección externa al YAML raíz seleccionado. Sustituye los del ejemplo por el esquema, el host y el puerto reales:

   ```yaml
   webui:
     allowed_origins:
       - "https://workbench.example.com:8090"
   ```

2. Configura la terminación TLS y el cambio de protocolo a WebSocket. Conserva el `Host` externo (incluido el puerto) y el `Origin` del navegador. Reenvía el esquema HTTPS con `X-Forwarded-Proto: https`.

3. Si el proxy se conecta desde una dirección distinta de la de bucle local `127.0.0.1`, define `FORWARDED_ALLOW_IPS` en el entorno del proceso de la WebUI. Usa las IP o redes del proxy tal como las ve el proceso o contenedor. Configura el proxy para sobrescribir los encabezados de reenvío que suministre el cliente.

4. Reinicia la WebUI, abre la dirección externa e inicia sesión. Comprueba que funcionan una conversación y su conexión interactiva.

La comprobación de orígenes compara esquema, dominio y puerto. El ejemplo no permite además HTTP ni el puerto 443. El valor predeterminado `[]` mantiene las restricciones de la dirección de escucha. `allowed_origins: ["*"]` permite cualquier dirección. Ambos valores mantienen la autenticación y no habilitan el acceso a la API entre orígenes. Confía solo en las direcciones reales del proxy. Conserva la dirección original en los encabezados y restringe la confianza en los encabezados de reenvío para mantener las comprobaciones de admisión. Consulta [Orígenes permitidos](configuration.md#webui-allowed-origins).

La vinculación de Dispositivos devuelve rutas relativas a la raíz que se resuelven contra la URL del anfitrión vinculado y conservan el HTTPS y el puerto públicos. Tras aprobar un Dispositivo, verifica en la configuración que la conexión esté activa y que el sistema operativo otorgue los permisos de escritorio necesarios.

## Reiniciar o actualizar el servidor

1. Guarda los cambios pendientes en los editores privados.
2. Pulsa Ctrl+C una vez o envía SIGTERM. Espera a que aparezca **WebUI stopped** y termine el proceso.
3. Si vas a actualizar, espera a que el proceso termine e instala el paquete nuevo mediante el [procedimiento de instalación](installation.md).
4. Inicia el proceso nuevo con el mismo directorio de datos. Revisa las conversaciones interrumpidas y los errores de recuperación, si los hay.

El cierre ordenado guarda puntos de control de Ejecuciones raíz y secundarias, finaliza los Entornos y guarda los datos de reanudación de cada conjunto completo de tareas relacionadas. Si un conjunto tarda más, los demás pueden guardarse por separado. En el siguiente inicio se usan esos datos una sola vez para continuar el trabajo compatible en nuevas Ejecuciones. Se conservan los resultados de herramientas ya completadas y no se reenvían los mensajes originales.

`shutdown_timeout_seconds` (60 segundos por defecto) fija un único período de gracia de la aplicación, compartido entre la admisión, los puntos de reanudación y el trabajo activo. Cada fase usa el tiempo restante. Pulsa Ctrl+C de nuevo para finalizar el período de gracia y solicitar antes la cancelación. La aplicación sigue limpiando tareas y finalizando el almacenamiento.

El período de gracia no limita el tiempo total de salida. Una Ejecución raíz que aún espere una respuesta del modelo puede conservar el último punto de control de la solicitud cuando se completa la cancelación. Si una herramienta queda sin terminar o no se puede finalizar el punto de control o el Entorno, se excluye todo ese conjunto de tareas. La cancelación y la limpieza llevan tiempo. El código Python de confianza que ignora la cancelación puede retrasar la salida. Si necesitas un límite estricto, usa un supervisor de procesos externo. Deja que termine el proceso anterior antes de iniciar su reemplazo.

Si el proceso termina por la fuerza o falla, la WebUI reanuda automáticamente el trabajo raíz al arrancar con los mismos datos solo si estaba esperando la respuesta de un modelo en un punto de control persistente marcado para recuperación. El Modelo puede recibir esa solicitud otra vez y los resultados ya guardados permanecen en el historial. Las tareas secundarias asíncronas activas permiten guardar un punto de control raíz seguro, pero no se reinician. Conservan su estado guardado y, al inspeccionarlas, se informa si ya no hay un proceso local responsable. Las Ejecuciones raíz que se interrumpen al procesar herramientas, incluso si esperan una tarea secundaria, quedan fuera de esta recuperación automática. Las Ejecuciones detenidas expresamente, los Hilos archivados y las decisiones humanas pendientes mantienen su estado. Live, Bot y Memory tienen sus propias reglas de ciclo de vida.

Antes de repetir operaciones cuyos efectos no se hayan confirmado o cuya reconstrucción haya fallado, revisa el historial guardado y los registros. La recuperación valida la Ejecución original, el punto de control seleccionado y la configuración capturada antes de llamar al modelo. Si ya se intentó recuperar una vez y falló, no se repite en cada arranque. Los cuadros de redacción compartidos guardados se recuperan dentro de sus límites de retención. Las terminales nativas, las referencias de shell anteriores y los editores sin guardar quedan fuera de la recuperación. Usa versiones compatibles al reemplazar procesos de forma secuencial. Para volver a una versión anterior, esa versión debe poder leer el nuevo registro de recuperación.

## Registros y cierre del servidor

Ajusta los registros con `process.log_level` y `process.log_format`. INFO muestra la actividad normal de API y las fases de cierre con el tiempo transcurrido y el período de gracia restante. DEBUG agrega recursos estáticos, comprobaciones de salud y detalles de limpieza. Las entradas de API registran plantillas de rutas, estados, tiempos, códigos e IDs generados. Excluyen cuerpos, claves, valores de consulta y rutas nativas.

| Observación                                                            | Acción                                                                                                                              |
| ---------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| **Stopping WebUI**                                                     | Espera a que termine la limpieza. **WebUI stopped** confirma el cierre.                                                             |
| Cierre lento                                                           | Consulta la fase de la aplicación indicada. Pulsa Ctrl+C otra vez para terminar antes el período de gracia y completar la limpieza. |
| **Connection interrupted**                                             | Deja que se reconecte o elige **Retry now**. Si se detuvo el servidor, inícialo primero.                                            |
| `thread_history_continuation_changed` / `thread_continuation_conflict` | Recarga la conversación.                                                                                                            |
| `object_payload_incompatible`                                          | Revisa el objeto, la versión y los detalles de validación en los avisos de almacenamiento. Conserva el directorio de datos.         |

La reconexión actualiza el estado observado en vivo. Revisa y vuelve a enviar de forma explícita cualquier cambio o entrada que no se haya guardado. La desconexión del navegador deja en marcha las Ejecuciones y terminales. El nivel WARNING oculta el progreso habitual.

## Ciclo de vida del servidor y la aplicación

El proceso del servidor mantiene la aplicación aunque no haya navegadores conectados. Escuchar en una dirección que no sea de bucle local comparte los permisos de la instancia con una red de confianza. Usa TLS y controles de acceso adecuados. La instancia no aísla inquilinos. `/healthz` y `/readyz` exponen señales acotadas de actividad y disponibilidad sin autenticación. El servidor puede estar listo para configurarse antes de que exista un Modelo.

Los procesos compatibles de TUI y WebUI pueden usar una sola base local al actualizar el paquete. Cada lector compatible verifica directamente las tablas y columnas que necesita y conserva los registros de migraciones más recientes. Las incompatibilidades reales de almacenamiento, continuación, versión o formato de datos siguen produciendo errores. Compartir una base compatible no transfiere el control de Ejecuciones en vivo. Los binarios publicados conservan sus comprobaciones.

## Contenedores y recursos instalados

Instala la distribución Python en el equipo anfitrión. El wheel y el sdist incluyen los recursos compilados de la WebUI, así que para usarla no necesitas Node.js ni una copia del frontend. Para desplegar Harness UI en un contenedor propio, fija la versión del paquete Python y configura la dirección de escucha, la autenticación y los montajes persistentes. La imagen publicada `a13n-sandbox` se usa para los sandboxes de ejecución de Agentes con Envd.

Para desarrollar en el repositorio, `make webui` compila e instala los recursos e inicia un servidor en primer plano con configuración y datos aislados en `var/harness-ui/`. Si no se suministró una clave, imprime un enlace de acceso con una clave nueva. Usa `WEBUI_ARGS` para las opciones del servidor y `CLI_ARGS` para las globales:

```bash
make webui WEBUI_ARGS='--port 9000 --no-share-computer'
```

Consulta la [guía de desarrollo](https://github.com/converge-ai-labs/agent-foundation/blob/main/dev/harness-ui/README.md) para inicializar datos y modificar los ajustes mediante variables de entorno.

## Opciones y ámbito de configuración

La dirección de escucha, el puerto, la autenticación y el acceso compartido al anfitrión son opciones del proceso. Los orígenes admitidos que quieras agregar se definen en el YAML raíz. Consulta la [referencia de comandos](command-reference.md#webui) para ver todas las opciones.

Para crear tu propio cliente, continúa con el [flujo HTTP](http-api.md). Para integrar en el mismo proceso, usa la [aplicación Python](embedding.md). Para scripts que no necesiten servidor, usa la [ejecución puntual](automation-and-troubleshooting.md#automation-and-diagnostics).
