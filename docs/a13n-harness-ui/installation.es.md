---
title: Instalación y actualizaciones
description: Instala Harness UI con uv tool install para usar la TUI en la terminal y la WebUI en el navegador. Comprueba la instalación y aprende a actualizarla.
---

El paquete publicado incluye la interfaz de terminal y los recursos ya compilados de la WebUI. Instala [uv](https://docs.astral.sh/uv/getting-started/installation/) antes de continuar.

## Instalar Harness UI

1. Instala Harness UI en un entorno propio de herramientas:

   ```console
   uv tool install a13n-harness-ui
   ```

2. Comprueba que tu shell encuentra el comando:

   ```console
   a13n-harness-ui --help
   ```

   Deberías ver la sintaxis y los subcomandos. Si el shell indica que el comando no existe, ejecuta `uv tool update-shell`, reinicia el shell y vuelve a intentarlo.

3. Abre el directorio donde quieres que trabaje el Agente e inicia Harness UI:

   ```console
   cd your-repository
   a13n-harness-ui
   ```

   Sustituye `your-repository` por tu directorio. La primera vez, sigue la guía [Configura tu primer Agente](setup.md). Al final, envía un mensaje de prueba para comprobar la conexión con el modelo por separado de las herramientas de archivos y shell.

## WebUI

Para usar la misma instalación desde el navegador, ejecuta:

```console
a13n-harness-ui webui
```

Abre el enlace de inicio de sesión que aparece y deja el servidor en primer plano. La WebUI tiene su propia configuración guiada. De forma predeterminada, comparte los archivos y la terminal del equipo anfitrión. Para desactivar ese acceso, inicia con `a13n-harness-ui webui --no-share-computer`. Consulta [WebUI](webui.md) antes de compartir el acceso con otras personas.

### Requisitos de Browser Use

El navegador opcional se ejecuta en el equipo anfitrión de la WebUI (Linux o macOS), por separado del cliente de la WebUI. Requiere un navegador compatible y permisos de pantalla o de escritorio según la plataforma. Sigue la [configuración del navegador del anfitrión](host-browser.md#first-time-setup) para instalarlo y probar la primera navegación. `--no-share-computer` también desactiva este navegador, además de los archivos y la terminal del anfitrión.

## Actualizar

Actualiza juntas todas las instalaciones que compartan un directorio raíz de datos:

1. Detén sus procesos de TUI y WebUI.

2. Si instalaste con uv tool, ejecuta:

   ```console
   a13n-harness-ui update
   ```

   El comando requiere `uv` en `PATH` y no pide otra confirmación. En Windows, abre una ventana de actualización y termina para que se pueda sustituir el ejecutable. Espera a que esa ventana confirme el éxito y pulsa Enter para cerrarla. En macOS y Linux, espera a que termine el comando.

   En Linux, si el directorio de herramientas de uv está en ZFS, el comando usa `UV_LINK_MODE=copy` por defecto para evitar errores de clonación de archivos. Configura `UV_LINK_MODE` para cambiar ese valor.

   Los scripts que necesiten el código de salida del instalador deben ejecutar `uv tool upgrade a13n-harness-ui` directamente. Para actualizar así en ZFS, consulta la [solución de problemas de actualización](automation-and-troubleshooting.md#update-harness-ui-and-the-envd-runtime). En Windows, el código cero solo confirma que la actualización se inició en otra ventana. Si instalaste por otro medio, usa el gestor de paquetes original.

3. Una vez actualizadas todas las instalaciones que comparten datos, reinicia las aplicaciones y recarga las páginas abiertas de la WebUI.

Actualiza todas las instalaciones que comparten el directorio raíz de datos antes de arrancar la nueva versión. Los puntos de control actuales usan el códec de carga útil `2`; las versiones que solo admiten el códec `1` no pueden leer los nuevos puntos de control. Consulta las notas de versión cuando cambie el formato, antes de combinar versiones o al volver a una versión anterior. Conserva una copia de seguridad previa a cualquier cambio de formato incompatible.

Harness UI muestra las versiones disponibles en la terminal y en **Settings → Diagnostics → About** en la WebUI. Para omitir la comprobación una vez, usa `--no-update-check`; para desactivarla en futuros inicios, configura `process.update_check: false` en el YAML raíz. Consulta [actualizaciones y registros](automation-and-troubleshooting.md#logs-updates-and-exit).

### Compatibilidad de dependencias

Deja que el gestor de paquetes actualice Harness UI y resuelva las versiones compatibles de Harness, Stream Protocol, Envd Client y la biblioteca de registros. Si falla la resolución, revisa las versiones que hayas fijado en tu entorno y amplía sus rangos.

### Entorno de ejecución de Sandbox

Full Control funciona sin descargar Envd. Cuando hace falta, incluso después de una actualización, Sandbox obtiene la versión del daemon que corresponde a la versión instalada de `a13n-envd-client`. Cuando trabajes desde el código fuente con la versión `0.0.0`, proporciona explícitamente un ejecutable `a13n-envd` validado. Consulta la [instalación de Envd](../a13n-envd/installation.md).

## Ejecutar desde el código fuente

Usa este método para desarrollar Harness UI o reproducir la documentación a partir de `main`. Instala primero los requisitos de desarrollo de [CONTRIBUTING.md](https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md) y luego ejecuta:

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
make a13n-harness-ui
```

El objetivo de Make sincroniza las dependencias fijadas, vuelve a generar la [habilidad de configuración incluida](skills-and-content-plugins.md#built-in-configuration-skill) e inicia la aplicación sin comprobar si hay actualizaciones. Vuelve a ejecutarlo al cambiar de rama. Para regenerar solo la habilidad después de editar la documentación, ejecuta `make a13n-harness-ui-skills`.

Esta documentación sigue la rama `main`. Si la versión publicada difiere, consulta su documentación y sus metadatos para saber qué ajustes admite.

## Siguiente paso

[Configura tu primer Agente](setup.md), conecta tu cuenta del proveedor del modelo y comprueba que responde.
