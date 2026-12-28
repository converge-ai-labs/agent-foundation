---
title: Agent Skills e inyección de habilidades bajo demanda
description: a13n usa los disparadores de SKILL.md para pausar una llamada y revisarla. La entrega en línea redujo el total de tokens un 88–90 % en pruebas con un catálogo de 1000 habilidades.
date: '2026-12-11'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

El catálogo de habilidades de un agente debería poder crecer sin que aumente el tamaño del prompt, y viceversa. a13n vincula las habilidades a una ejecución, presenta un catálogo independiente en las instrucciones del modelo y entrega los procedimientos pertinentes cuando se necesitan. Si una llamada coincide con una habilidad que el modelo aún no ha leído, a13n la pausa antes de enviarla, cuando el modelo todavía puede modificar los argumentos.

## Vincula el catálogo y muestra una selección

Un agente personal puede contar con cientos de procedimientos para las aplicaciones y los proyectos con los que trabaja. Un agente empresarial puede tener miles, repartidos entre distintos equipos, entornos y proveedores. Si las instrucciones incluyen el nombre y la descripción de todas las habilidades, cada nueva incorporación aumenta el tamaño del prompt incluso para solicitudes que no tienen nada que ver con ella. La caché puede reducir el costo de esa entrada repetida, pero sigue ocupando espacio en el contexto del modelo.

`RunBindings.skill_selection` elige el catálogo que se vincula a la ejecución. `SkillCatalogExposure` controla lo que aparece en las instrucciones del sistema: `all` muestra el catálogo, `none` lo oculta, `untriggered` muestra solo las habilidades sin activadores vigentes y `selected` muestra una selección explícita. De forma predeterminada, se respeta lo que declara cada `SKILL.md`, de modo que `expose-in-instructions: false` oculta esa entrada. Una entrada oculta no consume tokens del catálogo al inicio y conserva su vía de lectura habitual y sus permisos.

## Revisa la operación antes de ejecutarla

Cada habilidad puede declarar hasta 128 reglas de activación en los metadatos iniciales de `SKILL.md`. Basta con que se cumpla una. En la configuración del agente, `trigger_override` admite `inherit`, `none`, `replace` o `append`. El límite de 128 reglas también se aplica al conjunto resultante. Service puede sustituir la política de habilidades aplicable a una ejecución. Los cuatro tipos de activadores vinculan los procedimientos a las interfaces que el agente ya utiliza:

- `shell` compara literalmente el nombre del ejecutable sin la ruta y hasta cuatro tokens iniciales del subcomando. Los nombres de programas intermediarios como `sh`, `bash`, `sudo`, `npx` y `uv` no son válidos como ejecutables de activación.
- `path` comprueba si una operación de archivo coincide con una ruta concreta o un patrón glob anclado en el punto de montaje resuelto.
- `tool` busca coincidencias con el ID canónico de una herramienta o con un prefijo explícito de espacio de nombres, como `mcp/linear/*`.
- `tool_group` abarca todo un grupo de Tool Search identificado por su nombre, incluidas las llamadas reenviadas a través del proxy.

Tras la validación nativa de los argumentos, Harness comprueba qué habilidades se aplican antes de evaluar las políticas, solicitar aprobación humana o ejecutar la herramienta. Una denegación explícita tiene prioridad y el control previo no revela ninguna habilidad. Si hay una coincidencia con una habilidad sin leer, el resultado de la herramienta indica `code: skill_review_required` y `executed: false` sin consumir un reintento de la herramienta. El mensaje aclara que «la invocación no es necesariamente incorrecta»: el modelo puede revisar el procedimiento y volver a enviar la llamada, modificarla o descartarla.

`reject` devuelve las ubicaciones de los archivos `SKILL.md` que hay que leer. `reject_and_inline` puede incluir el documento completo en el resultado que solicita la revisión cuando coincide una sola habilidad y el texto cabe en los límites de tamaño del resultado y de bytes (8 KiB de forma predeterminada, hasta 20.000 bytes). En ambos modos, el sistema de autorización existente sigue determinando qué se puede ejecutar. La revisión de la habilidad permite al modelo corregir la operación; no concede permisos ni valida los datos de entrada según las reglas de negocio.

