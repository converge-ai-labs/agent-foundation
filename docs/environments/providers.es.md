---
title: Proveedores y configuración de ejecución
sidebarTitle: Proveedores y ejecución
description: Configura runtimes del host para Local Envd y Docker, administra conexiones compartidas a daemons y separa la limpieza del runtime de la destrucción del destino.
---

Configura un proveedor en tres partes: una receta describe el destino, los ajustes de cuenta y las credenciales permiten acceder al backend, y un runtime conserva los clientes compartidos. Empieza por [Elegir un backend](index.md#choose-a-backend) y sigue la configuración que corresponda. Usa [Plugins de proveedores](provider-plugins.md) para añadir un adaptador propio.

## Proveedores integrados

Elige un backend y el modo de ejecución nativo o Envd en la [tabla de selección de backend](index.md#choose-a-backend). La gestión del destino se encarga de crearlo, detenerlo, reanudarlo y eliminarlo. Esta página cubre los clientes de ejecución que controla el host. Para cuentas en la nube, preparación de escritorio y límites, consulta [Proveedores en la nube](cloud-providers.md); para ampliar el catálogo, consulta [Plugins de proveedores](provider-plugins.md).

Mantén abiertos los runtimes compartidos de dispositivos hasta que terminen todos los que los usan. Cada ejecución de Envd abre una sesión independiente con un directorio de trabajo fijo. Las sesiones controlan sus recursos de ejecución; el host proporciona la autorización de tenants y asigna los contenedores. Antes de desplegar un sandbox o el tráfico saliente controlado, revisa [los requisitos vigentes y verifica la imagen](../a13n-envd/egress.md#verify-a-sandbox-image).

## Entorno de ejecución Local Envd

Instala un binario `a13n-envd` compatible y construye un runtime que controle el host:

```python
from a13n_harness.providers.environment.local_envd.runtime import (
    LocalEnvdProviderRuntime,
    TemporaryLocalEnvdRuntimeAllocator,
    resolve_a13n_envd_executable,
)

runtime = LocalEnvdProviderRuntime(
    executable=resolve_a13n_envd_executable(),
    allocate_private_runtime=TemporaryLocalEnvdRuntimeAllocator(),
)
```

El resolvedor comprueba primero la ruta explícita, después `A13N_ENVD_EXECUTABLE` y por último el ejecutable `a13n-envd` de la plataforma en `PATH`. Define la variable en el proceso del host. La biblioteca no carga `.env`, no instala el binario ni recurre a Direct Local como alternativa.

Pasa `runtime` al conector Local Envd. El primer uso inicia un dispositivo compartido y comprueba que coincidan exactamente las versiones del daemon y del cliente. Cada ejecución que se abre obtiene una sesión independiente. Cierra las ejecuciones tras usarlas y llama a `await runtime.close()` al apagar el host.

Elige la configuración de arranque del sandbox y del tráfico saliente antes del primer uso. Envd la aplica dentro del límite externo que proporciona el host mediante su cuenta, contenedor o VM. La construcción del runtime no comprueba el aislamiento nativo. Sigue el [ejemplo de Local Envd](examples.md#local-envd) o prueba el proveedor real con `make local-envd-test`.

## Entorno de ejecución Docker

Para un destino Docker gestionado:

1. Apunta `DockerConnectionConfiguration.docker_host` al Engine accesible desde el host. Para volver a conectarte, necesitas acceso al mismo Engine. El [despliegue Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose) de Service muestra cómo accede al socket su proceso sin privilegios de root.
2. Elige un modo de ejecución. `DockerRecipe` usa `execution="native"` (Docker exec) por defecto. Usa `execution="envd_http"` para ejecutar comandos con el daemon Envd de la imagen.
3. Comprueba la [imagen predeterminada](../a13n-service/environments.md#docker-image-versions). En las versiones estables y RC de Service, `DockerRecipe` usa `ghcr.io/converge-ai-labs/a13n-sandbox:1.0.0` por defecto. Las compilaciones de Service desde el código fuente, las versiones de desarrollo y `DockerEnvironmentConfiguration` de Harness usan la etiqueta `:dev` por defecto.
4. Añade límites de recursos y, si los necesitas, montajes enlazados del host. Las rutas `source` deben existir en el equipo del Engine. `read_only` es verdadero por defecto y no se admiten volúmenes con nombre de Docker. Mantén `/workspace` y los metadatos privados de comandos en el sistema de archivos propio del contenedor.
5. Crea el destino, guarda su estado y abre un conector. Descargar o recompilar una etiqueta de imagen no reemplaza un contenedor existente.

La política predeterminada `pull_policy="if_missing"` descarga solo las imágenes ausentes. Con `"never"`, una imagen ausente produce `environment_image_missing`. Para identificar la imagen exacta, usa un digest inmutable. El modo nativo elige la identidad en este orden: `user` explícito en la receta, `ai.a13n.environment.user` y `USER` de la imagen. La imagen estándar del sandbox usa UID/GID 1000.

Las imágenes nativas personalizadas requieren Linux, Python 3.10 o posterior, el shell configurado y permisos de escritura en `/workspace` y `/tmp/a13n`. Las consultas que respetan las exclusiones de Git requieren Git. `init_script` se ejecuta en contenedores nuevos. Si falla la inicialización, no se repite automáticamente. El tiempo de espera de sus solicitudes auxiliares es independiente de la duración de los comandos de shell ordinarios. Pon las variables comunes en `environment` y guarda los secretos fuera de la receta. `memory_gb` usa GB decimales y `cpus` mide núcleos. `disable_network=true` elige la red `none` de Docker. Al destruir el contenedor se conservan los datos externos de montajes enlazados.

Para EIP por HTTP, configura `envd_http` en la conexión con un host alcanzable desde el worker y una dirección de escucha. Service conserva el punto de entrada de la imagen y publica el puerto 8888 del contenedor en un puerto del host asignado por Docker. Usa una imagen Envd compatible y deja habilitada la red. Como la imagen controla las identidades de ejecución, esta vía rechaza las modificaciones de `user` en la receta. Añade `desktop: true` para comprobar que el escritorio se puede observar y está listo para recibir entradas. HTTP sin cifrar requiere bucle local o un enlace privado explícitamente confiable. Para ver los pasos en Console, sigue [Crear un escritorio Docker](../a13n-service/computer-use.md#create-a-docker-desktop).

Para Envd sin escritorio, selecciona una etiqueta oficial `-slim` compatible con el despliegue y usa `execution="envd_http"` con `desktop=false`. El arranque de gestión y la lectura de credenciales solo dependen de un shell POSIX y utilidades básicas. Las operaciones de archivos de Docker nativo requieren, además, Python en el contenedor.

Para usar una base propia, construye una imagen envolvente explícitamente compatible. Instala un binario de Envd compatible y el `a13n-sandbox-entrypoint` común, aprovisiona su usuario de sesión y un espacio de trabajo con escritura, y selecciona el envoltorio y el comando del daemon en el Dockerfile. Service inicia la imagen como root con su punto de entrada y su comando declarados, por lo que Envd debe estar preinstalado. Haz coincidir la arquitectura y los requisitos de espacio de usuario (por ejemplo, un binario glibc con un espacio de usuario glibc). Las imágenes de escritorio también proporcionan su lanzador y sus dependencias.

Un host que integra Harness puede prestar su propio cliente de Engine:

```python
import docker
from a13n_harness.providers.environment.docker.runtime import DockerProviderRuntime, DockerSDKEngine

engine = DockerSDKEngine(docker.from_env())
runtime = DockerProviderRuntime(engine=engine)
# Construct and use Environment instances with this runtime, then:
# await engine.close()
```

Mantén abierto el cliente de Engine prestado hasta que terminen sus usuarios; ciérralo al apagar el host. La autenticación del registro, los asistentes de credenciales, las réplicas de registros y los proxies usan la configuración del cliente Docker.

La ejecución nativa sustituye el punto de entrada de la imagen, habilita el proceso init de Docker y mantiene vivo el contenedor entre ejecuciones. Las rutas relativas de herramientas parten de `/workspace`. Las absolutas apuntan al contenedor y Harness añade el prefijo de montaje agregado. Al cerrar una ejecución se liberan las observaciones locales y se conservan el contenedor y los procesos en segundo plano. Al volver a entrar se usa el contenedor guardado; si se confirma que falta, la gestión debe decidir explícitamente cómo proceder. Si falla una comprobación de estado por un problema de red transitorio, repite la consulta antes de asumir que se destruyó el destino.

Docker nativo ofrece archivos, shell, control de procesos y observación de salida. Los puertos y Computer Use requieren `envd_http`. Cambiar una receta nativa existente no instala un daemon. Con EIP por HTTP, el cierre de sesión conserva el escritorio, mientras que detener e iniciar conserva los archivos y recrea el estado gráfico. Consulta el [contrato de la imagen de escritorio gestionada](../a13n-envd/sandbox.md#managed-docker-desktop-in-service) para arranque y permisos.

## Proveedores en la nube

Consulta [Configuración y límites de proveedores en la nube](cloud-providers.md#cloud-providers).

### Reconexión y ciclo de vida

Consulta [Configuración y límites de proveedores en la nube](cloud-providers.md#reconnection-and-lifecycle).

### Entorno de ejecución E2B

Consulta [Configuración y límites de proveedores en la nube](cloud-providers.md#e2b-runtime).

### Preparación del escritorio E2B

Consulta [Configuración y límites de proveedores en la nube](cloud-providers.md#e2b-desktop-preparation).

### Daytona

Consulta [Configuración y límites de proveedores en la nube](cloud-providers.md#daytona).

### Modal

Consulta [Configuración y límites de proveedores en la nube](cloud-providers.md#modal).

### Vercel Sandbox

Consulta [Configuración y límites de proveedores en la nube](cloud-providers.md#vercel-sandbox).

### Fly.io Sprites

Consulta [Configuración y límites de proveedores en la nube](cloud-providers.md#flyio-sprites).

### boxd

Consulta [Configuración y límites de proveedores en la nube](cloud-providers.md#boxd).

### kosa8

Consulta [Configuración y límites de proveedores en la nube](cloud-providers.md#kosa8).

### Configuración en una aplicación

Consulta [Configuración y límites de proveedores en la nube](cloud-providers.md#embedded-configuration).

### Validación en la nube

Consulta [Configuración y límites de proveedores en la nube](cloud-providers.md#cloud-validation).

## Catálogo de proveedores y plugins

Sigue [Catálogo de proveedores y plugins](provider-plugins.md#provider-catalog-and-plugins) para seleccionar o publicar un plugin de confianza.
