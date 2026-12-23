---
title: Grouped ToolSearch mantiene cinco controles en el prompt
description: Con 2.000 herramientas, la lista de funciones de a13n seguía ocupando 4.212 bytes. En GPT-6.2 Sol y GPT-6 Luna, el ahorro de tokens de esquema exigió más viajes de ida y vuelta.
date: '2026-12-23'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

El directorio de herramientas puede crecer sin alargar el prefijo del prompt. Grouped ToolSearch mantiene todas las operaciones disponibles en `ToolManager` y envía cinco controles fijos en `tools`. Los esquemas que pide el modelo llegan en los resultados de las herramientas. La lista de funciones se mantiene idéntica byte a byte.

## Dónde viaja el esquema

Añadir un resultado al final conserva el prefijo. El efecto de cambiar `tools` sobre la reutilización de la caché depende del proveedor. Con Pydantic AI 2.82.0 rastreamos cuatro formas de enviar definiciones a la API Responses:

- **Exposed** declara todas las funciones desde el principio. El modelo puede invocarlas de inmediato.
- **Native Deferred** usa `ToolSearch()` y `defer_loading=True`. Con estos perfiles, el adaptador envió todas las definiciones marcadas para carga diferida y un `tool_search` del lado del servidor. Una respuesta puede incluir tanto la búsqueda del servidor como la llamada que ejecutará el cliente.
- **Dynamic** usa la misma capacidad con la búsqueda nativa y `tool_addition_mode` desactivados en el perfil. Así aislamos la alternativa local: `search_tools` revela funciones que se incorporan al array `tools` de la siguiente petición. Si solo se desactiva la búsqueda nativa, aún se puede usar `additional_tools` en el historial.
- **Grouped Proxy** usa `ToolSearchCapability`. El proveedor ve `call_tool(group, tool, arguments)`, con un objeto genérico en `arguments`. El modelo lee los tipos durante el descubrimiento y el validador de la herramienta de destino comprueba la llamada.

![Tres instantáneas de la lista de funciones por ruta. Las cuatro pasan por ToolManager.](request-shapes.svg "Figura 1. En la reclamación de cobro de Sol, solo Dynamic modificó la lista principal. Native Deferred transmitió las 100 definiciones en cada petición.")

## Encontrar la operación y leer sus parámetros

`list_tool_groups` devuelve dominios, descripciones y cantidades. `list_tools` pagina los miembros por nombre canónico. `discover_tools` filtra por grupo si se especifica y ordena por coincidencia exacta del nombre, número de palabras clave distintas encontradas y relevancia en nombres, descripciones, ID de grupo y campos de entrada. `post_credit` puede coincidir también con `post_variance`. Con `limit=1` desaparece la segunda fila, pero sigue habiendo otro candidato.

`auto` expande la definición en la primera página si hay un único candidato, el nombre coincide exactamente y la respuesta cabe tanto en 8 KiB como en el presupuesto configurado. En los demás casos devuelve resúmenes. `full` devuelve definiciones completas y falla si no cabe la primera. Los límites predeterminados son 32 KiB y 20.000 caracteres.

Si la definición es demasiado grande, `describe_tool` devuelve un `index` con punteros a los elementos hijos. La política de enrutamiento de la prueba hacía referencia a `#/$defs/RoutingRule`. El puntero RFC 6901 parte de la entrada de la herramienta:

```json
{
  "group": "config",
  "tool": "apply_routing_policy",
  "pointer": "/parameters_json_schema/$defs/RoutingRule"
}
```

El resultado es un `fragment`; las cadenas largas se paginan como `text`. Para continuar se pasa `next_offset` con el mismo puntero. Harness oculta los literales sensibles **antes** de seleccionar el valor: acceder directamente a `default` o `example` del campo sintético `api_token` devolvió `[REDACTED]`. El filtro recorre los nodos físicos y evalúa el destino de `$ref` por su propio nombre.

## Un único punto de ejecución

