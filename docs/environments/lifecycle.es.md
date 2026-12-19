---
title: Ciclo de vida y estado
description: Separa el aprovisionamiento de destinos (EnvironmentProvider) de los conectores inertes (EnvironmentConnector) y de los ámbitos por ejecución (EnvironmentExecution).
---

Para reutilizar un espacio de trabajo entre ejecuciones, administra el destino por separado. El host crea o inicia el destino y guarda su referencia. Harness abre una ejecución contra ese destino y la cierra al terminar la ejecución del agente.

## Tres objetos

| Objeto                 | Uso                                                                                                                                   |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| `EnvironmentProvider`  | Gestionar destinos mediante un cliente de Service vinculado a una cuenta: crear, iniciar, inspeccionar, detener, renovar o destruir   |
| `EnvironmentConnector` | Describir un destino fijo para reutilizarlo, sin adquirir un cliente activo al construirlo                                            |
| `EnvironmentExecution` | Acceder a las operaciones disponibles después de `await connector.open()`, con sus propios clientes, identificadores y `execution_id` |

Reutiliza un conector en varias ejecuciones y abre un ámbito de ejecución separado para cada propietario. Abrirlo conecta directamente al destino ya preparado. Si se pierde el destino guardado, vuelve a la gestión del ciclo de vida del host para conciliarlo o aprovisionar un sustituto.

Cerrar una ejecución libera recursos según el backend. Docker y E2B nativos desconectan las observaciones, Direct Local limpia los procesos bajo su control y Envd limpia los recursos de sesión. Cerrar un cliente de gestión libera ese cliente. Al cerrar una ejecución o un runtime se liberan los identificadores de conexión locales y se conserva el destino subyacente para futuras ejecuciones.

## Gestionar y publicar antes de ejecutar

Para un destino gestionado, sigue esta secuencia:

1. Adquiere el derecho a gestionar el ciclo de vida según la política de concurrencia del host y carga el estado actual.
2. Crea un destino si no hay ninguno seleccionado o inicia el destino conservado.
3. Publica el estado resultante, incluido el estado observado antes de un fallo.
4. Construye un conector de destino fijo con el estado publicado y entrégalo a la ejecución.