Esto resulta útil cuando un turno adicional del modelo cuesta poco en comparación con una llamada equivocada. Una solicitud válida de generación multimedia puede iniciar un renderizado de pago con un ajuste predefinido o unas dimensiones incorrectas. Las CLI de publicación pueden aceptar un perfil de despliegue equivocado, y las herramientas especializadas o comerciales pueden exigir que se sigan convenciones propias del equipo. Los activadores de archivos pueden mostrar las reglas de diseño o de producto antes de que el agente edite los archivos a los que se aplican.

![Las habilidades vinculadas alimentan por separado la generación de instrucciones y la búsqueda de coincidencias con los activadores. Si coincide una habilidad sin leer, la llamada se pausa después de validar los argumentos y antes de evaluar las políticas, solicitar aprobación y ejecutar la herramienta.](preflight-gate.svg "Figura 1. Ambos modos de entrega pausan la llamada. Para tomar la siguiente decisión, el modelo puede consultar el procedimiento leído de un archivo o incluido en el resultado que solicita la revisión.")

Estos metadatos de `SKILL.md` hacen que el disparador coincida con `make site-build` y mantienen la habilidad fuera de las instrucciones iniciales.

```yaml title=".agents/skills/site-build/SKILL.md"
---
name: site-build
description: Validate the public site build.
expose-in-instructions: false
triggers:
  - shell: [make, site-build]
---
```

Una denegación explícita tiene prioridad. Si una llamada autorizable coincide con una habilidad aún sin leer, `reject` devuelve la ruta de lectura y `reject_and_inline` puede incluir el procedimiento en la misma pausa. Cuando el modelo vuelve a emitir la llamada después de leerlo, se aplican las comprobaciones habituales de política y aprobación.

[MCP, Agent Skills y ACP (en inglés)](/blog/mcp-vs-skills-vs-acp/) muestra dónde encaja este paso en una revisión de pull requests de solo lectura.

## Comprueba qué sigue viendo el modelo

Harness determina qué partes del documento se han revisado a partir de la solicitud exacta que prepara y envía al modelo principal. Cada comprobante `_SkillPage` identifica el origen y la revisión del documento, registra el intervalo de líneas devuelto y el valor de `eof`, e incluye un hash SHA-256 del texto. El texto debe seguir presente en el resultado de la herramienta y conservar ese mismo hash. Un documento se considera leído cuando los intervalos verificados de una misma revisión cubren sin interrupciones desde la posición `0` hasta el final del archivo (EOF).

Si la compactación o un filtro del historial elimina o sustituye ese texto, la siguiente llamada que coincida puede volver a pausarse. Cuando el resultado de la revisión incluye el texto, se establece `COLD_START_RETENTION_METADATA_KEY` en `"preserve"` para que el filtro de arranque en frío pueda conservar el resultado. Un lote de llamadas en paralelo usa la instantánea de lo que el modelo podía ver en la solicitud que generó el lote: leer una habilidad en paralelo con una llamada que produce efectos secundarios no exime a esa llamada del control previo.

Las llamadas directas, las operaciones a las que se reenvían llamadas y CodeAct pasan por el mismo control de revisión. Una llamada diferida que se aprueba sin modificar los argumentos conserva el resultado del control previo. Si los argumentos cambian, puede ser necesario revisar otra habilidad que ahora coincida. De forma predeterminada, un mecanismo de protección por ejecución deja de pausar las llamadas por una misma habilidad después de cuatro bloqueos. Las comprobaciones habituales de permisos y ejecución siguen vigentes.

## Escala por separado la búsqueda de coincidencias y el arranque

