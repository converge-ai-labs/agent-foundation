---
title: Monitorea los entornos
description: Consulta gráficos de CPU, memoria, disco y red de un sandbox en Console y conecta Prometheus o VictoriaMetrics para conservar el historial de telemetría.
---

El monitoreo de entornos muestra la actividad de CPU, memoria, red y disco de un destino Envd, independientemente de las ejecuciones de los agentes. Empieza por **Local Cache** para ver gráficos sin instalar una base de datos de métricas. Agrega un backend externo si necesitas un historial persistente. Para consultar el estado de Service y el consumo de las ejecuciones, consulta [Monitoreo de Service](monitoring.md).

## Vincula y verifica un entorno

Necesitas permisos para administrar el entorno, un destino Envd compatible y un despliegue de Service con el monitoreo habilitado. La caché local funciona con destinos HTTP externos y con destinos `envd_http` gestionados en Docker o E2B. El destino debe estar en marcha y tener habilitado el muestreo de Envd.

1. Abre el entorno en Console. En **Monitoring**, selecciona **Configure**.
2. En **Metrics data source**, elige **Local Cache** y selecciona **Save selection**. Si vas a crear un entorno gestionado `envd_http` en Docker o E2B, elige la fuente antes de crearlo para que Service habilite el muestreo cada diez segundos.
3. Si el destino ya existe y no toma muestras, pide a la persona que lo administra que habilite el [muestreo de Envd](../a13n-envd/configuration.md#system-information-and-resource-monitoring). Seleccionar una fuente o iniciar un entorno existente no cambia la configuración del daemon.
4. Espera a que el destino genere muestras y selecciona **Open dashboard**. Elige un período reciente. En **Query details**, comprueba la antigüedad de los datos y el período que cubren. Ejecuta tu carga de trabajo habitual para observar cómo cambia el uso de recursos.

La caché local guarda las muestras en la memoria del proceso de Service responsable del entorno. Redis coordina las consultas y la asignación de responsabilidades entre réplicas. Si el proceso se reinicia o cambia la réplica responsable, se puede perder el historial. Usa un backend externo para conservarlo.

También puedes consultar los últimos 15 minutos por HTTP. Configura `A13N_SERVICE_URL` con el origen de Service, `A13N_API_KEY` con una clave del espacio de trabajo con acceso de lectura y `ENVIRONMENT_ID` con el ID del entorno. Para un entorno privado, también debes tener acceso como propietario o administrador. Este ejemplo de shell usa `curl` y `date` para obtener marcas de tiempo Unix en segundos:

```sh
END=$(date +%s)
START=$((END - 900))
curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H 'Content-Type: application/json' \
  --data "{\"metric\":\"system_memory_used_bytes\",\"history\":\"temporary\",\"start\":$START,\"end\":$END,\"step\":60}" \
  "${A13N_SERVICE_URL%/}/api/v1/environments/$ENVIRONMENT_ID/metrics/query"
```

Si usas la caché local, revisa `observation.status` y `history.series`. Después de guardar la vinculación, verifica que haya muestras recientes y datos en el gráfico. Si el gráfico sigue vacío, comprueba primero la fuente, que el destino esté listo y que el muestreo esté habilitado. Si el recolector consulta las métricas, revisa también `GET /api/v1/environments/{environment_id}/metrics/collector` y el estado del destino en el recolector.

Los clientes de la API pueden indicar `metrics_data_source_id` al crear el entorno o llamar a `PUT /api/v1/environments/{environment_id}/metrics-binding` con el ETag del entorno en `If-Match`. Para desvincular la fuente, envía `null` como ID. Elegir fuentes personalizadas para destinos externos o usar etiquetas de identidad personalizadas requiere la aprobación de un administrador.

Cuando Service crea un entorno gestionado, `metrics_application` registra la versión de la fuente y el modo de recolección que usó. El campo `applied_at` confirma que se creó con esos valores. Para verificar que las métricas estén llegando, comprueba el receptor. Si un destino ya toma muestras, puedes cambiar la recolección activa seleccionando otra configuración de proxy o de consulta. Los cambios en un exportador nativo requieren reconfigurar o reemplazar el destino. Al desvincular o deshabilitar una fuente, las credenciales que ya se inyectaron permanecen en el destino hasta que retires o reconfigures el exportador.

## Usa los paneles de Console

Abre **Environments → Metrics** y elige un entorno o dispositivo de monitoreo. Busca por nombre, ID o etiquetas como `region=west`. Puedes combinar la búsqueda con filtros por tipo, estado y fuente de datos.

Usa el botón del intervalo de tiempo para elegir un período reciente, fechas concretas o la actualización automática. Arrastra sobre el gráfico para ampliar un tramo y selecciona **Back to live** para reanudar la actualización en directo. Pasa el cursor sobre un punto para comparar valores en el mismo instante, selecciona elementos de la leyenda para ocultar series o usa el buscador de series en paneles con más de cuatro.

Para adaptar el tablero integrado **Environment overview** o uno personalizado:

1. Selecciona **Edit dashboard** y agrega o edita un panel.
2. Elige una métrica tipada de entorno o dispositivo. Los administradores también pueden seleccionar una fuente e ingresar una consulta PromQL. La caché local solo admite métricas tipadas.
3. Selecciona **Run queries**, revisa el resultado y selecciona **Apply panel**. Elige la unidad, la vista de series temporales o de estadísticas y el tamaño del panel.
4. Arrastra los paneles hasta su posición y selecciona **Save dashboard** para compartir la disposición. **Discard** descarta el borrador. **Restore defaults** recupera la disposición integrada como borrador para que puedas guardarla.

Para editar tableros necesitas acceso de escritura en el espacio de trabajo. El borrador de cada tablero se conserva mientras navegas por la aplicación. Guárdalo antes de recargar la página o cerrar sesión. Si otra persona guarda primero, tu borrador sigue disponible hasta que lo vuelvas a cargar de forma explícita.

Los gráficos solicitan alrededor de 600 pasos de evaluación y muestran hasta 32 series por panel. En **Query details**, revisa si hay datos recortados, los plazos de retención y la cobertura. Si hace falta, acota las consultas grandes. Cuando falla una actualización, el panel puede mantener el resultado anterior con una etiqueta junto al error. Los intervalos sin muestras aparecen como huecos en la línea. La disposición de los paneles se guarda de forma duradera; las muestras de la caché local son temporales.

## Elige una fuente de datos

<span id="confirm-a-deployment-preset"></span> <span id="bootstrap-an-optional-collector"></span> <span id="vmagent"></span> <span id="grafana-alloy"></span> <span id="reconciliation-and-retirement"></span> <span id="connect-a-reverse-device"></span> <span id="query-and-size-temporary-history"></span>

- [Administra los recolectores de entornos](environment-collectors.md)
