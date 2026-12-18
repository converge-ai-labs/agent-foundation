---
title: Lee resultados extensos de la API
description: Obtén resúmenes compactos, secciones específicas de Markdown y fragmentos con un límite de bytes de recursos extensos de Service sin agotar la ventana de contexto.
---

Consulta las [convenciones de HTTP](http.md) para configurar la autenticación y sigue la [guía para iniciar una conversación](connect-application.md) para crear tu primera integración.

## Lee resúmenes y selecciona detalles

Para historiales extensos, localiza primero el registro y luego solicita el campo que necesitas. Por ejemplo:

```http
GET /api/v1/runs?status=failed&limit=10
GET /api/v1/runs/{run_id}?section=failure
GET /api/v1/runs/{run_id}/items?view=compact&kind=tool_call&state=failed
GET /api/v1/runs/{run_id}/items/{item_id}/content?ordinal={ordinal}&field=result&offset=0
```

Sustituye los marcadores por los ID devueltos de la ejecución y del elemento, y por el `ordinal` real de ese elemento. La lectura compacta de elementos empieza por el ordinal más antiguo, a menos que indiques `before` o `after`. Usa `next_before` o `next_after` para continuar, incluso si una página filtrada está vacía. La lectura detallada sin filtros selecciona los elementos más recientes y devuelve íntegro el tramo final.

Las listas de ejecuciones y las consultas de su linaje devuelven metadatos e `input_preview: {text, truncated}`, con un máximo de 200 puntos de código Unicode (omite `view`; consulta `/runs/{run_id}` para obtener todos los detalles). Las páginas de ejecuciones de un hilo también aceptan `anchor=<run_id>` como punto de partida, devuelven `total` y el `number` de cada elemento en orden cronológico (a partir de uno), y proporcionan cursores para consultar ejecuciones anteriores (`next_cursor`) y posteriores (`previous_cursor`). Los resúmenes de uso ya incluyen el `run_number` de cada ejecución.

Las revisiones, los modelos, las entradas de la bandeja de entrada, los elementos de visualización, los spans y los detalles de una ejecución admiten `view=compact`. Si omites el parámetro, se mantiene `view=detailed`. De forma predeterminada, las listas compactas devuelven diez registros. Tanto estas listas como las páginas de búsqueda de ejecuciones pueden devolver menos resultados si alcanzan el límite compartido de 10 000 caracteres por respuesta. Usa el cursor devuelto para continuar hasta que no queden resultados.

Lee los metadatos de la respuesta antes de dar por completa una vista previa:

- `truncated` indica que la vista previa se ha abreviado; `omitted_sections` identifica los campos que puedes consultar por separado.
- `source_truncated` indica que el contenido se recortó antes de guardarlo. No es posible recuperar la parte descartada con más consultas.
- `representation: fragment` devuelve `text`, la `version` del contenido, `next_offset` y `has_more`. Continúa la lectura con el desplazamiento y la versión devueltos. Los desplazamientos se miden en puntos de código Unicode. Si recibes un `409 conflict` con motivo `content_changed`, vuelve a empezar la lectura. Une los fragmentos de JSON antes de analizar el valor completo.
- Las búsquedas literales con `query` devuelven fragmentos que incluyen la coincidencia y su contexto. Pasa el `next_offset` devuelto para encontrar las coincidencias siguientes.

Elige la ruta de consulta detallada según la tarea:

| Tarea                                     | Ruta de lectura                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| ----------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Editar la configuración                   | Consulta `section=all` de una revisión o un campo como `instructions`. El endpoint `/agent` de una ejecución admite las secciones `original`, `effective` u `overrides`, con `part` opcional para las dos primeras. El endpoint `/compare` de una revisión recibe `base_revision_id` y, opcionalmente, una sección. Antes de editar, obtén la configuración original completa y el ETag de la revisión de cabecera. Conserva los campos que no quieras cambiar. |
| Inspeccionar definiciones de herramientas | Busca en `/toolsets/index`, `/connections/{connection_id}/tools/index` o `/connector-providers/{provider_id}/apps/{app}/actions/index`. Llama al endpoint `/definitions` correspondiente con hasta cinco valores exactos en parámetros `name` repetidos. Revisa `missing` y `oversized`. Si una definición supera el límite, recupérala por separado con un solo nombre y fragmentos con versión.                                                               |
| Inspeccionar un modelo                    | Usa la búsqueda compacta del catálogo de modelos, los filtros por capacidades y la paginación. Después, selecciona el proveedor y el modelo exactos para consultar sus características o precios.                                                                                                                                                                                                                                                               |
| Inspeccionar un span de traza             | Filtra las listas de trazas por `status`, `kind` o `tool_name`. Consulta `/traces/{trace_id}/spans/{span_id}/content?section=input` o `section=output` y usa la versión y el desplazamiento para seguir leyendo los fragmentos.                                                                                                                                                                                                                                 |

Las consultas de contenido de un span de traza solo devuelven ese span. Si `items` está vacío, el span no aparece en la traza. Si un span supera el límite de 8 MiB por respuesta del backend, la consulta devuelve `413 payload_too_large`. Los datos de traza accesibles dependen de la disponibilidad y la política de retención del backend. Obtén la configuración o definición original completa antes de guardar cambios.
