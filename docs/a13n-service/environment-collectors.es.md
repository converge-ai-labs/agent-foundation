---
title: Administra los recolectores de entornos
description: Configura recolectores de telemetría con escritura remota y OTLP para sandboxes gestionados y dispositivos Envd con conexión inversa en Service.
---

Consulta esta referencia de operación después de verificar [un primer gráfico con Local Cache](environment-monitoring.md). Decide dónde recolectar y conservar las muestras, configura un recolector solo si lo necesitas y verifica por separado la ingesta y la cobertura de las consultas. Los administradores del espacio de trabajo seleccionan las fuentes de datos; los operadores del despliegue gestionan los procesos y las credenciales de los recolectores.

## Elige una fuente de datos

Decide por separado cómo recolectar las muestras y dónde consultar el historial. El recolector envía las muestras al almacenamiento; el backend de consultas permite que Console las lea.

| Recolección | Cuándo elegirla                                                     | Qué configurar                                                                        |
| ----------- | ------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| `proxy`     | Quieres gráficos temporales o conexiones inversas de dispositivos.  | Service y Redis; opcionalmente, exportación OTLP por HTTP y un backend de consultas.  |
| `native`    | Un destino Envd gestionado debe exportar las muestras directamente. | Un receptor OTLP; agrega un backend de consultas para los gráficos.                   |
| `pull`      | Quieres que vmagent o Alloy consulte las métricas de los destinos.  | Un recolector y su cadena de envío; agrega un backend de consultas para los gráficos. |
| `external`  | Ya gestionas la ingesta.                                            | Un backend de consultas HTTP de Prometheus.                                           |

**Local Cache** es la fuente de proxy integrada y tiene una configuración fija. Los administradores del espacio de trabajo pueden crear fuentes personalizadas en Console o mediante `POST /api/v1/metrics-data-sources`. Por ejemplo, este cuerpo de solicitud configura la exportación nativa y un destino de consulta independiente:

```json
{
  "name": "Production metrics",
  "config": {
    "collection": "native",
    "export": {"endpoint": "https://ingest.example.com/v1/metrics", "protocol": "http/protobuf"},
    "query": {"endpoint": "https://metrics.example.com", "scope_labels": {"workspace_id": "ws_example"}}
  },
  "export_credentials": {"headers": {"Authorization": "Bearer <write-token>"}},
  "query_credentials": {"headers": {"Authorization": "Bearer <read-token>"}}
}
```

Sustituye los endpoints, las etiquetas y los tokens por los de tu backend. Luego selecciona en el entorno la fuente que devuelve la API. Para la exportación nativa por HTTP, usa la URL completa de métricas; para gRPC, usa el origen del receptor. La exportación por proxy admite HTTP/protobuf. En los endpoints de consulta, usa la URL base de la API, sin `/api/v1/query` ni `/api/v1/query_range`. Comprueba la política de endpoints del despliegue, la confianza TLS y la conectividad de red para cada destino.

