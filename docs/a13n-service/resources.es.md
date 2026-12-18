---
title: Conceptos básicos sobre los recursos
description: Descubre cómo se asignan los recursos a los espacios de trabajo en Service, cómo funciona el control de concurrencia optimista con ETag/If-Match y cómo se administran las credenciales de solo escritura y se fijan las revisiones.
---

Para crear un agente que trabaje con notas de un proyecto, conecta primero una cuenta de proveedor, guarda un modelo de ese proveedor y selecciona el modelo en un agente. Agrega una conexión para usar herramientas de sistemas de negocio o una plantilla de entorno para trabajar con archivos. Estos objetos guardados son **recursos del espacio de trabajo**. Aquí se explica cómo identificarlos, modificarlos y retirarlos.

Para conocer los pasos de creación, consulta [Modelos](models.md), [Herramientas y conexiones](tools.md), [Skills](skills.md), [Entornos](environments.md), [Memoria](memory.md) o [Archivos y webhooks](files-and-webhooks.md).

## Espacios de trabajo

Selecciona el espacio de trabajo antes de configurar los recursos. Cada recurso pertenece a un único espacio de trabajo, no se transfiere y solo puede hacer referencia a otros recursos del mismo espacio. Por ejemplo, un modelo usa uno de los proveedores de modelos del espacio de trabajo. Las solicitudes de recursos fuera del espacio seleccionado devuelven `404`.

