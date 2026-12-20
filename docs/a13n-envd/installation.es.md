---
title: Instalar Envd
sidebarTitle: Instalación
description: Descarga binarios verificados de a13n-envd, elige entre las variantes estándar, ligera, de escritorio y de VM, o compila desde el código fuente con Cargo.
---

Instala `a13n-envd` en cada equipo que vaya a ejecutar operaciones de archivos, comandos o escritorio. Harness UI descarga automáticamente el binario correspondiente para el modo Sandbox local. Usa esta guía para registrar un equipo como dispositivo remoto o administrar `a13n-envd` directamente.

## Elegir una variante del binario

Para cada uno de los seis destinos de Linux, macOS y Windows se publican las variantes `slim` y `default`; Linux cuenta además con `vm`. Todas usan el mismo esquema EIP. Ejecuta `a13n-envd --build-variant` para identificar el binario instalado:

| Variante     | Capacidades incluidas                                                                                                                                              | Sufijo del archivo |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------ |
| `slim`       | Archivos, shell y procesos, transferencias, aislamiento nativo y control de tráfico saliente, transportes y TLS, monitoreo y exportación, registro y actualización | `-slim`            |
| `default`    | `slim` más capturas del escritorio nativo, entrada, portapapeles y accesibilidad                                                                                   | Ninguno            |
| `vm` (Linux) | `default` más backends de microVM integrados                                                                                                                       | `-vm`              |

Los instaladores usan `default` por defecto. Pasa `--variant slim` (`A13N_ENVD_VARIANT=slim`) para servidores sin escritorio o `--variant vm` (`A13N_ENVD_VARIANT=vm`) en Linux si vas a usar aislamiento con microVM.

## Compilar el binario correspondiente

Si desarrollas desde el código fuente, compila `a13n-envd` y `a13n-envd-client` desde la misma copia del repositorio para que coincidan sus versiones:

```bash
cargo build --locked --package a13n-envd
export A13N_ENVD_EXECUTABLE="$PWD/target/debug/a13n-envd"
```

Usa `--no-default-features` para obtener `slim`. Para `vm` en Linux, usa `BOXLITE_DEPS_STUB=2 BOXLITE_EMBED_RUNTIME=1 cargo build --locked --package a13n-envd --features vm` con un compilador de C y `protoc >= 3.12`.

## Conectar este equipo desde Console

Registra tu equipo en un espacio de trabajo de Service desde **Console → Environments → Instances → Connect my computer**:

- **Aplicación de inicio para macOS (código fuente):** Compila el binario como se indica arriba y ejecuta `make envd-app-install` (o `ENVD_APP_ARGS=--replace` al actualizar) para instalar `~/Applications/A13N Envd.app`. Haz clic en **Connect my computer**, elige en la aplicación un directorio de trabajo y, si lo necesitas, acceso al escritorio. Introduce en Console el código de vinculación de seis dígitos. Si habilitas el control de escritorio, concede los permisos de grabación de pantalla y accesibilidad de macOS.
- **Vinculación desde la terminal (Linux, Windows o macOS sin la aplicación):** Elige **Connect from a terminal** en Console y ejecuta el comando copiado `a13n-envd connect-service --pairing-id ...` en un plazo de 10 minutos (`A13N_ENVD_FULL_CONTROL=1` habilita un shell sin restricciones; `--computer-use true` habilita el control de escritorio). Puedes volver a conectar un perfil guardado con `a13n-envd connect-service <saved-host-name>`.

## Instalar un binario publicado

Usa la versión nativa de `a13n-envd` que corresponde a tu instalación de [`a13n-envd-client`](python-client.md#install) en Python (`1.2.3rc1` corresponde a `1.2.3-rc.1`). Ambos instaladores verifican `SHA256SUMS` antes de extraer el binario de forma atómica.

### Linux y macOS

```bash
curl -fsSLo install-a13n-envd.sh \
  https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/scripts/install-a13n-envd.sh
ENVD_VERSION="$(python -c 'from importlib.metadata import version; import re; print(re.sub(r"rc([0-9]+)$", r"-rc.\1", version("a13n-envd-client")))')"
sh install-a13n-envd.sh --version "$ENVD_VERSION" --install-dir "$HOME/.local/bin"
"$HOME/.local/bin/a13n-envd" --version
```

### Windows (PowerShell)

```powershell
Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/scripts/install-a13n-envd.ps1' -OutFile install-a13n-envd.ps1
$envdVersion = python -c "from importlib.metadata import version; import re; print(re.sub(r'rc([0-9]+)$', r'-rc.\1', version('a13n-envd-client')))"
& .\install-a13n-envd.ps1 --version $envdVersion --install-dir "$env:LOCALAPPDATA\A13N\bin"
& "$env:LOCALAPPDATA\A13N\bin\a13n-envd.exe" --version
```

| Opción del instalador                | Variable de entorno             | Comportamiento                                                                                    |
| ------------------------------------ | ------------------------------- | ------------------------------------------------------------------------------------------------- |
| `--version X.Y.Z`                    | `A13N_ENVD_VERSION`             | Versión nativa exacta; omítela para instalar la versión indicada como estable más reciente        |
| `--install-dir PATH`                 | `A13N_ENVD_INSTALL_DIR`         | Directorio de destino (`~/.local/bin`, `/usr/local/bin` para root o `%LOCALAPPDATA%\A13N\bin`)    |
| `--variant default\|slim\|vm`        | `A13N_ENVD_VARIANT`             | Variante del archivo (`default` si no se especifica otra)                                         |
| `--add-to-path` / `--no-add-to-path` | `A13N_ENVD_ADD_TO_PATH=1` / `0` | Añade el directorio de instalación al `PATH` del shell o perfil del usuario actual si se solicita |

## Actualizar una instalación existente

Detén primero los procesos de `a13n-envd` que usen ese binario para evitar que se mezclen versiones al iniciar los workers. Luego ejecuta el actualizador incorporado:

```console
a13n-envd update --check
a13n-envd update
# Pin a specific client-matched version, reinstall, or switch flavors:
a13n-envd update --version 0.12.1
a13n-envd update --version 0.12.1 --variant slim
```

Tras actualizar en macOS, si vuelven a aparecer las solicitudes de grabación de pantalla o accesibilidad, sigue [Restaurar permisos de macOS](computer-use.md#restore-macos-permissions-after-an-upgrade). Para cargas de trabajo en contenedores, consulta [Imagen de sandbox](sandbox.md) (`<version>`, `<version>-vm`, `<version>-slim-vm`, `<version>-desktop-vm`), [Configuración del daemon](configuration.md) y [Límites de ejecución](isolation.md).
