---
title: Catálogo de paquetes
description: Consulta los nombres de las distribuciones de PyPI, las rutas de importación en Python, los daemons nativos, los SDK para distintos lenguajes, los ejemplos ejecutables y los grupos de publicación.
---

Usa este catálogo para localizar los paquetes instalables, los directorios de código fuente y las aplicaciones de ejemplo ejecutables del ecosistema de Agent Foundation. Si estás evaluando qué producto encaja con tu arquitectura, empieza por [Elige por dónde empezar](choose-your-path.md).

## Paquetes de Python

Instala las distribuciones de Python con sus nombres de PyPI, que usan guiones (como `a13n-harness`). Importa sus módulos con guiones bajos (como `a13n_harness`).

| Distribución           | Ruta en el repositorio          | Función y documentación                                                                                                                                                                 |
| ---------------------- | ------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `a13n-harness`         | `packages/a13n-harness`         | [SDK de Python para integrar agentes](../a13n-harness/index.md): composición de agentes, herramientas, capacidades, persistencia del estado y proveedores de entornos                   |
| `a13n-stream-protocol` | `packages/a13n-stream-protocol` | [Conversor de flujos AG-UI](../a13n-stream-protocol/index.md): transforma las observaciones de Harness en eventos tipados que se pueden reproducir desde puntos de control              |
| `a13n-harness-ui`      | `packages/a13n-harness-ui`      | [Espacio de trabajo interactivo en la terminal y el navegador](../a13n-harness-ui/index.md), también disponible como [aplicación integrable de Python](../a13n-harness-ui/embedding.md) |
| `a13n-envd-client`     | `packages/a13n-envd-client`     | [Cliente EIP de Python](../a13n-envd/python-client.md) para comunicarse con sesiones de Envd por HTTP, WebSocket o stdio                                                                |
| `a13n-service`         | `packages/a13n-service`         | [Plataforma de agentes autohospedada y multiinquilino](../a13n-service/index.md) con Console, RBAC, Memory Spaces, tareas programadas y workers para ejecución duradera                 |
| `a13n-logging`         | `packages/a13n-logging`         | [Configuración de registros estructurados](../a13n-logging/index.md) para bibliotecas y ejecutables                                                                                     |

La capa de ejecución portable de [entornos](../environments/index.md) se distribuye con `a13n-harness` y funciona tanto en aplicaciones que alojan agentes como en scripts independientes de Python.

## Daemon nativo (Envd)

**Envd** (`crates/a13n-envd`) es un daemon de ejecución escrito en Rust. Ofrece operaciones sobre archivos, comandos de shell, procesos en segundo plano, conservación de la salida de procesos, Computer Use y telemetría de dispositivos mediante el protocolo Environment Interface Protocol (EIP).

- Para equipos independientes o remotos: [instala el daemon](../a13n-envd/installation.md), [configura el aislamiento y las políticas de tráfico saliente](../a13n-envd/configuration.md) y conéctate con el [cliente de Python](../a13n-envd/python-client.md).
- Con Harness y Harness UI: selecciona el proveedor `local_envd` para aplicar aislamiento a nivel del sistema operativo en el equipo anfitrión. Harness UI puede obtener automáticamente el binario `a13n-envd` de la versión correspondiente.

## SDK de Service y CLI remota

Conecta tu aplicación a un despliegue activo de Service con las bibliotecas cliente oficiales para Python, TypeScript, Go o Rust, o administra los espacios de trabajo desde la terminal con `a13n-service-cli`, que se publica desde el repositorio del SDK de Rust.

- Consulta [SDK y CLI](../a13n-service/sdks.md) para ver las instrucciones de instalación y el código de inicio rápido para cada lenguaje.
- Busca los esquemas completos de los endpoints en la [referencia de la API HTTP de Service](../a13n-service/api-reference/index.md).

## Aplicaciones web

| Ruta en el repositorio          | Función                                                                                                                                            |
| ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| `frontend/apps/a13n-console`    | Interfaz de Service en el navegador (**Console**) para administrar espacios de trabajo, usar Agent Composer y depurar ejecuciones                  |
| `frontend/apps/a13n-harness-ui` | Interfaz de Harness UI en el navegador (**WebUI**) para conversar, explorar árboles de archivos, revisar cambios de Git y usar el modo de voz Live |
| `frontend/packages/a13n-ui`     | Biblioteca compartida de componentes React, tokens de diseño y recursos de marca                                                                   |
| `frontend/apps/a13n-docs`       | Sitio de documentación de Fumadocs publicado a partir de `docs/` y `proto/a13n-service/openapi.json`                                               |
| `frontend/apps/a13n-site`       | Página de inicio pública y blog técnico                                                                                                            |

Los recursos web de Console y WebUI ya compilados se incluyen en los wheels y las distribuciones fuente de `a13n-service` y `a13n-harness-ui`. Puedes ejecutar ambas aplicaciones sin un entorno Node.js. Para desarrollar sus interfaces web, sigue [`frontend/README.md`](https://github.com/converge-ai-labs/agent-foundation/blob/main/frontend/README.md).

## Proyectos de ejemplo ejecutables

Explora aplicaciones completas e independientes en [`examples/`](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/README.md):

| Proyecto de ejemplo                                                                                                                 | Qué muestra                                                                                                                            |
| ----------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| [Aplicación de agente](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/agent-app/README.md)                 | Salida en tiempo real en conversaciones de varios turnos sin conexión, persistencia del estado en JSON y recuperación tras un reinicio |
| [Proveedores de entornos](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/environment-provider/README.md)   | Ciclos de vida y operaciones de archivos y comandos para destinos Direct Local, Local Envd y Docker                                    |
| [Capacidades y plugins](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/plugins/README.md)                  | Capacidades personalizadas, plugins de Harness, plugins de proveedores de entornos y extensiones de ejecución                          |
| [Plugin de proveedor instalable](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/provider-plugin/README.md) | Empaquetado de un proveedor de entornos personalizado y detección mediante puntos de entrada de Python                                 |
| [MCP App](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/mcp-apps/README.md)                               | Creación de un servidor MCP por stdio que muestra un elemento interactivo en el navegador                                              |

Para consultar otros scripts para entornos en contenedores o en la nube, visita [Ejemplos ejecutables de entornos](../environments/examples.md).

## Grupos de publicación y compatibilidad de versiones

Los componentes se publican en grupos coordinados:

| Grupo de publicación              | Política de versiones                                                                                                                                                        |
| --------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Harness y Stream Protocol**     | Se publican juntos con la misma versión exacta. `a13n-stream-protocol` fija esa versión exacta de `a13n-harness`.                                                            |
| **Envd y `a13n-envd-client`**     | El binario de Rust, las imágenes de contenedor y el cliente de Python se publican juntos con la misma versión exacta.                                                        |
| **Service, Harness UI y Logging** | Cada componente tiene su propio calendario de publicación. Sus metadatos fijan versiones del grupo de Harness ya revisadas y rangos compatibles para las demás dependencias. |

Para contribuir al código o conocer los límites del repositorio, consulta la [guía de contribución](https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md) y la [especificación del modelo del repositorio](https://github.com/converge-ai-labs/agent-foundation/blob/main/spec/repository-model.md).
