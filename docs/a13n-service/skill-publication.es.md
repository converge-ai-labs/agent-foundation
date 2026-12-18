---
title: Referencia de publicación de skills
description: Compara los montajes compartidos de solo lectura del host y la sincronización aislada en el entorno para publicar skills del espacio de trabajo en las ejecuciones de agentes de Service.
---

Consulta esta referencia después de [importar y probar una skill del espacio de trabajo](skills.md#add-a-skill). Elige la publicación compartida para usar las rutas habituales, o la aislada si hay agentes que se ejecutan en paralelo y deben conservar versiones distintas de un paquete. Estos modos se aplican a las skills importadas al espacio de trabajo (las skills integradas del host se montan en modo de solo lectura en `/platform-skills`).

## Sincronización durante la ejecución

Elige el modo de publicación en la configuración JSON avanzada del agente. El modo determina dónde se guardan los archivos de las skills en el entorno principal:

| Necesidad                                                        | Modo                      |
| ---------------------------------------------------------------- | ------------------------- |
| Usar las rutas compartidas habituales de las skills              | `shared` (predeterminado) |
| Ejecutar simultáneamente versiones distintas con el mismo nombre | `isolated`                |

Para seleccionar skills importadas del espacio de trabajo o solicitar la limpieza compartida, necesitas un entorno principal. Cada subagente usa su propia política.

### Directorios compartidos

Este fragmento de configuración selecciona una skill y especifica los valores predeterminados. Sustituye `sk_...` por el ID de la skill importada:

```json
{
  "skills": [{"skill_id": "sk_..."}],
  "skill_sync": {"mode": "shared", "overwrite": true, "cleanup": false}
}
```

Al abrir la conexión con el entorno principal, Service publica cada paquete seleccionado en `/workspace/.agents/skills/<name>`. Con `overwrite: true`, sustituye el directorio completo y elimina los archivos obsoletos. Configura `overwrite: false` para comprobar los directorios por lotes y conservar los que ya existan sin descargar sus archivos comprimidos, aunque su contenido difiera de las revisiones seleccionadas.

Mantén `cleanup: false` cuando varios agentes independientes compartan el entorno. Si habilitas la limpieza, se eliminan de la raíz compartida las entradas que no estén seleccionadas. Si no seleccionas ninguna, se vacía la raíz, incluidas las skills que otro agente esté usando. El modo compartido no usa una caché de paquetes.

Si dos publicaciones tienen el mismo nombre, prevalece la última. Por eso, un proceso que esté leyendo una skill puede encontrar la versión de otra ejecución, y dos lecturas separadas pueden acceder a versiones distintas, ya que los directorios se publican de uno en uno. Usa el modo aislado cuando cada agente necesite seguir leyendo el paquete que seleccionó.

### Paquetes aislados

Usa este fragmento para conservar distintas versiones de un paquete en paralelo:

```json
{"skill_sync": {"mode": "isolated", "cache_count": 128}}
```

El catálogo apunta a `/workspace/.agents/skill-cache/<package-digest>/<name>`. Los archivos comprimidos idénticos comparten un directorio, mientras que las versiones distintas usan rutas diferentes. `cache_count` establece un límite flexible para el número de paquetes. Cada agente elimina paquetes inactivos con un límite que, como mínimo, cubre la cantidad de paquetes que tiene seleccionados. Los paquetes activos están protegidos, por lo que la caché puede superar el límite. Usa `0` para desactivar esta limpieza.

La limpieza compartida no afecta a esta caché. Service no sobrescribe los paquetes aislados ya publicados, aunque las operaciones autorizadas de archivos y shell pueden modificarlos. La publicación aislada separa las versiones; los archivos siguen siendo modificables.

### Cambia el modo para una sola ejecución

Para usar el modo aislado con un solo mensaje, incluye este fragmento al enviarlo:

```json
{"options": {"overrides": {"skill_sync": {"mode": "isolated"}}}}
```

La configuración específica de la ejecución sustituye el bloque completo. Los campos omitidos toman los valores predeterminados del modo elegido. `overwrite` y `cleanup` corresponden al modo compartido; `cache_count`, al aislado. Los subagentes conservan sus propias políticas.

### Publicación y limpieza

Service prepara el paquete completo antes de publicar su directorio. En los sistemas de archivos compatibles de Linux y macOS, el reemplazo atómico conserva el directorio anterior si falla la publicación. En Windows, para sustituir un directorio existente se elimina el anterior y se cambia el nombre del nuevo. Los lectores pueden encontrar un intervalo en que el directorio no esté disponible. Si hay un fallo, el destino puede quedar ausente o con parte de su contenido eliminado. En otros sistemas que no admiten el reemplazo atómico, la operación falla y el directorio anterior queda intacto.

Tras una cancelación o un resultado incierto del proveedor, inspecciona el entorno antes de volver a intentar la operación o de hacer la limpieza. Es posible que el reemplazo ya se haya publicado o que queden archivos de preparación y protecciones de caché. Detén todos los clientes antes de limpiar manualmente directorios de preparación abandonados, marcas que mantienen paquetes en caché o bloqueos de expulsión. Estas protecciones no caducan por tiempo, y la coordinación de la caché requiere que las operaciones sobre el sistema de archivos compartido sean coherentes entre clientes. Service no lee ni migra la antigua estructura `.a13n/skills`.