Este fragmento asíncrono requiere `a13n-service`, ajustes de cuenta de Docker, tu `state_store` y un `executable`. `PreparedSource` es la clase del host que se muestra en la [guía de entornos de Harness](../a13n-harness/environments.md#supply-a-source). Controla la concurrencia durante la carga, la gestión y la publicación, y protege la publicación ante cancelaciones en el host. Mantén la E/S del proveedor fuera de las transacciones de base de datos. Los ID del ejemplo son ilustrativos: conserva la identidad real de la operación de ciclo de vida al conciliarla.

```python
from a13n_service.providers.environments.docker.definition import DOCKER
from a13n_service.providers.environment.errors import observed_environment_state

recipe = {"image": "ghcr.io/converge-ai-labs/a13n-sandbox:dev"}
state = await state_store.load(environment_key)
async with await DOCKER.open_provider(configuration=account_configuration) as provider:
    try:
        if state is None:
            state = await provider.create(recipe, environment_id="env-workspace", operation_id="op-create")
        else:
            state = await provider.start(recipe, environment_id="env-workspace", state=state, operation_id="op-start")
    except BaseException as error:
        observed = observed_environment_state(error, state)
        await state_store.publish(environment_key, observed)
        raise
    await state_store.publish(environment_key, state)
    connector = DOCKER.execution.execution_connector(
        DOCKER.execution_environment(recipe), configuration=account_configuration,
        environment_id="env-workspace", state=state
    )

result = await executable.run("Continue the task", environment=PreparedSource(connector))
```

Tras la publicación, el registro del host identifica qué destino reutilizar. `EnvironmentState` contiene esa referencia sin credenciales. No incluye clientes activos, permisos de montaje ni autorización para destruir el destino. El conector conserva una copia independiente y la ejecución no produce estado de gestión para guardar al terminar. `HarnessState.environment_states` resume las referencias de montaje; el registro del host sigue siendo autoritativo.

La creación puede asignar un destino y luego fallar antes de dejarlo listo. `EnvironmentManagementError` y `EnvironmentManagementCancelled` conservan el estado observado. `observed_environment_state(error, previous)` recorre la cadena de excepciones y devuelve la observación; si no encuentra ninguna, devuelve la referencia anterior. Un `None` confirmado significa que se eliminó la referencia. Publica la observación según la política de actualización condicional del host antes de liberar el control del ciclo de vida.

## Destrucción explícita

Cuando el host decida retirar un destino, usa el proveedor de gestión. Este fragmento utiliza la misma configuración de publicación y concurrencia del host:

```python
async with await definition.open_provider(
    configuration=account_configuration, credential=current_credential
) as provider:
    try:
        await provider.destroy(recipe, environment_id="env-workspace", state=state, operation_id="op-destroy")
    except BaseException as error:
        await state_store.publish(environment_key, observed_environment_state(error, state))
        raise
    await state_store.publish(environment_key, None)
```

Elimina la referencia guardada después de confirmar la destrucción o la ausencia. Si el resultado es incierto, conserva la referencia conocida para inspeccionarla. La destrucción afecta al recurso validado y a los recursos propios del proveedor. Los directorios del host, los orígenes de montajes enlazados y los volúmenes ajenos quedan en manos de sus propietarios.

## Métodos de gestión y ejecución

Elige la operación de la fase actual con esta tabla:

| Método                                                     | Resultado o efecto                                                                    |
| ---------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| `definition.open_provider(...)`                            | Cliente de gestión de cuenta; no selecciona ni modifica destinos                      |
| `provider.create(recipe, ..., operation_id=...)`           | Destino nuevo o conciliación de la misma asignación                                   |
| `provider.start(recipe, ..., state=..., operation_id=...)` | Inicio del destino representado según su contrato de reanudación                      |
| `provider.inspect(recipe, ..., state=...)`                 | Consulta de solo lectura del estado (`running`, `stopped` o `absent`) y la referencia |
| `provider.stop(...)` / `destroy(...)`                      | Mutación explícita del ciclo de vida cuando el proveedor la admite                    |
| `provider.keepalive(...)`                                  | Renovación programada por el host                                                     |
| `definition.execution.execution_connector(...)`            | Conector de destino fijo validado                                                     |
| `connector.open()`                                         | Ejecución nueva y lista                                                               |
| `execution.check_ready(families)`                          | Comprobación de solo lectura de la ejecución actual                                   |
| `execution.close()`                                        | Limpieza idempotente de esa ejecución                                                 |

Los conectores se pueden seguir usando tras cerrar el cliente de gestión. Los runtimes prestados tienen un propietario separado en el host: pasa los ajustes de cuenta si se necesitan, omite las credenciales cuando uses un runtime ajeno y ciérralo después de que terminen quienes lo usan. Local Envd requiere ese runtime del host. HTTP y WebSocket Envd se limitan a conectar.

## Gestionar fallos

Inspecciona el error antes de decidir cómo continuar. Las capas de gestión y del proveedor usan `EnvironmentProviderError`; las operaciones usan `EnvironmentError`. Muestra `safe_projection()` a los usuarios y conserva la excepción completa para el diagnóstico local.

| Certeza del resultado | Siguiente paso                                                                              |
| --------------------- | ------------------------------------------------------------------------------------------- |
| `not_dispatched`      | Corrige los datos de entrada o las condiciones de ejecución y decide si volver a intentarlo |
| `known`               | Gestiona el resultado confirmado; comprueba aparte si se admite el reintento                |
| `unknown`             | Inspecciona o concilia la operación original y el destino antes de reintentar               |

Si falla una comprobación del plano de control, considera desconocido el estado del destino hasta que el proveedor vuelva a responder. Para volver a conectar, abre explícitamente otra ejecución o reemplaza el montaje de Harness. Usa referencias nuevas de procesos, salida y equipo en la nueva ejecución.

Envd puede volver a vincular una sesión retenida mediante una [referencia de recuperación del host](remote-envd.md#state-concurrency-and-recovery), independiente del estado portable del destino. La vinculación no reproduce operaciones ni restaura referencias de ejecución anteriores. Consulta la [comparación de proveedores](cloud-providers.md#reconnection-and-lifecycle) para ver cómo se detienen, conservan los archivos y vencen.