`call_tool(group, tool, arguments)` resuelve el miembro del grupo actual y pasa la llamada a `ToolManager.handle_call()`. La herramienta de destino conserva su validación de argumentos, permisos, aprobaciones y límite de reintentos. CodeAct comprueba por separado si puede invocarla y usa la misma ruta de ejecución.

Un `ContextualMCP` agrupado se ejecuta en local y resuelve las cabeceras una vez por ejecución. Si el adaptador MCP nativo omite cabeceras personalizadas obligatorias, Harness usa la ejecución local cuando está habilitada o rechaza la configuración. Service ordena los nombres de las herramientas y las claves de los objetos del esquema en cada conexión remota, sin alterar el orden de las fuentes ni el de los elementos de los arrays.

Al transferir o compactar el contexto, Harness conserva por nombre e identidad de origen hasta 32 herramientas invocadas recientemente. Una búsqueda por sí sola no cuenta. Vuelve a comprobar su disponibilidad y reconstruye las definiciones completas desde el directorio actual con un presupuesto de contexto de 64 KiB. Una definición grande puede desplazar a varias pequeñas.

## Combinar ToolSearch con la inyección de habilidades bajo demanda

El esquema define qué argumentos admite la herramienta. El procedimiento indica qué valores usar. Al agrupar una fuente completa, los esquemas y las instrucciones del conjunto de herramientas llegan durante el descubrimiento. Con la [inyección de habilidades bajo demanda](/blog/es/just-in-time-skill-injection/), `untriggered` excluye del catálogo inicial las habilidades con disparadores. Ambos catálogos pueden crecer hasta miles de entradas sin añadir una descripción por entrada a la primera petición.

El procedimiento de enrutamiento puede declarar este disparador en la cabecera de `SKILL.md`:

```yaml
triggers:
  - tool_group: config
```

Explorar un grupo o consultar `RoutingRule` no activa la revisión del procedimiento de destino. Invocar `apply_routing_policy` sí. Tras la validación nativa de argumentos y antes de revisar las políticas, solicitar aprobación o ejecutar, Harness comprueba el `tool_id` canónico del destino y obtiene el grupo de `proxy_membership`. En Service, la regla `tool` con `mcp/<connection_id>/*` funciona con cualquier prefijo visible, con o sin proxy. `tool_group` identifica el mismo grupo en llamadas directas, reenviadas y de CodeAct.

Si el modelo no ve el procedimiento completo y verificado, el control devuelve `code: skill_review_required` y `executed: false`. La operación no se ejecuta ni consume un reintento. Cuando coincide una sola habilidad y su `SKILL.md` cabe en el resultado y en el límite de bytes (8 KiB por defecto), `reject_and_inline` incluye el texto íntegro. El modelo puede ajustar el reparto de tráfico y repetir `call_tool` sin leer otro archivo.

Separar `config` de `site-release` acota la búsqueda y suele asociar uno o dos procedimientos a cada llamada. Vincular decenas de habilidades al mismo grupo impide la entrega en línea y puede exigir varias rondas: cada punto de control enumera por defecto hasta 8 documentos.

Si la aprobación diferida modifica argumentos con `override_args`, Harness vuelve a comprobar si el destino reenviado activa nuevas habilidades. Tras compactar el historial, puede reconstruir el esquema y volver a pedir la revisión si el texto verificado ya no está visible.

## Una carga fija todavía requiere un recorrido

Generamos 16 dominios con contexto de inquilino anidado, identificadores de comprobante, enumeraciones y descripciones de campos. Todos los catálogos locales incluían un esquema grande de enrutamiento. Codificamos el array `tools` del adaptador de Responses como JSON compacto en UTF-8 y estimamos los tokens con `o200k_base`, por separado del consumo registrado por el proveedor. El proxy se mantuvo en 4.212 bytes y 886 tokens.

