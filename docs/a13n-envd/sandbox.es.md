---
title: Imagen de sandbox
description: Ejecuta las imágenes oficiales de a13n-envd (estándar, ligera, de escritorio y de VM) con volúmenes de trabajo persistentes y ejecución sin privilegios de root.
---

`ghcr.io/converge-ai-labs/a13n-sandbox` distribuye `a13n-envd` en tres variantes de contenedor (`X.Y.Z` / `latest`, `-slim` y `-desktop`; `dev*` para compilaciones de main):

| Variante   | Contenido                                                                                                 | Uso típico                                                                  |
| ---------- | --------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| `standard` | Envd, Python 3.13, uv, Node 24, pnpm, Git, herramientas de C/C++, Chromium, `agent-browser` y habilidades | Sandbox por defecto para programación y navegación (`sandbox` 1000:1000)    |
| `desktop`  | Herramientas de la variante estándar más Xvfb y Openbox bajo supervisión                                  | Computer Use con interfaz gráfica (`execution="envd_http"`, `desktop=true`) |
| `slim`     | Envd, shell y utilidades mínimas, certificados de CA y tini (sin Python, Node, sudo ni navegador)         | Daemon ligero para archivos y comandos, o imagen base propia                |

Compila y ejecuta las comprobaciones básicas desde la raíz del repositorio con `make image-sandbox` (`-slim`, `-desktop`) y `make image-check-sandbox`.

## Ejecutar en modo independiente o con Harness UI

- **Stdio administrado por el host (conserva `-i` y omite `-t`):**

```bash
docker volume create agent-workspace
docker run --rm -i \
  --mount type=volume,source=agent-workspace,target=/workspace \
  ghcr.io/converge-ai-labs/a13n-sandbox:latest
```

- **Conexión saliente a Harness UI:**

```bash
docker volume create agent-envd-state
docker volume create agent-workspace
docker run --rm --name agent-sandbox \
  --mount type=volume,source=agent-envd-state,target=/var/lib/a13n-envd \
  --mount type=volume,source=agent-workspace,target=/workspace \
  ghcr.io/converge-ai-labs/a13n-sandbox:latest \
  a13n-envd connect https://host.example.com --host work
```

Consulta [Conectar con Harness UI](configuration.md#connect-to-harness-ui) para la vinculación o [registra un destino HTTP externo](../environments/remote-envd.md#connect-to-the-service) para Service.

## Escritorio Docker gestionado en Service

Compila `a13n-sandbox:local-desktop` o usa una etiqueta `-desktop` publicada con `execution="envd_http"` y `desktop=true` (consulta [Computer Use en Service](../a13n-service/computer-use.md#create-a-docker-desktop)).

- La imagen guarda un token Bearer privado en `/var/lib/a13n-envd/http-token` (`0600`) y supervisa Xvfb, Openbox y Envd en el puerto `8888` del contenedor.
- Para que una persona pueda asumir el control en directo (`desktop_assistance: true`), configura un `desktop_viewer_url` accesible desde el navegador que apunte al puerto `6081` del contenedor. Consulta [Control del escritorio](../a13n-service/computer-use.md#desktop-access-prerequisites).

## Valores predeterminados, habilidades y ajustes

- **Identidad y sudo:** El contenedor arranca como root bajo `tini` y el acceso a archivos y la ejecución de comandos usan la cuenta `sandbox` (`1000:1000`, `/workspace`). Las variantes estándar y de escritorio permiten `sudo` sin contraseña dentro del contenedor. Pasa `-e A13N_ENVD_ALLOW_SUDO=false` para bloquear la elevación de privilegios (`no_new_privs`).
- **Habilidades del espacio de trabajo:** Al arrancar, `a13n-sandbox-init` copia las habilidades incluidas que faltan en `/workspace/.agents/skills`. Para configuraciones del proveedor Docker nativo que sustituyan el punto de entrada, establece `init_script: a13n-sandbox-init`.
- **Tráfico saliente controlado:** Prepara un entorno Linux con el [soporte requerido de espacios de nombres](egress.md), establece `A13N_ENVD_EGRESS_MODE=controlled` y proporciona una política `egress` en `session.open`.
