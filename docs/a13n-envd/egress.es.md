---
title: Tráfico saliente de la sesión
description: Limita por sesión los dominios a los que puede conectarse Envd e inyecta credenciales HTTPS rotables mediante el proxy egress local sin exponer los secretos.
---

Con el control de tráfico saliente, una sesión de Linux puede conectarse a destinos autorizados y los comandos solo reciben valores centinela opacos. El proxy de Envd, que se ejecuta fuera del worker, comprueba los destinos, inyecta los secretos reales en los encabezados de las solicitudes HTTPS permitidas en el puerto `443` y oculta las coincidencias exactas con los secretos en las respuestas.

Habilita el control de tráfico saliente en el daemon (`A13N_ENVD_EGRESS_MODE=controlled`, `--egress-mode controlled` o la configuración JSON). Usa un entorno Linux 6.1.2 o posterior con permisos de root sobre los espacios de nombres, `seccomp`, `pidfds`, `/usr/bin/unshare`, `/usr/sbin/ip`, `/usr/sbin/nft` y `/usr/bin/ldd`, ya incluidos en la [imagen de sandbox](sandbox.md):

```json
{
  "full_control": true,
  "default_working_directory": "/workspace",
  "egress": {"mode": "controlled"}
}
```

## Abrir una sesión con tráfico saliente controlado e inyectar credenciales

Pasa `egress_mode: "controlled"` y una política `egress` explícita en `session.open`:

```json
{
  "expected_device_id": "device-example",
  "expected_generation": 123,
  "required_methods": [],
  "configuration": {
    "working_directory": "/workspace",
    "egress_mode": "controlled",
    "egress": {
      "destinations": {"mode": "allowlist", "hosts": ["api.github.com"]},
      "secrets": [
        {
          "env": "GH_TOKEN",
          "value": "<real token supplied by the trusted caller>",
          "inject_hosts": ["api.github.com"]
        }
      ]
    }
  }
}
```

Los comandos reciben un valor centinela en `$GH_TOKEN` (`{"env": "GH_TOKEN", "sentinel": "a13n_...", "inject_hosts": ["api.github.com"]}`). El kernel enruta todo el tráfico a través del proxy, así que no hace falta configurar variables `HTTP_PROXY`:

```bash
curl https://api.github.com/user -H "Authorization: Bearer $GH_TOKEN"
# Under sudo, preserve Session CA bundle variables if needed:
sudo --preserve-env=SSL_CERT_FILE,CURL_CA_BUNDLE curl https://api.github.com/
```

```mermaid
flowchart TB
    Caller["Cliente de confianza"] -->|"session.open con los valores de los secretos"| Envd["Envd"]
    subgraph Session["Sesión con tráfico saliente controlado"]
        Command["Comando: GH_TOKEN contiene el centinela"]
    end
    Envd --> Command
    Command -->|"El kernel enruta todo el tráfico"| Broker["Proxy de Envd"]
    Broker -->|"Destino permitido: secreto real en el encabezado HTTPS"| Upstream["api.github.com"]
    Broker -->|"Dirección fuera de la lista o no pública"| Refused["Conexión rechazada"]
```

Envd configura `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE` y `NODE_EXTRA_CA_CERTS` para que apunten al conjunto de certificados de CA del sistema y de la sesión. El proxy admite HTTP/1.1 en las conexiones HTTPS que intercepta (`443`). En el puerto `80`, rechaza los encabezados que contienen un centinela y no inyecta secretos.

## Políticas de destino y rotación en caliente

| Política `destinations`                              | Comportamiento del tráfico saliente                                                                                                                                                      |
| ---------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `{"mode": "public"}`                                 | Permite nombres de host DNS públicos. `inject_hosts` sigue limitando los destinos en los que se inyectan secretos.                                                                       |
| `{"mode": "allowlist", "hosts": []}`                 | Bloquea todo acceso a redes externas.                                                                                                                                                    |
| `{"mode": "allowlist", "hosts": ["api.github.com"]}` | Solo permite los nombres de host DNS o las IP públicas que figuran tal cual en la lista. No admite comodines y siempre bloquea las IP privadas, de loopback y de servicios de metadatos. |

Usa `egress.update` para rotar secretos o cambiar los destinos permitidos de forma atómica sin reiniciar la sesión. La rotación conserva el valor centinela, de modo que los procesos en curso usan la nueva credencial en su siguiente solicitud HTTPS:

```json
{
  "jsonrpc": "2.0",
  "id": 7,
  "eip_session": "session-example",
  "method": "egress.update",
  "params": {
    "expected_revision": 1,
    "destinations": {"mode": "allowlist", "hosts": ["api.github.com", "example.com"]},
    "set_secrets": [
      {"env": "GH_TOKEN", "value": "<replacement token>", "inject_hosts": ["api.github.com"]}
    ],
    "remove_secrets": []
  }
}
```

## Archivos, sockets y duración de la sesión

Los comandos y las operaciones con archivos comparten un worker dedicado. Antes de clonarlo, Envd oculta la configuración del daemon, las credenciales de transporte y el estado del proxy. Tanto `sandbox.mode: disabled` (con `sudo` nativo) como `sandbox.mode: restricted` bloquean la evasión del aislamiento por espacios de nombres o montajes, los sockets de paquetes sin procesar, las capacidades de administración de red y las vías de evasión mediante `io_uring`. Usa el control de tráfico saliente en sandboxes desechables sin daemons privilegiados ajenos ni sockets de Docker o de proxy montados. Al cerrar o caducar la sesión, Envd interrumpe la conexión de red del worker y borra los secretos de la memoria.

## Verificar una imagen de sandbox

Valida las imágenes de sandbox de Linux personalizadas en un contenedor desechable con las pruebas de integración de EIP del repositorio. Consulta [Validaciones anteriores en la nube](egress-validation.md) para ver el historial de pruebas con distintos proveedores:

```bash
python3 crates/a13n-envd/tests/egress_linux.py /path/to/a13n-envd
python3 crates/a13n-envd/tests/execution_linux.py /path/to/a13n-envd --controlled
```
