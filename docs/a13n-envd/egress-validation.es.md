---
title: Validación histórica del tráfico saliente en la nube
sidebarTitle: Validación histórica del tráfico saliente
description: Resultados de las pruebas de septiembre de 2026 del proxy egress de Envd y del aislamiento del sistema operativo en sandboxes en la nube.
---

Este registro reúne los resultados de una campaña de pruebas anterior. Antes de admitir cargas de trabajo en un despliegue nuevo, consulta [los requisitos y las comprobaciones vigentes del tráfico saliente](egress.md#verify-a-sandbox-image).

## Registro de validación de las plataformas en la nube

Este registro histórico abarca las pruebas completadas hasta el **22 de septiembre de 2026** con un mismo binario de Linux x86_64 en cinco plataformas en la nube. Las pruebas usaron credenciales generadas y mantuvieron fuera de las sesiones las credenciales de los proveedores.

**La matriz es anterior a los cambios de identidad nativa y de sudo introducidos el 22 de septiembre de 2026. Esos cambios aún no se han probado con esta matriz.** Para despliegues nuevos, aplica los [requisitos vigentes del lanzador con root](egress.md). Las pruebas de arranque sin root, los controles de solo lectura del árbol del sistema y la denegación de acceso a sockets con nombre describen el binario que se probó. Consulta el comportamiento actual en [Archivos, sockets y ciclo de vida](egress.md#files-sockets-and-lifetime). El registro recoge las comprobaciones directas del sandbox de Envd en cada entorno de nube.

El material conservado no identifica una revisión completa del código fuente ni un digest de imagen, por lo que no permite reproducir el binario probado por sí solo. Si repites la campaña, registra juntos la revisión, la suma de comprobación del binario, el digest de imagen y los detalles del entorno de ejecución.

### Resultados en la nube para el binario probado

| Plataforma / entorno            | Kernel observado        | Identidad de arranque de Envd   | Resultado y cobertura                                                                                                                                                     |
| ------------------------------- | ----------------------- | ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| E2B                             | `6.1.158+`              | Cuenta predeterminada, UID 1000 | Pasaron la prueba HTTPS completa y la del ciclo de vida de una sesión controlada.                                                                                         |
| Runloop                         | `6.18.32`               | Cuenta predeterminada, UID 1000 | Pasaron la prueba HTTPS completa y la del ciclo de vida de una sesión controlada.                                                                                         |
| Vercel Sandbox                  | `6.18.49`               | Root mediante `sudo`            | Pasaron la prueba HTTPS completa y la del ciclo de vida de una sesión controlada.                                                                                         |
| Daytona                         | `6.8.0-138-generic`     | Root mediante `sudo`            | Pasaron la prueba de encabezados de GitHub y la del ciclo de vida de una sesión controlada. Se bloquearon los sitios externos de eco.                                     |
| Modal con gVisor predeterminado | Informó `4.19.0-gvisor` | Root                            | Pasaron las comprobaciones de sesión ordinaria, disponibilidad, ejecución de shell y lectura y escritura de archivos. Crear una sesión controlada devolvió `unsupported`. |
| Modal VM Sandbox                | `7.2.6`                 | Root                            | Pasaron el flujo ordinario de Envd, la prueba HTTPS completa, el ciclo de vida de una sesión controlada y el eco TCP/UDP dentro de la VM.                                 |

La **prueba HTTPS completa** verificó la sustitución de encabezados Basic Auth, la supresión de los valores exactos de los secretos en las respuestas de eco y la ausencia de secretos en los metadatos de sesión. La prueba del **ciclo de vida de una sesión controlada** verificó la actualización de políticas, la reproducción, las restricciones de archivos y sockets de ese binario, la reutilización de cuota y la limpieza de descendientes desvinculados mediante `setsid` tras la caída del intermediario. En los dos entornos de Modal también se hicieron comprobaciones básicas de shell y archivos en sesiones ordinarias; en las demás plataformas se ejecutó la prueba en modo controlado.

El eco TCP/UDP pasó con `--local-network-fixture` en un contenedor Linux local con privilegios y en Modal VM. Los servicios de eco se encontraban dentro del entorno externo de pruebas. No se probó TCP/UDP hacia Internet ni en E2B, Runloop, Vercel o Daytona. La campaña no abarcó Sprites ni las plataformas que no figuran en la tabla.

### Restricciones de red en Daytona

Las solicitudes directas fuera de Envd llegaron a `api.github.com`, pero fallaron con `httpbin.org`, `httpbingo.org` y `example.com`. La lista de destinos permitidos de Envd está sujeta a las restricciones de la plataforma externa.

La prueba con GitHub recibió HTTP 415 por un valor de `Accept` incompatible. Al sustituir el valor de prueba por `application/json`, recibió HTTP 200 y después se suprimió ese valor del `Content-Type` de la respuesta. Esto verificó la sustitución y la supresión de encabezados. El eco de Basic Auth y del cuerpo seguía bloqueado.

### Selección del entorno de ejecución de Modal

El entorno gVisor predeterminado de la prueba rechazó `session.open` en modo controlado con `unsupported` y `unshare: Operation not permitted`. Un `nft list ruleset` independiente devolvió `Protocol not supported`. Arrancar como root no aportó las funciones que faltaban.

El entorno VM Sandbox pasó la prueba con esta selección en el SDK de Modal:

```python
sandbox = modal.Sandbox.create(
    app=app,
    image=image,
    experimental_options={"vm_runtime": True},
)
```

Esta opción del SDK de Modal selecciona la VM externa al crear el sandbox directamente. Para una imagen o un binario nuevo, prepara los requisitos vigentes y vuelve a ejecutar la [verificación de la imagen](egress.md#verify-a-sandbox-image).

### Preparación y límites de las pruebas

Las comprobaciones instalaron las herramientas de red y los certificados de CA que faltaban. Vercel usó un tiempo de espera aceptado por la cuenta; Daytona prescindió de ajustes de recursos incompatibles con su instantánea predeterminada. El cliente Python de Modal, del lado del host, usó dependencias de soporte para proxy y un conjunto de CA explícito. Los ajustes se aplicaron al entorno de pruebas, sin modificar el código de producción de los proveedores.

Se cerraron todos los sandboxes temporales. Se verificó que las instancias de proveedores nativos ya no existían y que las cinco instancias de Modal, incluidas las de diagnóstico, estaban detenidas. Si repites la campaña, registra juntos la fecha, la imagen, el entorno de ejecución, el kernel, la identidad de arranque y la cobertura de las pruebas. Anota también los cambios de comportamiento que sigan pendientes de probar.