| Herramientas | Exposed (B) | Exposed (tokens) | Proxy (B) | Proxy (tokens) |
| -----------: | ----------: | ---------------: | --------: | -------------: |
|           50 |     114.346 |           23.076 |     4.212 |            886 |
|          100 |     179.040 |           35.699 |     4.212 |            886 |
|          250 |     373.026 |           73.614 |     4.212 |            886 |
|          500 |     695.641 |          136.692 |     4.212 |            886 |
|        1.000 |   1.343.609 |          263.785 |     4.212 |            886 |
|        2.000 |   2.636.795 |          516.742 |     4.212 |            886 |

En un Intel Core i5-12450H con Python 3.13.7 medimos las funciones locales sobre el directorio preparado. Tras dos rondas de calentamiento rotamos el orden de las consultas durante 21 mediciones. Las medianas en milisegundos excluyen la preparación y la inferencia. `summary`, `auto` amplio y `full` buscaron `search`; `auto` exacto buscó `Recertify`. La primera página contenía diez resúmenes o cinco definiciones completas.

| Herramientas | `summary` | `auto` · Exacta | `auto` · Amplia | `full` |
| -----------: | --------: | --------------: | --------------: | -----: |
|          100 |      3,61 |            2,35 |            3,65 |   4,18 |
|          500 |     11,02 |            8,82 |           10,99 |  11,70 |
|        1.000 |     19,33 |           17,15 |           19,57 |  19,78 |
|        2.000 |     35,42 |           33,01 |           35,59 |  36,14 |

El recorrido lee los campos de entrada sin un índice persistente. Los resúmenes no requirieron copias de esquemas ni lecturas de instrucciones de origen. Con 500 herramientas, una página completa copió diez esquemas y leyó instrucciones cinco veces. Solo el esquema de enrutamiento ocupaba 51.290 bytes. Leer el índice y una regla costó 5.742 + 786 bytes y dos llamadas. Cada llamada sigue construyendo la entrada filtrada.

![El tamaño de Exposed aumenta con el catálogo. La regla cabe en un fragmento de 786 bytes.](catalog-scale.svg "Figura 2. El índice raíz tardó 4,85 ms y la consulta por puntero 3,71 ms. La respuesta más pequeña ahorra contexto, pero el tiempo de CPU no baja en la misma proporción.")

## Cuatro flujos con dos modelos reales

GPT-6.2 Sol y GPT-6 Luna tramitaron un abono por un cargo en disputa, un despliegue canario, una conciliación de liquidaciones y un cambio de enrutamiento. Cada flujo recorrió cuatro o cinco grupos en seis operaciones consecutivas: tres lecturas y tres escrituras. Un backend en memoria comprobó el JSON Schema, el orden, los identificadores, el contexto del inquilino y el comprobante anterior. Verificamos por separado los valores guardados. Para aprobar exigimos tres escrituras correctas, ningún cambio inválido confirmado y el comprobante final en la respuesta.

Cada modelo ejecutó cada flujo una vez por condición. Con 100 herramientas usamos una política compacta; con 500 añadimos 80 ajustes opcionales y más herramientas. Ambos endpoints aceptaron 500 funciones expuestas y también 4.097 funciones pequeñas de prueba. Con 8.192 funciones de un campo, Sol devolvió HTTP 400 y Luna 500. Luna aceptó 10.001 funciones más cortas sin parámetros. No encontramos un límite de cantidad común a todas las cargas.

Medimos el descubrimiento de herramientas sin activar la revisión de habilidades. Las tablas reúnen 56 ejecuciones en `388064a09` y las 8 de Sol con Grouped Proxy en `5d9a83f83`.

Las 64 ejecuciones pasaron, con 192/192 escrituras correctas, cero cambios inválidos confirmados, cero eventos `ModelRetry` y cero errores de esquema.

Ambos leyeron el índice, pidieron `RoutingRule` y aplicaron el reparto autorizado del 15 % del tráfico con un control de latencia. Con Native Deferred, al cargar el esquema grande en ese paso, la entrada de Sol pasó de 31.203 a 38.780 tokens.

