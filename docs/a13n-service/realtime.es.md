---
title: API Realtime (alfa)
description: Inicia una conversación de voz nativa en Service con OpenAI, Azure OpenAI, Gemini Live o xAI por WebRTC o WebSocket con PCM.
---

Realtime de Service conecta un cliente con un agente mediante un modelo que admite interacciones nativas en directo. El audio y el texto comparten una sola conversación, con las herramientas y el historial del agente. La API está en fase **alfa**. Los clientes deben tolerar campos adicionales y nuevos tipos de eventos.

## Inicia una conversación

Selecciona un [modelo](models.md) con una API de llamadas en tiempo real como modelo principal del agente. Desde tu backend, usa una [clave de API del espacio de trabajo](connect-application.md) con permiso `run`. Consulta las capacidades y solicita un ticket de un solo uso:

```bash
curl -fsS "${A13N_SERVICE_URL%/}/api/v1/realtime?agent_id=$AGENT_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"

curl -fsS "${A13N_SERVICE_URL%/}/api/v1/realtime/sessions" \
  -H "Authorization: Bearer $A13N_API_KEY" -H 'Content-Type: application/json' \
  -d "{\"agent_id\":\"$AGENT_ID\",\"transport\":\"websocket\"}"
```

Comprueba `can_start` y `transports` antes de crear el ticket. La consulta de disponibilidad también indica las frecuencias de muestreo de PCM, la duración máxima configurada y si el modelo admite interrupciones manuales. Consulta `accepts_images`, `supported_image_types` y `max_images_per_input` para saber qué imágenes adjuntas admite el modelo elegido.

Pasa al cliente multimedia solo la respuesta con el ticket. Canjea el ticket antes de que transcurra `expires_in` (30 segundos), conectándote a `websocket_path` en el origen de Service. Ofrece el protocolo y el ticket, en ese orden:

```js
const endpoint = new URL(ticket.websocket_path, serviceOrigin);
endpoint.protocol = endpoint.protocol === "https:" ? "wss:" : "ws:";
const socket = new WebSocket(endpoint, [ticket.subprotocol, ticket.ticket]);
socket.binaryType = "arraybuffer";
socket.onmessage = ({ data }) => {
  if (typeof data !== "string") return; // Play PCM at audio_output_hz.
  const event = JSON.parse(data);
  if (event.type === "ready") {
    socket.send(JSON.stringify({ type: "text", text: "What can you do?" }));
  }
};
```

La respuesta con el ticket incluye `session_id`, `thread_id` y `run_id`. La trama `accepted` confirma que se creó la ejecución. Espera a `ready` antes de enviar texto o contenido multimedia. La conexión con el ticket no necesita una trama de inicio aparte. Para colgar, envía `{"type":"stop"}` y detén de inmediato la captura y reproducción locales. `sealed` confirma el estado final de la ejecución. Si la conexión se cierra antes, consulta `GET /api/v1/runs/{run_id}` antes de volver a conectarte.

## Continúa una conversación o crea una rama

Envía `agent_id` en la solicitud del ticket y elige dónde iniciar la llamada:

| Objetivo                                        | Campos de la solicitud del ticket                                                                                                                                                                                                    |
| ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Iniciar una conversación nueva                  | Omite `thread_id` y `fork_run_id`. Usa `draft` para el texto inicial, `memory` para la configuración de memoria de la sesión y `memories` y `environments` para los montajes iniciales del hilo.                                     |
| Continuar la conversación                       | Pasa el `thread_id` existente para retomar el historial guardado cuando el hilo esté abierto e inactivo. Incluye ese ID al consultar la disponibilidad.                                                                              |
| Crear una rama a partir de una llamada anterior | Pasa el ID de la ejecución en tiempo real sellada como `fork_run_id` y su `agent_id` original. La rama abre un hilo nuevo en la misma sesión y hereda el historial, la revisión del agente y las opciones de la ejecución de origen. |

