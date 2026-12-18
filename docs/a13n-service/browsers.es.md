---
title: Navegadores
description: Conecta navegadores Chromium en la nube o en contenedores a los agentes de Service, visualízalos en directo en Console y toma el control para iniciar sesión.
---

Asigna un `browser` a un agente cuando la tarea requiera navegar por sitios web, renderizar contenido con JavaScript, completar formularios, tomar capturas de pantalla o intervenir para iniciar sesión. Los navegadores se gestionan de forma independiente de los [entornos](environments.md).

## Elige un backend de navegador

| Opción                                                                    | Conservar el perfil al detener y reiniciar      | Visor en directo y control manual en Console | Carga y descarga de archivos |
| ------------------------------------------------------------------------- | ----------------------------------------------- | -------------------------------------------- | ---------------------------- |
| **Kubernetes** (`ghcr.io/converge-ai-labs/a13n-browser`)                  | Sí (se conserva el PVC al detener el navegador) | Sí                                           | No                           |
| **Docker** / **Native** (host Linux de Service)                           | Sí                                              | Sí                                           | Sí (`browser_files`)         |
| **Nube** (`browserbase`, `kernel`, `browser_use`, `cloudflare`)           | No (sesión efímera)                             | No                                           | No                           |
| **CDP externo** (endpoint `ws://` o `wss://` del depurador del navegador) | Se gestiona externamente                        | No                                           | No                           |

## Inicio rápido en Console

1. En la revisión del agente, habilita el conjunto de herramientas `browser` y configura sus [permisos de herramientas](agent-configuration.md#tool-permissions).
2. Agrega un proveedor en **Providers → Browser providers** (para la nube, Docker, Kubernetes o Native) y crea un navegador en **Browsers**, o conecta una URL de CDP externo directamente en **Browsers**.
3. Abre el panel **Browser** del hilo, selecciona el navegador, elige el alcance de las pestañas (`thread` para las de este hilo o `global` para las que ya existen o se comparten) y guarda los cambios.
4. Con los navegadores de Kubernetes, Docker o Native, selecciona **Take control** en cualquier momento para iniciar sesión o completar pasos manualmente en el visor en directo. Cuando termines, selecciona **Return control** (**Hand back to agent**).

Si el visor admite cambios de tamaño, toma el control y abre **Display** para ajustar el escritorio al panel, elegir una resolución o cambiar el tamaño del área visible CSS de la página seleccionada. El zoom solo afecta al visor local. Si el tamaño preestablecido supera los límites de Chromium, el visor muestra el tamaño que se alcanzó. Los navegadores Docker que se conservan y que se crearon con imágenes antiguas mantienen un escritorio de tamaño fijo.

## Configura proveedores autohospedados y en la nube

### Kubernetes

[Habilita los navegadores de Kubernetes en Helm](configuration.md#kubernetes-browsers) y crea un proveedor de navegadores de Kubernetes en Console (`cluster: "in-cluster"`, con el espacio de nombres que muestra Helm). Mantén CDP y VNC dentro del clúster sin exponerlos y restringe el tráfico saliente mediante `NetworkPolicy`. Define `width` y `height` en la receta del navegador para elegir el tamaño inicial del escritorio.

### Docker y Native

Configura `service.toml` en un host Linux donde `control` y `worker` compartan el directorio raíz de los navegadores y Docker Engine (usa la red del host si Service se ejecuta en un contenedor):

```toml
[browsers]
root = "/var/lib/a13n/browsers"
docker_host = "unix:///var/run/docker.sock"
```

Crea un proveedor con `POST /api/v1/browser-providers` (`type: "docker"`, `browserbase`, `kernel`, `browser_use` o `cloudflare`, junto con su `config` y `credential.api_key`).

## Reserva, conecta y vincula navegadores mediante la API

1. **Crea un navegador gestionado:** envía `POST /api/v1/browsers` con `{"provider_id": "...", "name": "Ops browser", "recipe": {}}` (o conecta un depurador existente de nivel de navegador con `ws(s)://` mediante `POST /api/v1/browsers/attach` y `{"name": "...", "cdp_url": "...", "headers": {}}`).
2. **Vincula el navegador a un hilo:** para un hilo nuevo, envía un arreglo ordenado `browser_bindings` en `POST /api/v1/threads`. Para un hilo existente, consulta `GET /api/v1/threads/{thread_id}/browsers` y luego envía `PUT` a la misma ruta con el `ETag` recibido en `If-Match`. El primer elemento se usa de forma predeterminada. Sustituye `items` por `[]` para eliminar las vinculaciones.

```json
{
  "items": [
    {
      "browser_id": "browser_0123456789abcdef01234567",
      "tab_access": "thread",
      "preparation": "first_use"
    }
  ]
}
```

El CDP externo conecta una instancia de navegador activa y estable. La URL del endpoint y las cabeceras son secretas. Proporciona la URL completa del WebSocket de nivel de navegador, con su ruta y sus parámetros de consulta, mediante la API de conexión. La misma URL puede corresponder a una instancia distinta. Por ejemplo, la [documentación de conexión de Cloudbrowser](https://cloudbrowser.tv/docs/connections) describe cómo volver a conectarse a la misma URL tras pausar y reanudar el navegador, pero este puede exponer nuevos ID de destinos CDP al reanudarse. Si el propietario externo reemplaza la instancia, registra una nueva identidad de navegador y vuelve a vincularla explícitamente. No restaures la selección de pestañas mediante coincidencias de URL o de título. Al liberar una conexión externa, Service pierde el acceso sin detener el navegador externo.

- **Ciclo de vida (requiere `If-Match`):** `POST /api/v1/browsers/{id}/prepare`, `/stop` (detiene el navegador autohospedado y conserva su perfil) y `/release` (elimina el navegador y el perfil gestionados o desvincula el CDP externo). Configura `stop_after_seconds` / `delete_after_seconds` (autohospedado) o `idle_seconds` (en la nube, `1800` de forma predeterminada).
- **Control manual mediante la API:** `POST /api/v1/browsers/{id}/takeover` → `/viewer` → `/renew` → `/handback` (los límites de la concesión de control se configuran en `[control] browser_control_*` en `service.toml`).