![Media de tokens totales, entrada sin caché, aciertos y escrituras correctas de ambos modelos y tamaños.](workflow-cost.svg "Figura 3. Dynamic usó el menor número de tokens en ambos tamaños. Con 500 herramientas, Grouped Proxy promedió 18 peticiones en Sol y 18,25 en Luna. Native Deferred necesitó siete en cada modelo.")

<details>
<summary>Medias por ejecución de los cuatro flujos</summary>

| Herramientas | Modelo | Método          |   Inicial |    Entrada |   En caché | Sin caché | Salida |      Total | Aciertos |
| ------------ | ------ | --------------- | --------: | ---------: | ---------: | --------: | -----: | ---------: | -------: |
| 100          | Sol    | Exposed         | 17.977,25 |  127.997,5 |  122.637,5 |     5.360 | 375,75 | 128.373,25 |  95,81 % |
| 100          | Sol    | Native Deferred |     6.767 |     55.944 |  50.175,75 |  5.768,25 |    488 |     56.432 |  89,69 % |
| 100          | Sol    | Dynamic         |       386 |     37.578 |     36.236 |     1.342 |    465 |     38.043 |  96,43 % |
| 100          | Sol    | Grouped Proxy   |  1.636,75 |  70.692,75 |     64.669 |  6.023,75 | 684,75 |   71.377,5 |  91,48 % |
| 100          | Luna   | Exposed         | 17.975,25 |  128.140,5 | 122.656,75 |  5.483,75 | 383,25 | 128.523,75 |  95,72 % |
| 100          | Luna   | Native Deferred |  6.781,75 |     56.285 |  49.534,25 |  6.750,75 |    566 |     56.851 |  88,01 % |
| 100          | Luna   | Dynamic         |       376 |  37.742,25 |     36.322 |  1.420,25 |    563 |  38.305,25 |  96,24 % |
| 100          | Luna   | Grouped Proxy   |  1.635,75 |   67.738,5 |     61.726 |   6.012,5 |  834,5 |     68.573 |  91,12 % |
| 500          | Sol    | Exposed         | 96.269,25 |  676.041,5 |  650.949,5 |    25.092 |    366 |  676.407,5 |  96,29 % |
| 500          | Sol    | Native Deferred | 30.369,25 |  228.230,5 | 214.041,75 | 14.188,75 | 491,25 | 228.721,75 |  93,78 % |
| 500          | Sol    | Dynamic         |    389,25 |  75.606,25 |  74.179,25 |     1.427 |    475 |  76.081,25 |  98,11 % |
| 500          | Sol    | Grouped Proxy   |  1.635,25 |  76.717,75 |   70.323,5 |  6.394,25 | 688,75 |   77.406,5 |  91,67 % |
| 500          | Luna   | Exposed         | 96.265,75 |  676.126,5 |    651.112 |  25.014,5 | 378,75 | 676.505,25 |  96,30 % |
| 500          | Luna   | Native Deferred | 30.386,75 | 228.667,25 | 215.273,25 |    13.394 | 581,25 |  229.248,5 |  94,14 % |
| 500          | Luna   | Dynamic         |     379,5 |   79.291,5 |  77.669,75 |  1.621,75 | 588,25 |  79.879,75 |  97,95 % |
| 500          | Luna   | Grouped Proxy   |     1.637 |  83.983,75 |  76.760,25 |   7.223,5 | 844,25 |     84.828 |  91,40 % |

