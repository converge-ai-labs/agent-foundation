---
title: Ejemplos de proveedores integrados
sidebarTitle: Ejemplos integrados
description: Scripts ejecutables de Python para Direct Local, sandboxes de sistema operativo con Local Envd y gestión de contenedores Docker con operaciones de archivos y shell.
---

Ejecuta [`examples/environment-provider`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/environment-provider) para ver quién crea el destino, quién abre una ejecución y qué se conserva al cerrarla. Empieza con Direct Local para escribir y leer un archivo sin conexión. Los demás ejemplos añaden un daemon local, un contenedor Docker gestionado o una conexión remota. Usan Harness para ejecutar y Service para gestionar Docker, sin agente ni credenciales de modelo. Consulta los backends en la nube en [Proveedores en la nube](cloud-providers.md#cloud-providers).

## Instalar

Desde una copia del repositorio con Python 3.13 o posterior y `uv`, instala el proyecto de ejemplo independiente:

```bash
cd examples/environment-provider
uv sync --locked
```

Ejecuta los comandos siguientes desde ese directorio salvo que se indique otra cosa. El proyecto instala `a13n-harness` para la ejecución y `a13n-service` para crear y destruir contenedores Docker. Conserva ambos si copias la aplicación completa. Para ejecutar solamente, basta con Harness.

## Direct Local

Elige un directorio de trabajo para el ejemplo. Se crea el directorio si hace falta y se escribe `provider-example.txt`, reemplazando el archivo si ya existe:

```bash
uv run environment-provider-example direct_local --workspace /absolute/path/to/workspace
```

La salida debe incluir `read: hello from direct_local`, `state: none` y `workspace preserved: True`. Inspecciona `provider-example.txt` en tu espacio de trabajo después de que salga el comando.

El programa crea un conector, abre una ejecución, escribe y lee `/provider-example.txt` y luego cierra la ejecución. El archivo y el directorio siguen bajo el control del host. Direct Local usa la cuenta del host y no proporciona aislamiento a nivel del sistema operativo.

## Local Envd

Instala o compila el ejecutable nativo como se indica en [Operar Envd](../a13n-envd/index.md) y pasa su ruta absoluta:

```bash
uv run environment-provider-example local_envd --executable /absolute/path/to/a13n-envd
```

La salida esperada incluye `read: hello from local_envd` y el espacio de trabajo se conserva. Añade `--workspace /absolute/path/to/workspace` para elegir el directorio. El valor predeterminado es `.environment-provider-example/local-envd-workspace` bajo el directorio actual. Sin `--executable`, se consulta `A13N_ENVD_EXECUTABLE` y después `PATH`.

Observa los dos ciclos de vida anidados de la aplicación: `LocalEnvdProviderRuntime` controla el dispositivo local y cada apertura del conector controla una sesión independiente con directorio de trabajo fijo. Al cerrar la ejecución se libera la sesión. El ejemplo cierra después el runtime del host y conserva el espacio de trabajo.

## Docker

Inicia un daemon Docker al que tu cuenta pueda acceder. Desde la raíz del repositorio, compila la imagen predeterminada del ejemplo y ejecuta el flujo de Docker:

```bash
make image-sandbox
cd examples/environment-provider
uv run environment-provider-example docker
```

La imagen es `a13n-sandbox:local`; usa `--image IMAGE` para elegir otra compatible. Los valores de `first read` y `re-entry read` deben coincidir y a continuación debe aparecer `target destroyed: True`.

Sigue el ciclo de vida en el ejemplo:

1. Crea un contenedor mediante el proveedor de gestión y conserva el estado devuelto.
2. Construye un conector a partir de ese estado. Abre una ejecución para escribir un archivo y otra para leerlo.
3. Cierra cada ejecución sin eliminar el contenedor.
4. Invoca explícitamente `destroy()` en el proveedor de gestión para eliminar el destino.

En un host de producción, publica el estado de gestión antes de abrir la ejecución. Si la asignación falla o se cancela, recupera la referencia observada con `observed_environment_state(error, fallback)` y publícala. La capa de gestión, por separado, guarda el estado, reanuda destinos detenidos y reemplaza los que falten. Consulta [Ciclo de vida](lifecycle.md) para el flujo de publicación a cargo del host.

## Usar con Harness

Después de que el host prepare un conector y construya un ejecutable de Harness, envuelve el conector con la implementación de `PreparedSource` de la [guía de entornos de Harness](../a13n-harness/environments.md#supply-a-source). Este fragmento parte de esos objetos ya creados:

```python
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

Harness abre una ejecución nueva para cada montaje usado y luego la cierra. Añade `DynamicEnvironmentCapability` para proporcionar al modelo herramientas de entorno. Para ver el flujo completo del agente sin conexión, usa el [ejemplo de aplicación de agente](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app).

## Envd por HTTP y WebSocket

Cuando tengas el ejecutable nativo, ejecuta cualquiera de las dos demostraciones de transporte desde el directorio de ejemplo. Ajusta la ruta si el binario se encuentra en otro lugar:

```bash
uv run environment-provider-example remote_envd_demo \
  --transport http --executable ../../target/debug/a13n-envd
uv run environment-provider-example remote_envd_demo \
  --transport websocket --executable ../../target/debug/a13n-envd
```

Cada demostración inicia un daemon temporal propio, escribe y lee a través de sesiones distintas en un solo conector y muestra `independent Sessions: True`. El cierre de la ejecución conserva el daemon. Luego, el código del operador de la demostración lo detiene y elimina el espacio de trabajo temporal.

Para conectarte a un daemon existente o implementar tu propio gestor de WebSocket en el host, continúa con [Envd remoto](remote-envd.md).

## Validar

Usa el comando de Direct Local anterior para la comprobación básica sin conexión. Los ejemplos de Envd y Docker necesitan sus respectivos entornos de ejecución. Si cambias los proyectos de ejemplo independientes, ejecuta `make examples-check-all` desde la raíz del repositorio para verificar estilo, tipos, pruebas y compilaciones.
