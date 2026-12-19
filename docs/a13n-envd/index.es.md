---
title: Envd
sidebarTitle: Panorama general
description: Daemon de ejecución nativa escrito en Rust que implementa Environment Interaction Protocol (EIP) y ofrece aislamiento mediante el sandbox del sistema operativo, filtrado del tráfico saliente, Computer Use y telemetría.
---

Envd opera con archivos y ejecuta comandos en un equipo local, un equipo remoto o un sandbox. También puede aplicar políticas de aislamiento y de tráfico saliente, controlar un escritorio compartido y recopilar métricas del dispositivo. Los clientes usan **Environment Interaction Protocol (EIP)** por stdio, HTTP(S) o una conexión WebSocket inversa saliente.

Para conectar un agente, usa los [proveedores de entornos de Harness](../environments/index.md). Si tu aplicación llama a EIP directamente, usa el [cliente de Python](python-client.md). El anfitrión define los permisos y los límites del despliegue; Envd aplica la política de ejecución seleccionada. Los proveedores de entornos gestionan los recursos de cada proveedor de infraestructura y preparan la conexión.

## Por dónde empezar

| Si necesitas…                                                   | Consulta…                                                                              |
| --------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| Usar Harness UI                                                 | [Permisos de ejecución de Harness UI](../a13n-harness-ui/environments-and-projects.md) |
| Probar un entorno EIP local sin modelo                          | [Ejemplo de Envd local](#try-local-envd)                                               |
| Instalar un ejecutable nativo compatible                        | [Instalación](installation.md)                                                         |
| Ejecutar un contenedor de desarrollo de agentes                 | [Imagen de sandbox](sandbox.md)                                                        |
| Operar tu propio daemon o transporte EIP                        | [Configuración y transportes](configuration.md)                                        |
| Ver y controlar un escritorio compartido                        | [Computer Use (control de escritorio)](computer-use.md)                                |
| Restringir los destinos de los comandos e inyectar credenciales | [Tráfico saliente de la sesión](egress.md)                                             |
| Diagnosticar problemas de acceso o métodos no disponibles       | [Límites de ejecución y resolución de problemas](isolation.md)                         |
| Conectarte a través de un proveedor de entornos                 | [Envd remoto](../environments/remote-envd.md)                                          |
| Implementar un cliente EIP o un proveedor                       | [Cliente EIP de Python](python-client.md)                                              |
| Gestionar sesiones, salidas conservadas y resultados inciertos  | [Sesiones y salidas](operations.md)                                                    |

Para consultar las muestras de uso de recursos del dispositivo, su vigencia y la exportación a Prometheus o mediante OTLP, consulta [Monitoreo y métricas](monitoring.md).

## Qué ofrece Envd

Consulta los métodos que anuncia la sesión para saber qué operaciones permite la plataforma con la configuración efectiva:

- Leer, escribir, buscar y transferir archivos.
- Ejecutar comandos, enviar datos de entrada, recopilar la salida y detener procesos.
- Inspeccionar puertos y esperar a que se abran.
- Observar y controlar un [escritorio compartido](computer-use.md) cuando esté habilitado.
- Inspeccionar los resultados y errores de las operaciones o cancelar tareas.

```mermaid
flowchart TB
    Host["Anfitrión o proveedor de entornos"] --> Client["Cliente EIP"]
    Client --> Carrier["stdio / HTTP / WebSocket inverso"]
    Carrier --> Daemon["Una generación del dispositivo"]
    Daemon --> SessionA["Sesión A: directorio de trabajo fijo"]
    Daemon --> SessionB["Sesión B: directorio de trabajo fijo"]
    SessionA --> Files["Sistema de archivos del dispositivo"]
    SessionB --> Files

    class Host app
    class Client,Daemon a13n
    class Files store
```

Un daemon presta servicio a un dispositivo con varias sesiones. Cada sesión tiene un directorio de trabajo fijo y gestiona sus propias operaciones, procesos, salidas, transferencias y evidencias de ejecución. Las sesiones comparten el sistema de archivos del dispositivo; el directorio de trabajo por sí solo no limita el acceso a los archivos. Si dos cargas de trabajo no confían entre sí, el anfitrión debe ejecutarlas en ámbitos de aislamiento separados.

## Probar Envd local

Ejecuta el [ejemplo de proveedor de entornos](../environments/examples.md#local-envd) del repositorio para escribir y leer un archivo en un dispositivo Envd privado. Necesitas Rust y `uv` con Python 3.13. El ejemplo no requiere un modelo ni una cuenta en la nube.

1. Desde la raíz del repositorio, compila Envd en la misma copia del repositorio que contiene el cliente de Python.
2. Entra en el directorio del proyecto de ejemplo e instala las versiones de las dependencias fijadas en el archivo de bloqueo.
3. Ejecuta el ejemplo de Envd local con el binario que compilaste.

```bash
cargo build --locked --package a13n-envd
cd examples/environment-provider
uv sync --locked
uv run environment-provider-example local_envd \
  --executable ../../target/debug/a13n-envd
```

El ejemplo inicia un daemon privado por stdio y abre una sesión. Escribe y lee `provider-example.txt` y luego indica si el espacio de trabajo se conservó al cerrar la ejecución. `LocalEnvdProviderRuntime` cierra el daemon al terminar el ejemplo.

Para hacer lo mismo con un agente, devuelve un conector de Envd local desde un `EnvironmentSource` y habilita `DynamicEnvironmentCapability`. Sigue la guía de [integración con Harness](../a13n-harness/environments.md). Configura la identidad, los permisos del sandbox, el tráfico saliente, las rutas raíz de los ejecutables, los perfiles de shell y los límites en `LocalEnvdLaunchConfiguration`. Consulta [Límites de ejecución](isolation.md) y [Referencias a credenciales de sesión](../environments/remote-envd.md#session-egress-and-credential-references).

## Ciclo de vida y responsabilidades

El anfitrión puede reutilizar un mismo `LocalEnvdProviderRuntime` en varias ejecuciones. Cada ejecución abre su propia sesión y comprueba el directorio de trabajo, la disponibilidad de los métodos requeridos y si el entorno está listo. La detección del dispositivo no abre ninguna sesión. Si el dispositivo compartido funciona correctamente, cerrar o cancelar una ejecución deja el dispositivo disponible para las demás. El propietario del runtime se encarga de cerrar el dispositivo. Consulta [Ciclo de vida del daemon](configuration.md#lifecycle-and-ownership).

## Temas de referencia

| Tema                                                                                           | Guía                                                                                             |
| ---------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| <span id="build-the-matching-binary"></span>Compilar el binario de la versión correspondiente  | [Compilar el binario de la versión correspondiente](installation.md#build-the-matching-binary)   |
| <span id="install-a-published-binary"></span>Instalar un binario publicado                     | [Instalar un binario publicado](installation.md#install-a-published-binary)                      |
| <span id="isolation-behavior"></span>Comportamiento del aislamiento                            | [Comportamiento del aislamiento](isolation.md#isolation-behavior)                                |
| <span id="minimal-standalone-configuration"></span>Configuración mínima para uso independiente | [Configuración mínima para uso independiente](configuration.md#minimal-standalone-configuration) |
| <span id="enable-commands"></span>Habilitar comandos                                           | [Habilitar comandos](configuration.md#enable-commands)                                           |
| <span id="carrier-profiles"></span>Perfiles de transporte                                      | [Perfiles de transporte](configuration.md#carrier-profiles)                                      |
| <span id="validate-from-this-repository"></span>Validar desde este repositorio                 | [Validar desde este repositorio](isolation.md#validate-from-this-repository)                     |
| <span id="troubleshooting"></span>Resolución de problemas                                      | [Resolución de problemas](isolation.md#troubleshooting)                                          |
| <span id="references"></span>Referencias                                                       | [Referencias](isolation.md#references)                                                           |