| Herramientas | Modelo | Método          | Peticiones | Llamadas | Segundos |
| ------------ | ------ | --------------- | ---------: | -------: | -------: |
| 100          | Sol    | Exposed         |          7 |        6 |   23,824 |
| 100          | Sol    | Native Deferred |          7 |       12 | 27,69625 |
| 100          | Sol    | Dynamic         |      11,25 |    10,25 | 27,54025 |
| 100          | Sol    | Grouped Proxy   |      17,75 |    16,75 |    34,81 |
| 100          | Luna   | Exposed         |          7 |        6 |   31,625 |
| 100          | Luna   | Native Deferred |          7 |       12 | 46,63375 |
| 100          | Luna   | Dynamic         |         10 |        9 |   35,806 |
| 100          | Luna   | Grouped Proxy   |         17 |       16 | 56,62225 |
| 500          | Sol    | Exposed         |          7 |        6 |  34,2525 |
| 500          | Sol    | Native Deferred |          7 |       12 | 36,61925 |
| 500          | Sol    | Dynamic         |      11,25 |    10,25 | 27,86325 |
| 500          | Sol    | Grouped Proxy   |         18 |       17 |    37,06 |
| 500          | Luna   | Exposed         |          7 |        6 | 41,15825 |
| 500          | Luna   | Native Deferred |          7 |       12 |  62,8035 |
| 500          | Luna   | Dynamic         |       11,5 |     10,5 | 44,73825 |
| 500          | Luna   | Grouped Proxy   |      18,25 |    17,25 | 61,33025 |

</details>

<details>
<summary>Totales de los cuatro flujos</summary>

| Herramientas | Modelo | Método          | Inicial |   Entrada |  En caché | Sin caché | Salida |     Total | Aciertos |
| ------------ | ------ | --------------- | ------: | --------: | --------: | --------: | -----: | --------: | -------: |
| 100          | Sol    | Exposed         |  71.909 |   511.990 |   490.550 |    21.440 |  1.503 |   513.493 |  95,81 % |
| 100          | Sol    | Native Deferred |  27.068 |   223.776 |   200.703 |    23.073 |  1.952 |   225.728 |  89,69 % |
| 100          | Sol    | Dynamic         |   1.544 |   150.312 |   144.944 |     5.368 |  1.860 |   152.172 |  96,43 % |
| 100          | Sol    | Grouped Proxy   |   6.547 |   282.771 |   258.676 |    24.095 |  2.739 |   285.510 |  91,48 % |
| 100          | Luna   | Exposed         |  71.901 |   512.562 |   490.627 |    21.935 |  1.533 |   514.095 |  95,72 % |
| 100          | Luna   | Native Deferred |  27.127 |   225.140 |   198.137 |    27.003 |  2.264 |   227.404 |  88,01 % |
| 100          | Luna   | Dynamic         |   1.504 |   150.969 |   145.288 |     5.681 |  2.252 |   153.221 |  96,24 % |
| 100          | Luna   | Grouped Proxy   |   6.543 |   270.954 |   246.904 |    24.050 |  3.338 |   274.292 |  91,12 % |
| 500          | Sol    | Exposed         | 385.077 | 2.704.166 | 2.603.798 |   100.368 |  1.464 | 2.705.630 |  96,29 % |
| 500          | Sol    | Native Deferred | 121.477 |   912.922 |   856.167 |    56.755 |  1.965 |   914.887 |  93,78 % |
| 500          | Sol    | Dynamic         |   1.557 |   302.425 |   296.717 |     5.708 |  1.900 |   304.325 |  98,11 % |
| 500          | Sol    | Grouped Proxy   |   6.541 |   306.871 |   281.294 |    25.577 |  2.755 |   309.626 |  91,67 % |
| 500          | Luna   | Exposed         | 385.063 | 2.704.506 | 2.604.448 |   100.058 |  1.515 | 2.706.021 |  96,30 % |
| 500          | Luna   | Native Deferred | 121.547 |   914.669 |   861.093 |    53.576 |  2.325 |   916.994 |  94,14 % |
| 500          | Luna   | Dynamic         |   1.518 |   317.166 |   310.679 |     6.487 |  2.353 |   319.519 |  97,95 % |
| 500          | Luna   | Grouped Proxy   |   6.548 |   335.935 |   307.041 |    28.894 |  3.377 |   339.312 |  91,40 % |