Harness admite 2.048 habilidades de forma predeterminada y un máximo de 10.000. Mediante `A13N_CONTROL__MAX_AGENT_SKILLS`, Service aplica los mismos valores predeterminado y máximo al conjunto de habilidades seleccionadas, tanto las del espacio de trabajo como las integradas. Service puede construir el catálogo a partir de manifiestos de revisiones fijadas y sincronizar los paquetes cuando se abre el entorno. La sincronización en frío mantiene como máximo ocho archivos ZIP por lote.

Harness crea un índice invertido inmutable para los ID exactos, los prefijos de espacios de nombres, los grupos de Tool Search y los ejecutables de shell. Para buscar coincidencias de rutas, sigue recorriendo las reglas de archivos, pero resuelve de antemano los puntos de montaje de los patrones glob y compila esos patrones. En la [prueba de rendimiento de búsqueda de coincidencias de la PR #2243](https://github.com/converge-ai-labs/agent-foundation/pull/2243), construir el índice tomó 88,6, 155,6 y 374,9 ms con 1.000, 2.000 y 5.000 habilidades, respectivamente (Intel Core i5-12450H, Python 3.13.7). Las consultas exactas, por prefijo y por grupo se mantuvieron entre 2,5 y 2,9 µs, hasta unas 3.810 veces más rápidas que la búsqueda lineal de referencia con 5.000 habilidades. Las búsquedas de coincidencias de shell tomaron entre 10,4 y 11,8 µs (unas 857 veces más rápidas con 5.000 habilidades) y las de archivos, entre 0,5 y 2,4 ms (unas 191 veces más rápidas con 5.000).

Si el catálogo proviene de un Environment y está completamente oculto, puedes activar `preparation="background"` para que el descubrimiento y la indexación se hagan en paralelo con la inferencia. La primera decisión sobre el uso de herramientas espera a que termine la preparación. Una ejecución de solo texto puede finalizar y cancelar el trabajo que no llegó a necesitar. Con 5.000 entradas en el manifiesto, un retraso simulado de 100 ms en la exploración y un modelo de prueba, la mediana del tiempo hasta el inicio de la primera solicitud al modelo pasó de 2.090,9 ms con la preparación anticipada a 11,4 ms con la preparación en segundo plano.

![Tiempos de búsqueda de coincidencias en escala logarítmica para un recorrido lineal y un índice inmutable con 1.000, 2.000 y 5.000 habilidades, junto con las mediciones de arranque con preparación anticipada y en segundo plano.](trigger-scaling.svg "Figura 2. El índice evita recorrer el catálogo en las consultas por ID canónico de herramienta, grupo y ejecutable. Los patrones glob compilados reducen el costo de recorrer las reglas de archivos.")

## Cómo se comportaron los modelos con 1.000 habilidades

Probamos GPT-6.2 Sol y GPT-6 Luna en flujos de trabajo operativos que combinaban renderizado multimedia, despliegues por etapas, exportaciones para conciliación y llamadas a sistemas de cumplimiento normativo y gestión de tickets. Usamos modelos reales y conectamos las herramientas a sistemas de prueba instrumentados para distinguir entre una llamada propuesta, una operación ejecutada y una operación inválida que llegó a confirmarse. En las ejecuciones con 125, 255 y 1.000 habilidades, ocultar el catálogo redujo la entrada de la primera solicitud de 9.400 a 2.700 tokens (−71 %), de 16.900 a 2.700 (−84 %) y de 75.700 a 2.800 (−96,3 %), respectivamente. El diseño de los flujos de trabajo también varió según el tamaño del catálogo.

Con 1.000 habilidades, la configuración de referencia con todo el catálogo visible dio buenos resultados: cada modelo superó 4/4 ejecuciones y completó 18/18 entregables. Por ejecución, Sol promedió 606.700 tokens en total, 80.100 tokens de entrada sin contar las lecturas de caché, 7,8 solicitudes al modelo y 42,5 s. Luna promedió 1.129.000 tokens en total, 81.700 tokens de entrada sin contar las lecturas de caché, 14,5 solicitudes y 87,4 s. Con casi el doble de solicitudes, Luna arrastró el mismo prefijo extenso durante más turnos: su consumo total fue 1,86 veces el de Sol, aunque la mayor parte de la entrada con el catálogo visible se sirvió desde la caché.

Ocultar el catálogo sin un control previo eliminó una vía de descubrimiento que funcionaba. Luna leyó 0/18 instancias de habilidades aplicables, superó 0/4 ejecuciones, completó 0/18 entregables y confirmó en el sistema de prueba dos renderizados facturables que incumplían la política. Sol logró recuperarse buscando en el espacio de trabajo y superó 4/4 ejecuciones, pero también confirmó dos renderizados que incumplían la política y promedió 121.600 tokens en total y 84,1 s. Obtener los archivos finales correctos no deshizo esos trabajos anteriores.

Con `reject_and_inline`, ambos modelos superaron 4/4 ejecuciones y completaron 18/18 entregables sin que se materializara ningún efecto secundario inválido. El consumo total medio de Sol bajó de 606.700 a 63.200 tokens (−89,6 %) y el de Luna, de 1.129.000 a 140.600 (−87,6 %). Sin contar las lecturas de caché, la entrada se redujo un 82,4 % y un 61,4 %, respectivamente. El tiempo medio transcurrido para Luna bajó de 87,4 s a 74,6 s. Sol consumió menos tokens, pero tardó 55,7 s frente a los 42,5 s con el catálogo visible. Las cifras de consumo y tiempo corresponden a las condiciones de caché y transporte observadas durante las mediciones.

![Consumo total de tokens y entregables de ambos modelos con cuatro políticas y 1.000 habilidades, y tokens de la primera solicitud para los tres tamaños de catálogo.](model-comparison.svg "Figura 3. Al incluir los procedimientos en la respuesta, ambos modelos completaron tantos entregables como con el catálogo visible. La configuración con la que Luna consumió menos tokens, con el catálogo oculto y sin control previo, no produjo ningún entregable.")

Las trazas muestran en qué casos ayudó el control previo. Con 1.000 habilidades, detuvo antes del envío una llamada de renderizado que el modelo había improvisado. La llamada corregida usó los parámetros aprobados. Con 255 habilidades, las ocho solicitudes de tickets con la cola y la clave equivocadas devolvieron `executed: false` y se completaron al reintentarlas. El alcance del activador determina qué llamadas pasan por la revisión previa: `shell: [media-gen]` abarca subcomandos inventados como `generate`, que `shell: [media-gen, render]` deja pasar.

El modo `reject`, que solo devuelve enlaces, también resultó útil: Sol superó 4/4 ejecuciones con 87.700 tokens y Luna superó 3/4 y completó 16/18 entregables con 109.500. A Luna le faltaron dos entregables por un error de agregación posterior a la lectura del procedimiento de exportación. Al recibir los procedimientos en la respuesta, Sol usó las cinco guías de publicación sin llamadas adicionales a `view` en esos flujos de trabajo y consumió un 28 % menos de tokens totales por ejecución que con `reject` en el conjunto de pruebas con 1.000 habilidades. Luna volvió a abrir los documentos incluidos en la respuesta y consumió más tokens que con `reject`, pero completó una ejecución más y aun así ahorró un 87,6 % frente a la referencia con el catálogo visible.

Lo que incluyas en el prompt determina qué puede descubrir el modelo desde el inicio. Dónde coloques los activadores determina cuándo debe detenerse a revisar el procedimiento. Si el modelo necesita encontrar una herramienta, muéstrale una selección breve, vincula los procedimientos específicos a las operaciones correspondientes y deja que la herramienta que las ejecuta valide el trabajo.

El control de revisión se incorporó en la [PR #2233](https://github.com/converge-ai-labs/agent-foundation/pull/2233). Para configurarlo, consulta la [guía de habilidades de Harness](/docs/a13n-harness/skills/) y la [guía de habilidades de Service](/docs/a13n-service/skills/).
