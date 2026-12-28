---
title: Elige por dónde empezar
description: Compara Service, Harness y Harness UI según su modelo de ejecución, la persistencia y el público al que se dirigen para encontrar el punto de partida adecuado.
---

Agent Foundation tiene un motor de ejecución común, **Harness**, y tres formas de usarlo: como SDK integrable en Python, como espacio de trabajo interactivo para desarrollo (**Harness UI**) o como plataforma autohospedada para equipos (**Service**).

Consulta los [casos de uso de a13n](https://a13n.dev/use-cases/) (en inglés) para ver flujos concretos y qué resultados verificar.

Elige el punto de partida según lo que quieras crear o ejecutar primero:

| Tu objetivo                                                                        | Qué necesitas                                                                   | Por dónde empezar                                                                   |
| ---------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| **Desplegar una plataforma compartida de agentes para tu equipo**                  | Docker Compose y una clave de API del proveedor del modelo                      | [Inicio rápido de Service](../a13n-service/get-started.md)                          |
| **Usar agentes en un despliegue existente de tu equipo**                           | La URL de Console, una cuenta y el permiso `run` en el espacio de trabajo       | [Usar Console](../a13n-service/use-platform.md)                                     |
| **Invocar agentes gestionados desde tu aplicación**                                | La URL de Service, una clave de API del espacio de trabajo y un agente guardado | [Conectar tu aplicación](../a13n-service/connect-application.md)                    |
| **Entregar un flujo de trabajo de agentes autohospedado en la nube de un cliente** | Acceso a la infraestructura del cliente y cuentas de modelos autorizadas        | [Ingeniería en la infraestructura del cliente](../a13n-service/forward-deployed.md) |
| **Integrar la ejecución de agentes en tu aplicación Python**                       | Python 3.13+ y `uv` (el ejemplo usa un modelo sin conexión)                     | [Inicio rápido de Harness](../a13n-harness/getting-started.md)                      |
| **Trabajar con un agente interactivo en tu repositorio**                           | Harness UI y una suscripción a un modelo o una clave de API                     | [Configurar Harness UI](../a13n-harness-ui/setup.md)                                |

## Comparar los modelos de ejecución

Los tres productos ejecutan agentes con Harness. Cada uno distribuye de forma distinta la responsabilidad sobre la identidad, el almacenamiento y el ciclo de vida de los procesos:

```mermaid
flowchart TB
    Console["Console"] -->|"Configurar, probar e inspeccionar"| Service["Despliegue de Service"]
    Client["Tu aplicación"] -->|"SDK o API HTTP"| Service
    Process["Tu proceso Python"]
    Workbench["Harness UI: terminal o navegador"]
    Service -->|"Workers gestionados"| Harness["Harness ejecuta cada agente"]
    Process -->|"SDK en el mismo proceso"| Harness
    Workbench -->|"Espacio de trabajo local"| Harness

    class Console,Client,Process,Workbench app
    class Service,Harness a13n
```

| Aspecto                                  | Service                                                                                        | Harness                                                                                          | Harness UI                                                                                               |
| ---------------------------------------- | ---------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------- |
| **Público principal**                    | Ingeniería de plataforma, administración de equipos y equipos de aplicaciones                  | Desarrolladores de Python que crean backends de agentes a medida                                 | Desarrolladores individuales, personas que personalizan sus herramientas y equipos pequeños de confianza |
| **Dónde se ejecutan los agentes**        | Procesos worker dedicados que adquieren concesiones de ejecución en PostgreSQL                 | Dentro del proceso de tu aplicación Python                                                       | Tu equipo local o un entorno conectado                                                                   |
| **Quién controla el estado y el acceso** | Service administra organizaciones, espacios de trabajo, RBAC, credenciales y puntos de control | Tu aplicación gestiona la autenticación, la autorización y la persistencia en la base de datos   | La instancia de confianza comparte una base de datos SQLite local y una configuración YAML               |
| **Si el cliente se desconecta**          | Los workers siguen procesando en segundo plano las ejecuciones ya aceptadas                    | Tu aplicación controla la cancelación de tareas y la ejecución en segundo plano                  | El servidor de WebUI mantiene las ejecuciones activas aunque se cierre la pestaña del navegador          |
| **Interfaz web**                         | **Console** (administración y depuración en espacios de trabajo multiinquilino)                | Tu propia interfaz web (o AG-UI a través de [Stream Protocol](../a13n-stream-protocol/index.md)) | **WebUI** (conversaciones compartidas, archivos, cambios de Git y terminales)                            |

Para invocar un despliegue activo de Service desde tu producto, instala un **[SDK de Service](../a13n-service/sdks.md)** (Python, TypeScript, Go o Rust). Para ejecutar agentes dentro de tu propio proceso Python, instala **`a13n-harness`**.

## Usar componentes independientes

También puedes usar los paquetes de bajo nivel de Agent Foundation por separado en cualquier sistema Python o Rust:

| Necesidad                                                                                                                                                 | Componente y guía                                   |
| --------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------- |
| Leer archivos, ejecutar comandos de shell y administrar procesos en directorios locales, Docker y sandboxes en la nube                                    | [Entornos](../environments/index.md)                |
| Aplicar aislamiento a nivel del sistema operativo y políticas de dominios de destino, usar Computer Use y obtener telemetría de dispositivos mediante EIP | [Envd](../a13n-envd/index.md)                       |
| Convertir eventos de ejecución de Harness en flujos AG-UI tipados con reproducción desde puntos de control                                                | [Stream Protocol](../a13n-stream-protocol/index.md) |
| Configurar registros estructurados en JSON y en consola para bibliotecas y ejecutables                                                                    | [Registro de eventos](../a13n-logging/index.md)     |
| Consultar los nombres de las distribuciones de PyPI, las rutas de importación en Python y los ejemplos ejecutables                                        | [Catálogo de paquetes](packages.md)                 |