| Herramientas | Modelo | Método          | Peticiones | Llamadas | Segundos | Éxitos | Escrituras |
| ------------ | ------ | --------------- | ---------: | -------: | -------: | -----: | ---------: |
| 100          | Sol    | Exposed         |         28 |       24 |   95,296 |    4/4 |      12/12 |
| 100          | Sol    | Native Deferred |         28 |       48 |  110,785 |    4/4 |      12/12 |
| 100          | Sol    | Dynamic         |         45 |       41 |  110,161 |    4/4 |      12/12 |
| 100          | Sol    | Grouped Proxy   |         71 |       67 |  139,221 |    4/4 |      12/12 |
| 100          | Luna   | Exposed         |         28 |       24 |    126,5 |    4/4 |      12/12 |
| 100          | Luna   | Native Deferred |         28 |       48 |  186,535 |    4/4 |      12/12 |
| 100          | Luna   | Dynamic         |         40 |       36 |  143,224 |    4/4 |      12/12 |
| 100          | Luna   | Grouped Proxy   |         68 |       64 |  226,489 |    4/4 |      12/12 |
| 500          | Sol    | Exposed         |         28 |       24 |   137,01 |    4/4 |      12/12 |
| 500          | Sol    | Native Deferred |         28 |       48 |  146,477 |    4/4 |      12/12 |
| 500          | Sol    | Dynamic         |         45 |       41 |  111,453 |    4/4 |      12/12 |
| 500          | Sol    | Grouped Proxy   |         72 |       68 |  148,249 |    4/4 |      12/12 |
| 500          | Luna   | Exposed         |         28 |       24 |  164,633 |    4/4 |      12/12 |
| 500          | Luna   | Native Deferred |         28 |       48 |  251,214 |    4/4 |      12/12 |
| 500          | Luna   | Dynamic         |         46 |       42 |  178,953 |    4/4 |      12/12 |
| 500          | Luna   | Grouped Proxy   |         73 |       69 |  245,321 |    4/4 |      12/12 |

</details>

La entrada inicial corresponde a la primera petición. El total suma entrada y salida; la entrada sin caché resta las lecturas de caché. La tasa de aciertos divide las lecturas acumuladas por la entrada acumulada. Las llamadas incluyen búsquedas del servidor y controles invocados por el modelo; cada `call_tool` cuenta una vez. Medimos la ejecución de Harness con hasta cuatro flujos simultáneos. La caché era compartida: tres de las cuatro ejecuciones de Luna con 500 herramientas expuestas comenzaron con 95.872 tokens en caché cada una.

## Elegir entre proxy y descubrimiento diferido

Con 500 herramientas, Grouped Proxy hizo más peticiones pero consumió menos tokens que Exposed y Native Deferred. Las reducciones se calculan a partir de las medias por flujo.

| Grouped Proxy con 500 herramientas |    Sol |   Luna |
| ---------------------------------- | -----: | -----: |
| Total vs. Exposed                  | 88,6 % | 87,5 % |
| Total vs. Native Deferred          | 66,2 % | 63,0 % |
| Sin caché vs. Exposed              | 74,5 % | 71,1 % |
| Sin caché vs. Native Deferred      | 54,9 % | 46,1 % |
| Aciertos del proxy                 | 91,7 % | 91,4 % |

Dynamic usó menos tokens en total (76,1 mil en Sol y 79,9 mil en Luna) y menos entrada sin caché (1,4 mil y 1,6 mil), con tasas de acierto del 98,1 % y el 98,0 %. En el flujo de enrutamiento de Sol, `tools` pasó de 20 a 30 entradas y la siguiente petición reutilizó 13.032 de sus 13.153 tokens de entrada. Dynamic necesitó de media 11,25 y 11,5 peticiones, frente a 18 y 18,25 de Grouped Proxy.

Elige [Grouped ToolSearch](/docs/es/a13n-harness/tool-search/) para mantener fija la lista que recibe el proveedor, consultar fragmentos de un `$defs` grande o vincular procedimientos a reglas `tool_group` específicas. Si la búsqueda nativa devuelve una llamada tipada en la misma respuesta o los esquemas pequeños se cargan dinámicamente con alta reutilización de caché, compara los viajes de ida y vuelta, la entrada sin caché y los tokens totales en el proveedor de destino.