Las credenciales se cifran y son de solo escritura; las respuestas indican si hay una configurada. Al actualizar, omite la credencial para conservarla, envía `null` para borrarla o proporciona un objeto para sustituirla. Si cambias el destino, debes sustituir o borrar explícitamente su credencial. Usa [actualizaciones condicionales](http.md#concurrency-control). Antes de eliminar una fuente, desvincula todos sus entornos y dispositivos.

En el backend, limita las credenciales de lectura a los datos autorizados para el espacio de trabajo. Las etiquetas de alcance filtran las consultas integradas; las consultas PromQL personalizadas requieren permisos de administración del espacio de trabajo y pueden acceder a datos fuera de esas etiquetas. Los endpoints de monitoreo están destinados a personas y aplicaciones y quedan fuera de las herramientas de agentes y de MCP. Los errores de consulta del backend aparecen directamente en la interfaz, sin recurrir a Local Cache.

> [!WARNING]
> La exportación nativa entrega la credencial de escritura al proceso de destino. Quienes ejecuten tareas allí, sean usuarios o agentes, pueden leerla y reutilizarla. Usa credenciales de solo escritura limitadas al receptor y confía en quienes puedan ejecutar tareas dentro de ese ámbito de ingesta. Las etiquetas no permiten autenticar el origen de las muestras. Elige `pull` o `proxy` si las credenciales del receptor deben quedar fuera del destino.

## Confirma una configuración predefinida del despliegue

Un operador puede ofrecer una configuración predefinida de recolección `pull` y consulta a una lista explícita de espacios de trabajo. En un espacio autorizado, un administrador puede usarla para crear una fuente:

1. Abre **Add data source** y revisa el recolector y el endpoint de consulta que aparecen en el formulario.
2. Deja **Use deployment query credentials** en **No** o selecciona **Yes** para usar el token de lectura actual del despliegue en su endpoint original. Si editas el endpoint, la selección se restablece.
3. Selecciona **Save data source** y vincula la fuente a un entorno. La configuración predefinida no crea ninguno de esos recursos automáticamente.

Si la carga falla, vuelve a intentarlo o selecciona **Configure manually**. Si cambió la configuración predefinida pública, vuelve a abrir el formulario. Al heredar las credenciales, el servidor guarda una copia cifrada y el navegador no recibe el token. Si después se rotan las credenciales del despliegue o se elimina la configuración predefinida, las fuentes guardadas no cambian: sustituye sus credenciales de forma explícita.

Los clientes de la API consultan `GET /api/v1/metrics-data-sources/deployment-preset` y crean la fuente con el `deployment_preset_revision` devuelto y, si corresponde, `use_deployment_query_credentials: true`. Puedes heredar las credenciales de consulta o especificarlas, pero no ambas cosas. La consulta de la configuración predefinida requiere permisos de administración y devuelve `null` si el monitoreo está deshabilitado, el recolector no está configurado o el espacio de trabajo no está autorizado. La lista de permitidos determina qué espacios de trabajo pueden consultar la configuración predefinida. Aplica el aislamiento efectivo de las consultas en el backend de métricas.

Los operadores configuran los valores predefinidos en la [configuración de Service](configuration.md#environment-monitoring) o en el [despliegue con Helm](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes#environment-monitoring-collectors).

## Configura un recolector opcional

Sigue esta sección si usas la recolección `pull`. Service escribe un fragmento de configuración de recolección y solicita recargas. La cadena de envío del recolector se encarga de entregar las muestras al almacenamiento. Configura por separado el endpoint de consulta del historial.

Si gestionas vmagent con Helm, habilita `monitoring.vmagent.enabled` y configura el destino de escritura remota. El chart proporciona un proceso de escritura dedicado, fragmentos compartidos protegidos, recarga por loopback y una cola de reenvío persistente. Sigue las [instrucciones de operación de Helm](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes#environment-monitoring-collectors) para vaciar la cola y retirar el recolector. El PVC se conserva al deshabilitarlo o desinstalarlo. Aísla cualquier nodo inaccesible antes de forzar su reemplazo.

Para una instalación externa de vmagent o Alloy:

1. Monta un **directorio** compartido y protegido en Service y en el recolector. Los archivos generados se reemplazan de forma atómica, por lo que no sirve montar un solo archivo.
2. Usa UID de proceso compatibles para que ambos puedan leer los fragmentos con permisos `0600`. Los fragmentos contienen credenciales de los puntos de escucha que también autorizan el acceso por EIP.
3. Usa un almacenamiento que admita bloqueos consultivos POSIX y cambios de nombre atómicos. Cualquier proceso de escritura que sustituya al anterior debe usar el mismo directorio.
4. Establece `writer = true` en un solo proceso `all` o `control` por recolector. Las demás réplicas de la API anuncian el mismo recolector con `writer = false`.
5. Permite que el recolector acceda a los puntos de escucha HTTP de los destinos y que el proceso de escritura acceda al endpoint de recarga protegido. Service agrega `/-/reload` al origen o al prefijo del gateway configurado. Si necesitas `headers` para la recarga, configúralos en los ajustes protegidos de Service.

### vmagent

Crea el archivo `a13n-managed.yml` con el contenido `[]` en el directorio compartido y asígnale permisos `0600`. Incluye la ruta del archivo tal como la ve el recolector en la configuración existente de vmagent:

```yaml
scrape_config_files:
  - /etc/vmagent/a13n/a13n-managed.yml
```

Conserva los trabajos de recolección y el valor de `-remoteWrite.url` que ya tienes. Configura Service con su propia ruta de montaje:

```toml
[monitoring.collectors.vmagent]
directory = "/var/lib/a13n/vmagent"
endpoint = "http://vmagent:8429"
allow_http_reload = true
writer = true
```

Service solo reemplaza `a13n-managed.yml`, que contiene la lista de trabajos de recolección, y luego solicita la recarga. La configuración principal y los ajustes de envío siguen a cargo del operador.

### Grafana Alloy

Ejecuta Alloy con un directorio de configuración que contenga el receptor y las cadenas de procesamiento. Si la configuración define `prometheus.remote_write "metrics"`, indica a Service que use ese receptor:

```toml
[monitoring.collectors.alloy]
directory = "/var/lib/a13n/alloy"
endpoint = "http://alloy:12345"
allow_http_reload = true
receiver = "prometheus.remote_write.metrics.receiver"
writer = true
```

Monta el mismo directorio en Alloy. Service solo reemplaza `a13n-managed.alloy`. El receptor indicado, el destino y las credenciales deben estar ya configurados en tus propios archivos. OpenTelemetry Collector y Prometheus Server pueden formar parte de cadenas que gestione el operador, pero Service no proporciona un adaptador para configurar su recolección.

### Conciliación y retirada

Crea una fuente con la configuración `{"collection":"pull","collector":"vmagent"}` o `{"collection":"pull","collector":"alloy"}` y una configuración `query` independiente para los gráficos. Vincúlala a un destino HTTP compatible y comprueba cada etapa:

| Comprobación                                | Qué confirma                                       | Siguiente comprobación                                                                 |
| ------------------------------------------- | -------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `/api/v1/metrics-data-sources/capabilities` | Hay un recolector configurado.                     | Consulta el estado de `/metrics/collector` en el entorno.                              |
| `reload_requested`                          | El recolector aceptó la solicitud de recarga.      | Revisa la configuración aplicada y el estado de la recolección en el recolector.       |
| Recolección correcta                        | El recolector puede leer las métricas del destino. | Confirma que las muestras llegaron al almacenamiento y consulta el historial reciente. |

De forma predeterminada, la conciliación se ejecuta cada 30 segundos y admite hasta 512 destinos por recolector. `truncated: true` indica que quedan elementos en el inventario fuera del límite de exploración o de destinos. Service omite los destinos no compatibles o no disponibles y los incluye en el informe. Si falla una recarga, vuelve a intentarla en el siguiente ciclo. vmagent aplica las recargas de forma asíncrona.

Para retirar un destino, desvincula o deshabilita su fuente mientras el proceso de escritura siga activo y comprueba que la próxima conciliación exitosa elimine el trabajo. Antes de detener un proceso de escritura externo o deshabilitar el monitoreo, elimina el fragmento gestionado y recarga el recolector manualmente. Los trabajos ya cargados siguen activos después de detener el proceso de escritura.

## Conecta un dispositivo mediante una conexión inversa

Registra un dispositivo de monitoreo cuando un destino Envd deba iniciar la conexión con Service. El registro es independiente de un entorno ejecutable y no crea un montaje ni un destino de ejecución.

1. Como administrador del espacio de trabajo, crea el registro con la identidad nativa esperada del dispositivo y una fuente `proxy`.
2. Guarda el token de conexión que se devuelve una sola vez al crear el registro. No se puede recuperar consultando los metadatos.
3. Habilita el muestreo de Envd. Configura la conexión inversa para usar `/api/v1/devices/{device_id}/connect` mediante WSS con el subprotocolo `eip.v1` y envía el token de conexión como credencial Bearer en el encabezado `Authorization`.
4. Selecciona el dispositivo en Console y verifica que haya métricas recientes. La réplica que recibe la conexión gestiona también el historial temporal. Las demás réplicas le remiten las consultas autorizadas.

Solo para desarrollo con una conexión directa por loopback, `A13N_MONITORING__ALLOW_LOOPBACK_WS=true` permite usar WS. Mantén esta opción desactivada detrás de proxies inversos. Si el proxy termina TLS, configura `server.trusted_proxies` para que Service acepte el encabezado de confianza que indica el esquema seguro. Las conexiones rechazan las credenciales en la cadena de consulta, los encabezados `Origin` de los navegadores y la autenticación basada solo en cookies.

La conexión se cierra al rotar el token, deshabilitar o desvincular el registro, o cuando la réplica deja de ser responsable de la conexión. Los dispositivos con conexión inversa no admiten `pull` porque no exponen un endpoint HTTP accesible al recolector. Para los dispositivos con recolección `native` o `external`, la ingesta está a cargo del operador y se puede consultar el historial sin una conexión inversa activa.

## Consulta y dimensiona el historial temporal

Las consultas tipadas seleccionan una métrica y un intervalo. `history = "configured"` usa el backend de consultas seleccionado o, si no hay ninguno configurado, el búfer del proxy. `history = "temporary"` selecciona explícitamente ese búfer. Agrega `include_snapshot = true` para obtener la última instantánea de EIP cuando prepares una vista general o de inventario.

| Historial de Local Cache                                             | Retención                         |
| -------------------------------------------------------------------- | --------------------------------- |
| Indicadores de la vista general agregados por minuto                 | 24 horas                          |
| Tasas de red por interfaz y de E/S por dispositivo de disco o cgroup | 1 hora, hasta 64 fuentes por tipo |

Revisa la cobertura y el truncamiento de cada resultado. Los reinicios de contadores y la sustitución de fuentes interrumpen la continuidad de las tasas. Las observaciones ausentes o desactualizadas dejan huecos. Las interfaces y los discos conservan identidades separadas. El historial de presión de recursos y de sistemas de archivos requiere un backend externo.

El proxy admite 64 conexiones por proceso de control de forma predeterminada y se puede configurar para admitir hasta 512. Con el inventario completo, el historial numérico ocupa menos de 2 MiB por conexión, más la memoria de objetos, instantáneas y exportación. Dimensiona la memoria del proceso antes de ampliar la capacidad. Si se interrumpe la base de datos, Service puede conservar el historial y las conexiones inversas existentes durante un máximo de tres intervalos de sondeo, siempre que siga vigente la asignación de la réplica en Redis. Las observaciones, consultas y exportaciones se suspenden hasta confirmar los permisos vigentes. Si la interrupción se prolonga o la réplica pierde su asignación, se descarta la caché.

Las consultas externas admiten, por defecto, ocho solicitudes simultáneas, un plazo de cinco segundos y respuestas de hasta 4 MiB. Cada consulta admite hasta 200 series, un intervalo de 90 días y 11 000 puntos por serie. Elige un paso acorde al ancho del gráfico. Las tasas externas usan ventanas PromQL de cinco minutos; las temporales usan observaciones consecutivas, por lo que las estimaciones pueden diferir. Consulta los límites en la [referencia de configuración](configuration-reference.md#monitoring) y usa almacenamiento externo para conservar el historial o monitorear más destinos.
