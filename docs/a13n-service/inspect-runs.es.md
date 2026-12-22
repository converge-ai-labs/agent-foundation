---
title: Inspecciona ejecuciones y mejora tus agentes
description: Analiza el uso de tokens, la latencia y las trazas de ejecución en Console y registra hallazgos de diagnóstico estructurados para mejorar la configuración de tus agentes.
---

Abre la conversación en Console y cambia a **Debug** para consultar el estado de la ejecución, la configuración guardada, los intentos y el uso. Esos registros no requieren un backend de trazas. Para consultar los spans del modelo y de las herramientas o usar el análisis de Finding Agent, un operador debe configurar por separado un [backend de trazas](configuration.md#logs-metrics-and-traces). Usa los datos que se describen a continuación para diagnosticar la ejecución antes de proponer cambios.

## Uso

Usa `GET /usage?session_id=...` para obtener los totales completos por modelo y `GET /usage/runs?session_id=...&limit=50` para obtener un desglose paginado por ejecución. Los totales incluyen todos los registros que coinciden con los filtros, independientemente de las ejecuciones que haya cargado la interfaz. Ambos endpoints permiten filtrar también por ejecución, hilo y momento de ingesta.

`/usage` devuelve `{models:[...]}`. `/usage/runs` devuelve `{items:[{run_id,thread_id,run_number,models}],next_cursor}`. Sigue el cursor sin cambiar los filtros hasta que devuelva un valor nulo. Las ejecuciones más antiguas aparecen primero; los grupos de modelos de cada ejecución se mantienen juntos. `run_number` cuenta todas las ejecuciones de ese hilo, incluidas las que no tienen datos de uso.

Los totales de cada modelo incluyen las solicitudes, el recuento de tokens y el costo calculado con los precios guardados. Los tokens de entrada incluyen los que se sirvieron desde caché. Las claves de modelo que no se pudieron atribuir y los costos para los que no hay ningún precio son nulos. `average_time_to_first_chunk_seconds` calcula el promedio del tiempo hasta el primer fragmento en las solicitudes elegibles que se completaron por streaming. `output_tokens_per_second` divide el total de tokens de salida entre la suma de las duraciones completas de las solicitudes finalizadas con duración positiva. La suma incluye las solicitudes sin streaming y el tiempo anterior al primer fragmento. Cada métrica es nula si no hay observaciones que cumplan sus criterios.

El campo `usage_at_seal` registra el uso al finalizar la ejecución. Los informes tardíos también se incorporan a `/usage`; los filtros de tiempo se aplican a su momento de ingesta.

## Trazas

Configura un [backend de trazas](configuration.md#logs-metrics-and-traces) y abre **Traces** en Console para investigar una ejecución lenta, costosa o fallida. Cada intento exporta los spans de Harness, incluidos los de los agentes secundarios que se ejecutan en línea. Sin un backend, las consultas de trazas devuelven `503 unavailable`.

1. Selecciona un intervalo de tiempo.
2. Filtra por ejecución, hilo, sesión o atributos del span raíz. Abre **Agente y habilidades** para acotar la búsqueda por el ID de agente registrado y por los nombres exactos de las Skills disponibles o consultadas. Las condiciones también se aplican al ordenar la búsqueda y al consultar las páginas siguientes. En **Metadatos**, escribe el nombre de un atributo del span raíz, como `run.label.order_id`, o elige una sugerencia de la página actual. Puedes buscar por una clave aunque no aparezca en esa página.
3. Aplica límites de duración en segundos o de costo en USD y ordena por **Duración**, **Costo** o **Iniciado**.
4. Abre una traza e inspecciona los spans y la evidencia pertinente.

Por ejemplo, con una duración mínima de `60`, un costo mínimo de `0.01` y un orden de costo descendente, encuentras las trazas registradas que duraron al menos un minuto y costaron al menos $0.01. Los límites son inclusivos. El costo de una traza suma los costos registrados en sus spans. Si falta un costo, se desconoce su valor. Los totales de las trazas se calculan por separado de la contabilidad de las ejecuciones de Service.

Usa `/traces/search` con `started_after`, `started_before`, `order_by` y `direction` explícitos. Mantén los filtros al continuar con su cursor basado en claves. Las búsquedas tienen límites de recopilación y un plazo de 30 segundos. Si superas esos límites, acota el intervalo o agrega un filtro por ID. Los resultados dependen del muestreo, la ingesta y la retención del backend; los datos pueden cambiar mientras recorres las páginas. La [referencia de la API](api-reference/index.md) enumera los endpoints de trazas, spans e intentos.

Tanto `/traces` como `/traces/search` aceptan un `agent_id` opcional mediante la API y las herramientas correspondientes de MCP o de la plataforma. Este filtro coincide con el agente registrado en la ejecución de Service a la que pertenece la traza y se combina con los demás filtros. Cuando se especifica, se excluyen las trazas sin un agente asociado, incluidos los registros más antiguos. Omítelo y usa los filtros por ejecución, hilo o sesión para investigar trazas históricas. El análisis de hallazgos tiene sus propias reglas de selección, descritas más abajo.

Para buscar actividad registrada de una Skill, envía `skill_accessed=<name>` a `/traces` o `/traces/search`. Usa `skill_available=<name>` para filtrar por disponibilidad. Si envías ambos, deben coincidir los dos. Por ejemplo, `skill_accessed=review` selecciona los spans raíz que registraron una lectura del nombre exacto `review`. MCP por HTTP y las herramientas nativas `list_traces` / `search_traces` aceptan los mismos campos. Usa el nombre registrado, con su espacio de nombres si lo tiene; el ID de una Skill gestionada no sirve como filtro. La coincidencia distingue mayúsculas de minúsculas y los nombres admiten hasta 256 bytes en UTF-8.

Estos filtros consultan la telemetría del span raíz, que conserva un máximo de 16 nombres por lista. Una lectura registra el acceso; examina la ejecución posterior para evaluar cómo se aplicó la Skill. Si no hay telemetría, está truncada o es antigua, puede que no aparezca una coincidencia. La actividad de un span secundario tampoco hace que se seleccione su span raíz. Langfuse también requiere los alias de metadatos de Skills de Harness. Mantén los filtros de Skills al avanzar con los cursores.

Para encontrar trazas asociadas a un ID de negocio, configura `options.labels` al enviar el primer mensaje u otra entrada posterior al hilo. Por ejemplo, envía `{"options":{"labels":{"order_id":"order:123"}}}` y filtra `/traces` o `/traces/search` con `attribute=run.label.order_id:order:123`. La coincidencia del valor es exacta y puedes usar el mismo selector en Findings.

- Cada nuevo intento agrega a su span raíz las etiquetas aptas que se guardaron al aceptar la ejecución, en la forma `run.label.<key>`. Las etiquetas de sesión y de hilo son independientes.
- Se exportan hasta 32 etiquetas. Usa claves no vacías; el nombre completo del atributo admite hasta 128 caracteres y no puede contener dos puntos. Los valores admiten hasta 256 bytes en UTF-8. Se omiten las etiquetas cuyas claves o valores contienen caracteres de control ASCII, UTF-8 inválido o datos que parecen credenciales.
- Las etiquetas se exportan incluso si se desactiva el contenido de las trazas. Las trazas existentes conservan los atributos que tenían al exportarse por primera vez.

## Detecta y corrige problemas de ejecución

Usa **Insights → Findings** para investigar un intervalo, revisar la evidencia de las trazas y detectar cuándo reaparece un problema. El análisis requiere un backend que permita consultar trazas.

1. Selecciona **Analyze traces** y elige un espacio de trabajo, un agente o un conjunto de sesiones. Define el intervalo y las comprobaciones. Si hace falta, agrega atributos de las trazas, nombres exactos registrados de Skills disponibles o consultadas, o instrucciones de investigación. Las condiciones de las Skills se combinan con los demás selectores y aparecen en el historial de análisis. En una traza que ya ha terminado, selecciona **Analyze trace** para investigarla directamente.
2. En **Analysis history**, abre los detalles del análisis para ver su alcance, las trazas que se consultaron, las citas, los hallazgos nuevos y las reapariciones. Abre la ejecución para consultar las conclusiones del analista y los límites de la cobertura.
3. Abre un hallazgo y comprueba los spans citados antes de editar su evaluación. **Recurrences** enumera las evidencias posteriores del mismo problema sin modificar el diagnóstico original ni la nota de revisión.
4. Para investigar una posible corrección, elige **Review with Composer**, envía el mensaje propuesto y revisa cualquier cambio de configuración antes de aprobarlo.

Para analizar las trazas periódicamente, abre **Automatic analysis → Configure**. Habilita el análisis, elige una frecuencia y, si lo deseas, limita el alcance a un agente. **Run now** aplica la configuración guardada con tus permisos del espacio de trabajo. Si no hay actividad en el intervalo, lo omite sin iniciar una ejecución. Abre el enlace al análisis más reciente para ver el resultado. **Last covered** muestra el punto a partir del cual comienza la siguiente comprobación. Si la reapertura automática está habilitada, la evidencia nueva que se verifique después del cierre puede reabrir un hallazgo confirmado. Las evaluaciones y las notas se conservan.

Envía hasta ocho selectores `attribute` a la API. Cada selector debe coincidir exactamente con un atributo del span raíz. Usa `run.label.<key>` para las etiquetas de negocio definidas mediante `options.labels`. También puedes filtrar por atributos personalizados del span raíz, como `deployment`, fuera del espacio de nombres reservado `a13n.`.

```sh
curl -fsS "${A13N_SERVICE_URL%/}/api/v1/finding-analyses" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: analyze-order-123' \
  -d '{"attribute":["run.label.order_id:order:123","deployment:production"]}'
```

Para centrar un análisis manual por API en una Skill, agrega `"skill_accessed":"review"`, `"skill_available":"review"` o ambos al cuerpo de la solicitud. En los análisis de alcance amplio, estos nombres exactos registrados se combinan con los demás selectores del span raíz y no pueden combinarse con un solo `trace_id`. El campo `scope` de la respuesta y la entrada de la ejecución de análisis conservan las condiciones aceptadas. Solo los análisis anteriores que terminaron correctamente y usaron las mismas condiciones de Skills sirven como referencia de un análisis previo. Omite los campos o envía un valor nulo para mantener el comportamiento sin filtros. Los [filtros de trazas](#traces) describen los límites de registro de nombres y de captura. Una lectura registrada indica acceso; para comprobar cómo se usó la Skill, revisa la ejecución posterior.

Finding Agent consulta las ejecuciones, las trazas y las revisiones actuales durante la investigación. Una solicitud manual puede iniciar un análisis aunque ninguna traza coincida con el intervalo. Si no sabes si se aceptó la solicitud, vuelve a intentarlo con la misma clave y el mismo cuerpo. Los productores externos pueden enviar `POST /findings` con un `source_key` estable y evidencia de la revisión de agente indicada.
