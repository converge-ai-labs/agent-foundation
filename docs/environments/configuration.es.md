---
title: Configurar proveedores
description: Valida la configuración, las recetas y las credenciales de proveedores para aprovisionar entornos locales, en contenedores o en la nube y conectarte a ellos.
---

Primero elige un [backend](index.md#choose-a-backend). Después, prepara por separado los parámetros de destino, los ajustes de cuenta y las credenciales:

| Entrada                                         | Qué contiene                                       | Ejemplo                                                      |
| ----------------------------------------------- | -------------------------------------------------- | ------------------------------------------------------------ |
| Configuración de destino (`environment_model`)  | Ajustes de espacio de trabajo y de ejecución       | Directorio raíz, montajes del contenedor, métodos requeridos |
| Configuración de cuenta (`configuration_model`) | Ubicación del backend y cuenta elegida             | Docker Engine, dominio de E2B, endpoint HTTP                 |
| Credencial (`credential_model`)                 | Secreto de acceso vigente                          | Clave de API o token EIP para HTTP                           |
| Componente de ejecución                         | Conexión activa o runtime administrado por el host | Dispositivo Local Envd compartido                            |
| `EnvironmentState`                              | Referencia guardada al destino seleccionado        | Identidad del contenedor o sandbox                           |

Llama a `definition.execution_connector(recipe, configuration=..., credential=..., state=...)` para validar estas entradas y construir un conector. Llama a `open()` cuando quieras adquirir los recursos de ejecución. Para usar una conexión del host, pasa `runtime=...` con los ajustes de cuenta y omite `credential`.

Crea o inicia los destinos gestionados por separado: `management.open_provider(configuration=..., credential=...)` obtiene el cliente de gestión. Sigue [Ciclo de vida y estado](lifecycle.md) para ese flujo. Guarda el estado del destino para volver a conectarte y mantén en memoria los clientes activos. Para continuar una sesión de Envd existente, usa una [referencia de recuperación de sesión](remote-envd.md#state-concurrency-and-recovery) independiente.

Las secciones siguientes explican las decisiones de cada backend. Consulta la [referencia de campos generada](configuration-reference.md) para conocer los esquemas completos, los valores predeterminados y los límites numéricos.

## Conexiones salientes del host

Para usar un proxy HTTP, establece `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` o `NO_PROXY` en el entorno del proceso host. También se admiten sus variantes en minúsculas. Estos ajustes enrutan las conexiones HTTP del host. Configura por separado el [tráfico saliente de sesión](../a13n-envd/egress.md) para los comandos que se ejecutan en el dispositivo.

Mantén la verificación TLS activa y usa una CA de confianza para endpoints HTTPS privados. Establecer `A13N_OUTBOUND_TLS_VERIFY=false` antes de construir un cliente HTTP propio desactiva la verificación de certificados y del nombre del host. Los clientes existentes o suministrados, los SDK de terceros y los transportes WebSocket mantienen sus propios ajustes TLS. Consulta [Envd remoto](remote-envd.md#connect-to-an-existing-http-daemon) para configurar el endpoint y la CA.

## Direct Local

1. Apunta `root.path` a un directorio absoluto existente del host, como en el [inicio rápido](getting-started.md).
2. Mantén la configuración predeterminada de solo archivos o añade ejecutables permitidos con el [ejemplo de comandos](commands.md).
3. Para usar sintaxis de shell, añade un perfil con un ID único, un ejecutable absoluto, argumentos fijos si hacen falta y el dialecto `posix` o `powershell`. Habilita explícitamente el modo de inicio de sesión en un shell POSIX compatible. Los perfiles de PowerShell no admiten ese modo.
4. Selecciona el acceso a variables de entorno. `inherit_environment` es falso por defecto. `allowed_environment_keys` vacío rechaza toda asignación o eliminación explícita. Enumera las claves permitidas o usa `None` para permitir cualquiera.

La configuración raíz permite escribir. Si quieres exponerla como montaje de Harness solo para consulta, excluye las acciones de escritura del límite de permisos del montaje. Direct Local se ejecuta con la cuenta del host y no aísla a nivel del sistema operativo. No tiene estado, así que su conector usa `state=None`.

Los límites de recursos del proveedor rigen el contenido de archivos, los procesos concurrentes, el tiempo transcurrido de los comandos y la salida retenida. Son independientes de los límites de presentación de las herramientas. Consulta sus valores predeterminados en la [referencia de campos](configuration-reference.md).

## Local Envd

Configura Local Envd en dos niveles:

1. **Inicia el dispositivo.** Proporciona al runtime del host una `LocalEnvdLaunchConfiguration`: identidad de ejecución, sandbox de archivos, modo de red, directorio predeterminado, raíces de ejecutables, perfiles de shell y límites de recursos. Las raíces de ejecutables y los perfiles de shell empiezan vacíos. El [límite del host](../a13n-envd/isolation.md) determina las funciones de aislamiento disponibles.
2. **Selecciona cada sesión y la vista de directorio.** Configura la política de arranque en `LocalEnvdEnvironmentConfiguration.session`: directorio de trabajo, sandbox, `egress_mode`, `egress`, ciclo de vida y selección de comandos. `working_directory` en el nivel exterior selecciona la vista de directorio; `required_methods` y `expected_boundary` validan la ejecución resultante. Un propietario de sesión compartido del host permite que varias vistas usen esa sesión. La política de archivos determina a qué puede acceder el worker; el directorio de trabajo de la vista define dónde empieza.

Si omites el directorio de trabajo, se usa el valor predeterminado del dispositivo. Un host que guarda las selecciones de una ejecución resuelve un directorio explícito antes de admitir trabajo. Los límites de salida deben ser compatibles: las vistas previas caben en cada flujo, la sesión reserva espacio para ambos flujos y sus búferes caben en la cuota del dispositivo.

Mantén `LocalEnvdProviderRuntime` compartido hasta que se cierren todas las ejecuciones que lo usan. Después, ciérralo por separado o sal de su contexto asíncrono. Al cerrar una ejecución se libera su uso; un propietario de sesión compartido se desvincula al liberar el último uso y conserva el estado de recuperación. Local Envd está disponible para quienes usan la biblioteca y para Harness UI. Service no ofrece este proveedor.

## Docker

Consulta [Entorno de ejecución Docker](providers.md#docker-runtime) para los ajustes de destino, los requisitos de imagen y los clientes compartidos de Engine. En la referencia de campos, `DockerRecipe` gestiona un destino y `DockerEnvironmentConfiguration` conecta al destino seleccionado.

## Proveedores en la nube

Consulta [Proveedores en la nube](cloud-providers.md) para ver ajustes de cuenta, credenciales, diferencias de ejecución y preparación del escritorio. La [referencia de campos](configuration-reference.md#cloud-providers) separa las entradas de destino fijo de Harness de las recetas de gestión de Service, que pueden preparar imágenes o instantáneas automáticamente. Construir un conector no crea un destino facturable.

### E2B

Consulta la configuración y los límites del backend en [E2B](cloud-providers.md#e2b-runtime).

### Daytona

Consulta la configuración y los límites del backend en [Daytona](cloud-providers.md#daytona).

### Modal

Consulta la configuración y los límites del backend en [Modal](cloud-providers.md#modal).

### Vercel Sandbox

Consulta la configuración y los límites del backend en [Vercel Sandbox](cloud-providers.md#vercel-sandbox).

### Fly.io Sprites

Consulta la configuración y los límites del backend en [Fly.io Sprites](cloud-providers.md#flyio-sprites).

### boxd

Consulta la configuración y los límites del backend en [boxd](cloud-providers.md#boxd).

### kosa8

Consulta la configuración y los límites del backend en [kosa8](cloud-providers.md#kosa8).

## Envd remoto por HTTP o WebSocket

1. Registra o selecciona el dispositivo administrado externamente. El campo `RemoteEnvdStateData.device_id` lo identifica.
2. Define la política inicial en `RemoteEnvdEnvironmentConfiguration.session`, con `egress_mode` opcional y `egress`, que solo admite referencias. Establece `working_directory` en el nivel exterior para la vista de directorio y añade `required_methods` y, si corresponde, `expected_boundary`. Los permisos de sesión deben respetar el límite del despliegue del daemon.
3. Proporciona los ajustes de transporte. HTTP usa `endpoint` y `HttpEnvdCredential` por separado. WebSocket usa el conector o runtime autenticado del host.
4. Abre una ejecución para adquirir la sesión y ciérrala después de usarla. El propietario externo se encarga de aprovisionar, detener, destruir y mantener vivo el destino.

HTTP usa por defecto 10 segundos para inicializar, 30 segundos por solicitud y hasta 32 solicitudes en curso. Los enlaces privados sin cifrar requieren habilitación explícita. WebSocket tiene un tiempo de espera de conexión de 10 segundos por defecto; el runtime del host controla la conexión y los ajustes del protocolo. Estos tiempos de espera de los proveedores son distintos de los valores del cliente de bajo nivel.

Continúa con [Envd remoto](remote-envd.md) para configurar el transporte o con el [cliente EIP de Python](../a13n-envd/python-client.md) para operar directamente sobre sesiones.
