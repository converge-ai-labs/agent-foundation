---
title: Configura el aprovisionamiento de espacios de trabajo
description: Aprovisiona automáticamente plantillas predeterminadas de sandbox de Docker o Kubernetes y recursos preconfigurados cada vez que se crea un espacio de trabajo en Service.
---

Sigue esta guía de despliegue para crear recursos de ejecución predeterminados de tipo Local o Docker en los espacios de trabajo. El aprovisionamiento automático solo se ejecuta en el rol all; en los despliegues que separan el plano de control y los workers, configura los recursos de forma explícita. Configura el acceso a Docker Engine antes de habilitar el aprovisionamiento de Docker. Una vez creados los recursos, verifica que puedes iniciar un entorno.

## Aprovisionamiento de espacios de trabajo

La creación automática de proveedores y plantillas de tipo Local o Docker solo se ejecuta en el rol `all`. Ambos están deshabilitados en la configuración genérica. El despliegue de Compose incluido, que monta el socket de Docker, habilita Docker y deja Local deshabilitado. En los despliegues que separan el plano de control y los workers, configura los recursos de ejecución de forma explícita.

Para inicializar Docker, dale al proceso de Service acceso al Docker Engine que quieras usar mediante `environments.docker_host` o las variables de entorno de Docker. Instalar solo la CLI no da acceso al motor. Después, habilita el aprovisionamiento:

```toml
[provisioning.docker]
enabled = true
```

La plantilla predeterminada usa la imagen de sandbox revisada por Service y `pull_policy = "if_missing"`. Al crear el espacio de trabajo, el aprovisionamiento registra el proveedor predeterminado y los metadatos de la plantilla. Las imágenes se descargan y los contenedores se inician al lanzar una instancia de entorno. La imagen se descarga cuando una instancia la necesita. Los cambios posteriores en la configuración no sobrescriben las plantillas existentes: edítalas en Console o mediante la API. Las instancias existentes conservan su imagen.

Para usar una imagen compilada en una copia local del repositorio:

1. Ejecuta `make image-sandbox` desde la raíz del repositorio.
2. Guarda esta configuración adicional en un archivo `compose.local.yaml` en esa misma raíz:

```yaml
services:
  service:
    environment:
      A13N_PROVISIONING__DOCKER: '{"enabled":true,"image":"a13n-sandbox:local","pull_policy":"never"}'
```

3. Inicia el despliegue con ambos archivos:

```sh
docker compose -f deploy/docker/compose/a13n-service.yaml -f compose.local.yaml up -d --wait
```

Si despliegas directamente con TOML, agrega los mismos campos `image` y `pull_policy` en `[provisioning.docker]`. Usa `if_missing` para las imágenes de un registro. La configuración mediante variables de entorno sustituye el objeto JSON completo; el antiguo atajo `A13N_DOCKER_ENVIRONMENT_IMAGE` ya no se lee.

Habilita Local únicamente en despliegues de desarrollo e indica una ruta raíz absoluta:

```toml
[provisioning.local]
enabled = true
root = "/srv/a13n/environments"
```

Local ejecuta tareas directamente en el host del worker, sin aislamiento. Al deshabilitarlo, se conservan los directorios y los recursos, pero Local deja de estar disponible para futuras ejecuciones. Si deshabilitas el aprovisionamiento de Docker, puedes seguir usando los proveedores de Docker configurados manualmente. Consulta [Aprovisionamiento de espacios de trabajo](environments.md#workspace-provisioning) para saber cómo funcionan los reintentos y quién es propietario de los recursos.