En un hilo inactivo puedes alternar entre ejecuciones de texto normales y llamadas en tiempo real. Para la llamada, elige una revisión con un modelo principal en tiempo real o asigna la clave del modelo en tiempo real a `options.overrides.model` en la solicitud del ticket. Si cambias el modelo de este modo, pasa la misma clave como `model` en la consulta de disponibilidad. Al volver a una [ejecución de texto normal](agents-and-runs.md#submit-a-message), elige un modelo que no sea en tiempo real. Con WebSocket, configura `audio: false` para enviar texto o imágenes compatibles y recibir respuestas de voz. WebRTC requiere entrada de audio.

## Adjunta imágenes a una llamada de voz

Adjunta imágenes antes de la llamada o mientras esté activa, con o sin texto. Console permite adjuntar archivos si el modelo elegido los admite:

- OpenAI Realtime y Azure OpenAI Realtime: hasta cuatro imágenes JPEG o PNG por mensaje.
- Gemini Live: una imagen JPEG por mensaje, porque un turno de texto solo puede usar el fotograma más reciente.
- NexusHub Live — una imagen JPEG por mensaje.
- OpenAI GPT-Live y Grok Voice: no admiten adjuntos. El adaptador de GPT-Live no envía juntos al backend visual la pregunta escrita y la imagen.

Cada imagen puede ocupar hasta 4 MiB. También se aplican los límites de subida del despliegue.

Los clientes de la API consultan `accepts_images`, `supported_image_types` y `max_images_per_input` en `GET /api/v1/realtime`. Sube cada archivo con `POST /api/v1/uploads` y conviértelo en un recurso con `POST /api/v1/assets`. Para el borrador inicial, pasa los ID de los recursos en `draft_asset_ids` al solicitar el ticket. Durante la llamada, envía `{"type":"input","text":"What do you see?","asset_ids":["ast_…"],"respond":true}` por WebSocket. Omite `text` si el mensaje solo contiene imágenes. `respond` tiene el valor `true` de forma predeterminada; usa `false` para agregar contenido sin pedir una respuesta. Los campos de texto admiten hasta 8192 caracteres. Una trama `invalid_argument` con `recoverable: true` indica que se rechazó la entrada y que puedes corregirla sin reconectarte.

## Elige un proveedor y un transporte

| API del modelo    | Proveedor             | Transportes de voz    | Entrada / salida PCM | Verificación en Service                         |
| ----------------- | --------------------- | --------------------- | -------------------- | ----------------------------------------------- |
| `openai.realtime` | OpenAI Realtime       | WebRTC, WebSocket PCM | 24 / 24 kHz          | Adaptador del proveedor y pruebas deterministas |
| `openai.live`     | OpenAI GPT-Live       | WebRTC, WebSocket PCM | 24 / 24 kHz          | Adaptador del proveedor y pruebas deterministas |
| `nexushub.live`   | NexusHub GPT-Live 1.2 | WebSocket PCM         | 24 / 24 kHz          | Prueba WebRTC local con pasarela simulada       |
| `azure.realtime`  | Azure OpenAI Realtime | WebRTC, WebSocket PCM | 24 / 24 kHz          | Adaptador del proveedor y pruebas deterministas |
| `google.realtime` | Google Gemini Live    | WebSocket PCM         | 16 / 24 kHz          | Adaptador del proveedor y pruebas deterministas |
| `xai.realtime`    | xAI Grok Voice        | WebSocket PCM         | 24 / 24 kHz          | Adaptador del proveedor y pruebas deterministas |

La tabla recoge pruebas con transportes y adaptadores simulados; no incluye llamadas reales a los proveedores. Verifica el modelo y los transportes que vas a desplegar con tus propias credenciales del proveedor.

- **WebSocket PCM:** Envía y recibe audio PCM mono de 16 bits con signo en formato little-endian, en tramas binarias. Cada trama de entrada debe contener muestras completas y ocupar como máximo 16 KiB. Remuestrea la captura a `ready.audio_input_hz` y reproduce la salida a `ready.audio_output_hz`. El alias heredado `ready.audio_hz` siempre indica la frecuencia de salida. Usa `ready.supports_interruption` para decidir si ofreces una opción de interrupción manual.
- **WebRTC:** Crea un `RTCPeerConnection` solo de audio. El campo `ice_servers` del ticket puede proporcionar la configuración STUN o TURN. Al construir la configuración del navegador, omite el nombre de usuario o la credencial opcionales en las entradas donde no se hayan proporcionado. Envía el SDP local como `{"type":"offer","sdp":"…"}` en los 10 segundos siguientes a la aceptación del WebSocket (hasta 32 768 caracteres) y aplica `answer.sdp`. Antes de iniciar el audio, espera a recibir `ready` y a que se establezca la conexión entre pares. El navegador negocia su formato multimedia de forma independiente de las frecuencias PCM que indica Service.

Las restricciones siguientes se aplican a las conexiones directas. NexusHub Live tiene su propia configuración. Las credenciales del proveedor se quedan en Service. Usa los endpoints oficiales: `api.openai.com`, `api.x.ai`, `generativelanguage.googleapis.com` o el `resource_endpoint` de Azure OpenAI en `*.openai.azure.com`. Usa la clave de API del proveedor (en OpenAI, la autenticación predeterminada usa un token Bearer). Las llamadas en tiempo real no admiten gateways personalizados, encabezados adicionales ni encabezados de afinidad de sesión. Deja `base_url` sin definir para Azure (usa `resource_endpoint`) y Gemini (usa el endpoint predeterminado).

### NexusHub Live

NexusHub debe ofrecer `POST /v1/live/tasks` con `gpt-live.v1` y `POST /v1/chat/completions`. El mismo token necesita ambos permisos. Configura `providers.nexushub_live_base_url = "https://gateway.example.com/v1"` en Control y Worker con el dominio real. Si omites el ajuste, la integración queda desactivada. Permite que Worker acceda a la pasarela HTTPS, al servicio de señalización WSS del ticket y al extremo WebRTC remoto por UDP.

En **Modelos → Añadir modelo**, selecciona un proveedor compatible de tipo `openai` con esa misma URL base. Usa autenticación Bearer con el token de NexusHub en el campo de clave API, sin cabeceras adicionales ni afinidad de sesión. Elige **NexusHub GPT-Live 1.2** (`nexushub.live`). Introduce la clave de capacidad Live seguida de `+` y el nombre de un modelo de Chat Completions con visión y llamadas a funciones, por ejemplo `live-ability+vision-planner`. Asigna el modelo guardado al agente. Comprueba `can_start` y la duración máxima antes de emitir el ticket. El límite es de 270 segundos o el del despliegue si es menor.

Usa WebSocket PCM para grabar y reproducir audio a la vez. Para compartir la pantalla, envía mensajes `{"type":"input","asset_ids":["ast_…"],"respond":false}` con un recurso JPEG existente por mensaje. Worker transmite la imagen más reciente por una pista WebRTC de solo envío. Cada carga añade almacenamiento y latencia. Con un escritorio de Computer conectado, Worker puede enviar imágenes directamente sin solicitar una respuesta. El cliente y Service no negocian una pista de vídeo sin procesar.

GPT-Live identifica cada tarea delegada con un ID. Worker envía la transcripción reciente, el último JPEG disponible, las instrucciones del agente y las definiciones de las herramientas a un segundo modelo de la misma pasarela. Este puede proponer una llamada a herramienta por tarea. El agente valida los argumentos, gestiona las aprobaciones y ejecuta la herramienta. La sesión de voz recibe el resultado en texto. Ambos modelos pueden generar costes. Confirma que la política de datos permite compartir la pantalla y la conversación con ambos.

## Gestiona subtítulos, aprobaciones e interrupciones del habla

- **Subtítulos:** Usa las tramas `transcript` para actualizar los subtítulos según `message_id` y `role` (`user` o `assistant`). Sustituye el texto actual por `text`. `final: true` indica que la transcripción terminó. Después de la llamada, consulta la transcripción guardada en los [elementos visibles de la ejecución](stream-and-read-results.md#results).
- **Aprobación de herramientas:** Muestra el `name` de la herramienta y sus `arguments` (una cadena) recibidos en `approval_required`. Devuelve `{"type":"approval","call_id":"…","approve":true}` o asigna `false` a `approve`. Cierra el aviso tras enviar la decisión o recibir `approval_expired` para ese `call_id`. Cierra todos los avisos cuando termine la conexión y consulta el resultado registrado de la herramienta para saber qué se ejecutó.
- **Interrupción con PCM:** Lleva un registro del desplazamiento en bytes, desde cero, de cada trama binaria de salida, incluso si la descartas localmente. Tras una discontinuidad en la salida, `playback_position.offset` indica el desplazamiento inicial de la trama siguiente. Al interrumpir, detén la reproducción, descarta el audio en cola y envía `{"type":"interrupt","played_bytes":6000}` (por ejemplo, si el dispositivo reprodujo 1200 bytes de la trama que empezaba en 4800). Espera a `interrupted` antes de reproducir audio nuevo. Los modelos que admiten truncamiento usan esa posición para conservar la parte ya reproducida.
- **Interrupción con WebRTC:** Silencia la reproducción local y envía `{"type":"interrupt"}`. Reactívala al recibir `playback_start` para el audio nuevo, o al recibir `playback_end` si el proveedor sigue reproduciendo la respuesta interrumpida (por ejemplo, GPT-Live). La trama `interrupted` confirma que se procesó la interrupción. Los clientes pueden reaccionar a `barge_in` cuando el servidor detecta que el usuario empieza a hablar o recibe una interrupción del proveedor. Usa `ready.supports_interruption` para decidir si muestras un botón de interrupción manual.

## Gestiona límites y fallos

El ticket devuelve el `max_duration_seconds` efectivo. Omite el campo en la solicitud para usar el máximo del servidor (30 minutos por defecto), o pide una duración entre 30 segundos y ese máximo. El temporizador empieza cuando se abre la conexión con el proveedor. Si el límite supera los 60 segundos, se emite un único `limit_warning` con `remaining_seconds: 60`. Service establece por defecto un límite de cinco minutos de inactividad en la conversación. El habla, el texto, el trabajo de las herramientas y las decisiones de aprobación cuentan como actividad. Mientras haya herramientas ejecutándose en primer plano o solicitudes de aprobación pendientes, se suspende el vencimiento por inactividad. Los operadores pueden fijar `worker.realtime_idle_seconds` en `0` para desactivar ese vencimiento. Cuando corresponda, configura `options.max_usage.requests` para limitar las solicitudes al modelo.

`ending` indica al cliente que detenga la captura y la reproducción mientras Service guarda la ejecución. Examina `sealed.status`, `sealed.reason` si está presente y el `code` de las tramas de error. Durante una actualización del despliegue, comprueba también si se recibe una trama `draining` con `code: "worker_draining"`:

| Código o motivo                                | Qué debe hacer el cliente                                                                                                   |
| ---------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| `duration_limit`, `idle_timeout`               | La ejecución terminó con estado `completed`. Inicia una llamada nueva en el mismo hilo para continuar.                      |
| `usage_limit_exceeded`, `authority_revoked`    | Espera a que cambie el presupuesto o el acceso antes de volver a empezar.                                                   |
| `invalid_argument`                             | Corrige la solicitud o la trama. Si la trama de error incluye `recoverable: true`, corrige la entrada en la misma conexión. |
| `realtime_transport_failed`, `worker_draining` | Comprueba la ejecución y el hilo. Luego espera antes de solicitar un ticket nuevo, aumentando la espera entre reintentos.   |
| `realtime_unavailable`                         | Vuelve a comprobar la disponibilidad y si Service o el proveedor están listos.                                              |