Las colecciones de la API se encuentran bajo `/api/v1`, por ejemplo, `/api/v1/agents`. Las credenciales determinan el espacio de trabajo, tal como se describe en [Convenciones HTTP](http.md#workspace). Para crear y modificar recursos se necesita `write`; las suscripciones a webhooks requieren `admin`. En Console, administra las cuentas de proveedores en **Workspace settings → Providers**.

## Ciclos de vida

Elige la operación en función de lo que quieras cambiar:

| Cambio                                                                             | Qué ocurre                                                                                                                                           |
| ---------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| Editar un proveedor, modelo, conexión, plantilla de entorno, suscripción o memoria | El recurso vigente se actualiza directamente. Si cambian campos versionados, avanza su `version`. Los usos posteriores consultan el recurso vigente. |
| Editar la configuración de un agente o una Skill                                   | Service publica una revisión inmutable y numerada. El registro principal identifica el recurso y selecciona su revisión predeterminada.              |
| Cambiar el nombre, la descripción o las etiquetas de un agente o una Skill         | Solo cambia el registro principal; las revisiones de configuración se conservan intactas.                                                            |

Cada ejecución queda fijada a las revisiones que acepta. Cambiar la revisión predeterminada de un agente afecta a las ejecuciones posteriores que no fijen una, mientras que las ya aceptadas terminan con la revisión que tenían fijada. Los recursos vigentes se siguen consultando en su estado actual: deshabilitar un proveedor o una conexión impide que se vuelva a usar. Si publicas una configuración idéntica a la predeterminada actual, Service devuelve esa revisión con `201` sin cambiar el registro principal, incluso con `make_default: false`.

Cuando ya no necesites un recurso, usa la operación correspondiente para retirarlo:

| Recurso                           | Operación y resultado                                                                                                                        |
| --------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| Proveedores, modelos              | `PATCH {"enabled": false}` impide que se vuelvan a usar. También se pueden eliminar los proveedores que no estén en uso; consulta más abajo. |
| Conexiones, plantillas de entorno | `PATCH {"enabled": false}` impide que se vuelvan a usar. `POST …/revoke` elimina la credencial de una conexión.                              |
| Agentes, Skills                   | `POST …/archive` conserva el registro principal y el historial de revisiones; `POST …/unarchive` vuelve a habilitar su uso.                  |
| Activos                           | `DELETE` retira el activo y mantiene sus bytes disponibles para consultar el historial.                                                      |
| Suscripciones, entornos           | Usa la operación `DELETE` del tipo de recurso.                                                                                               |
| Memorias independientes           | `DELETE` elimina los montajes, los archivos y el historial, o purga el espacio de nombres de los registros. Consulta [Memoria](memory.md).   |

## Convenciones comunes

Usa una **clave de modelo** en las rutas de modelos y en la configuración de los agentes. Las claves son inmutables y únicas en el espacio de trabajo. Admiten de 1 a 128 caracteres: letras minúsculas, dígitos, `-` y `.`. Deben comenzar con una letra o un dígito (`^[a-z0-9][a-z0-9.-]{0,127}$`). Las vistas de modelos no tienen `id`. Los demás recursos usan ID con un prefijo que indica su tipo, como `ap_…` para un agente y `sk_…` para una Skill. Las revisiones tienen sus propios ID.

Antes de actualizar un recurso, consulta su estado actual y guarda su ETag. Envía ese valor exacto en `If-Match`. Un valor desactualizado devuelve `412`; si el valor es obligatorio y no se envía, la respuesta es `428`. Sigue el [ejercicio completo de actualización condicional](http.md#concurrency-control) y vuelve a consultar el recurso para comprobar el cambio.

Usa hasta 32 `labels` en agentes, Skills y plantillas de entorno para organizar los recursos. Filtra con `?label=key:value`. Puedes usar hasta ocho selectores, todos los cuales deben coincidir. Las listas de agentes y Skills también aceptan `q` para buscar por nombre o descripción sin distinguir mayúsculas de minúsculas y `archived=true|false`. Las vistas incluyen los ID de quien creó y de quien editó el recurso, así como las marcas de tiempo. El [registro de auditoría](identity.md#audit) registra los cambios en los recursos.

## Proveedores

Un proveedor guarda una cuenta configurada en un backend. Elige el tipo adecuado para tu tarea:

| Tipo          | Para qué sirve                                                           |
| ------------- | ------------------------------------------------------------------------ |
| `model`       | [Inferencia de modelos](models.md)                                       |
| `web`         | [Búsqueda web y extracción de contenido](tools.md#web-search-and-scrape) |
| `environment` | [Entornos de ejecución](environments.md)                                 |
| `connector`   | [Conexiones mediante conectores](tools.md#composio-connections)          |
| `memory`      | [Memorias de registros](standalone-memory.md#record-memories)            |
| `browser`     | [Cuentas de navegadores gestionados](browsers.md)                        |

1. Abre **Workspace settings → Providers**, elige la categoría y agrega un proveedor del tipo que necesitas.
2. Completa la configuración y las credenciales. Console genera el formulario a partir de `GET /api/v1/provider-types/{kind}`. La respuesta contiene los JSON Schema de configuración y credenciales, los requisitos de las credenciales y los enlaces de configuración. Los tipos de modelos también describen sus API y ajustes; los tipos web enumeran las operaciones; y los tipos de entornos describen las recetas y los ciclos de vida que admiten.
3. Guarda el proveedor y usa su ID al crear el modelo, la conexión, la plantilla o la memoria que dependa de él. Los clientes de la API lo crean en `/{kind}-providers` con `type`, `name`, `config` y la credencial que requiere el tipo.
4. Si el proveedor admite una prueba, ejecútala y luego prueba el flujo real. `POST …/{provider_id}/test` requiere `run` y devuelve `succeeded`, `failed` o `unsupported`. Si la comprobación de conectividad es satisfactoria, usa el recurso en una ejecución real del agente para verificar de extremo a extremo los permisos de la tarea.

Un resultado `unsupported` indica que el tipo no tiene una comprobación disponible; verifícalo mediante una ejecución. Los tipos web no tienen comprobación. Entre los tipos de entorno, solo se comprueba Docker: se contacta su motor sin crear recursos. Los tipos de modelos usan la comprobación de conexión que declaran. Los proveedores de memoria leen una página de un espacio de nombres que no usa ninguna memoria.

Al rotar credenciales o trasladar un endpoint, ten en cuenta estas reglas de actualización:

- Las credenciales se cifran y son de solo escritura. Las vistas solo exponen `credential_configured`. En un `PATCH`, si envías `credential`, sustituyes la credencial. Con `null`, la eliminas; si omites el campo, la conservas.
- Al cambiar `config`, incluida la URL base, se conservan la credencial y las cabeceras adicionales del proveedor de modelos si se omiten en la solicitud. Un `extra_headers` vacío también conserva los valores guardados. Para eliminar una cabecera concreta, asigna `null` a su nombre. La nueva configuración debe admitir la credencial y los nombres de las cabeceras que se conserven.
- Los endpoints deben cumplir la [política de solicitudes salientes](configuration.md#outbound-requests) del despliegue. El uso de HTTP sin cifrar requiere autorizar el origen de forma explícita. Esta política permite direcciones IP privadas. Aplica las restricciones de red en el perímetro del despliegue.

Deshabilita un proveedor con `PATCH {"enabled": false}` para impedir que se vuelva a usar. El mantenimiento de sus entornos existentes continúa. Para eliminar un proveedor que no esté en uso, abre su cuadro de edición, selecciona **Delete** y confirma. Esto elimina de forma permanente la configuración y las credenciales locales de Service sin afectar a la cuenta del proveedor externo ni a sus recursos nativos. Si existen referencias desde recursos o configuraciones conservadas, o hay tareas de limpieza pendientes, la eliminación devuelve `provider_in_use`. En ese caso, deshabilita el proveedor. Los [proveedores de entornos](environments.md#providers) muestran las referencias de las plantillas y los entornos antes de eliminar el proveedor.

## Credenciales de tráfico saliente

Una credencial de tráfico saliente almacena un token estático para las solicitudes HTTPS controladas de Envd. Pertenece a un solo espacio de trabajo y usa un ID `ecred_…`. Para crearla, editarla, rotarla o revocarla se requiere el permiso `write` del espacio de trabajo. Los valores se cifran y son de solo escritura; las consultas del recurso solo devuelven metadatos y versiones.

En Console, abre **Capabilities → Credentials**. Selecciona **Add credential** para crear un recurso de token y abre su página de detalles para editar los metadatos, rotar el token o consultar cómo se aplica a las sesiones. **Configuration** muestra los dominios inmutables y la acción de revocación. Los campos del token aparecen vacíos y se borran al cerrar el cuadro de diálogo. Los valores guardados no se pueden volver a leer. Al guardar correctamente, Service confirma la versión que se muestra. **Sync active Sessions** solicita un reintento asíncrono y deja desconectadas las sesiones inactivas. La vista del estado de aplicación se actualiza cada diez segundos mientras esté abierta. El inspector de detalles del entorno también tiene una sección **Credentials**. Expándela para consultar las referencias a credenciales y su estado de aplicación en ese entorno.

1. Crea el recurso con `POST /api/v1/egress-credentials`. Envía `name`, `description` opcional, `allowed_hosts` y `value`. Los hosts permitidos deben ser nombres DNS exactos en ASCII, como `api.github.com`. Se rechazan las URL, las direcciones IP y los comodines. El token debe contener entre 1 y 8192 bytes en UTF-8, sin caracteres de control ASCII.
2. Consulta el recurso y guarda su ETag. Usa `PATCH /api/v1/egress-credentials/{id}` con `If-Match` para editar el nombre o la descripción. Los hosts permitidos se fijan al crear la credencial; crea un recurso nuevo si necesitas cambiarlos.
3. Rota el token con `PUT /api/v1/egress-credentials/{id}/value`, `If-Match` y `{"value": "<new token>"}`. La respuesta devuelve `202` y la nueva `credential_version`. Al editar los metadatos solo cambia la `version` general del recurso.
4. Revoca la credencial con `POST /api/v1/egress-credentials/{id}/revoke` e `If-Match`. Esto borra el valor almacenado y marca la credencial como revocada de forma permanente. Para volver a usar una credencial, crea otro recurso. No existe una operación para restaurar el anterior ni para eliminarlo de forma definitiva.

Usa `GET /api/v1/egress-credentials/{id}/sessions` para consultar el estado de aplicación en cada sesión de Envd o `GET /api/v1/environments/{id}/credential-sessions` para consultar un solo entorno. Sigue `next_cursor` sin cambiar el destino. `applied` indica que la última versión confirmada coincide con la de la sesión nativa registrada. Para saber si la conexión está en línea, hace falta una comprobación independiente. `pending` y `retry` se refieren a una ejecución activa de la que hay seguimiento; `on_next_use` queda a la espera de una nueva conexión; `on_create` espera a que se cree la sesión nativa; y `unknown` indica que la sesión actual no se puede confirmar. La revocación queda confirmada en una sesión solo cuando se aplica allí la versión revocada de la credencial.

`POST /api/v1/egress-credentials/{id}/sync` requiere el permiso `write` del espacio de trabajo y devuelve `202` tras pedir a los propietarios de las sesiones activas que vuelvan a comprobar la versión. Funciona tanto con recursos activos como revocados, no modifica la versión del recurso, no requiere `If-Match` y deja desvinculadas las sesiones inactivas. Consulta los endpoints de aplicación a sesiones descritos arriba para seguir el avance de la actualización.

Un `202` confirma que Service guardó la rotación o la revocación y puso en cola la actualización asíncrona de las sesiones. Revoca también los tokens comprometidos directamente en el proveedor externo. Las herramientas de plataforma del agente y MCP de administración no pueden escribir credenciales. MCP solo expone consultas de metadatos.

Para seleccionar las credenciales de un agente, abre **Environment → Default Session configuration** en su editor. Configura el tráfico HTTPS saliente controlado, los destinos permitidos y una vinculación de credencial, como `GH_TOKEN` para `api.github.com`. Si usas una lista de destinos permitidos, incluye en ella todos los dominios donde se inyecta la credencial. **Agent usage preview** muestra la variable y un comando de ejemplo. Guarda el agente para publicar estos valores predeterminados de las nuevas vinculaciones del entorno principal. Las vinculaciones de conversaciones existentes conservan su configuración. **Edit Session JSON** permite acceder a otros ajustes de la sesión y actualiza el borrador antes de que lo guardes. Si importas un agente a otro espacio de trabajo, selecciona credenciales que estén disponibles allí.

Para una conversación existente, abre **Session configuration** en el montaje de entorno y consulta o edita la vinculación persistente. Para guardar se requiere el permiso `run` del espacio de trabajo. El cambio se aplica a ejecuciones posteriores: una ejecución aceptada conserva su configuración, y una nueva no puede reemplazar la política de la sesión mientras haya trabajo que use esa vinculación. Si hay un conflicto, se conserva el borrador. Carga la versión actual, compárala con el borrador y guarda los cambios de forma explícita. En los detalles de la ejecución, expande **Environments and memory → Captured Session configuration** para consultar las referencias que se aceptaron para esa ejecución. La versión de credencial actual que se muestra es la más reciente del recurso; puedes compararla con la instantánea registrada en la ejecución.

Cada página del estado de aplicación incluye recuentos `summary` de toda la colección. Console los muestra encima de las referencias paginadas. Cada versión de una vinculación se cuenta una sola vez, aunque incluya varias variables. Solo se cuenta como confirmada si se aplicaron todas las referencias seleccionadas. Los recuentos también distinguen los estados en espera de sincronización activa, reintento, próximo uso o creación, y los estados sin confirmar. Estos recuentos se basan en el estado registrado, sin comprobar las conexiones nativas.
