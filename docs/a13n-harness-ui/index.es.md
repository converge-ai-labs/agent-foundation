---
title: Harness UI
sidebarTitle: Descripción general
description: Entorno de trabajo en la terminal y el navegador para trabajar con repositorios de código, coordinar flujos multiagente y personalizar las capacidades de los agentes.
---

**Harness UI** es un entorno de trabajo interactivo para desarrolladores que prefieren armar sus propios flujos. Puedes usar la interfaz de terminal (TUI) para inspeccionar repositorios Git y ejecutar comandos junto con un agente, o la interfaz web (WebUI) para explorar archivos, revisar diffs y conversar por voz en tiempo real. Ambas vienen listas para usar y comparten el motor de ejecución de Harness.

## Instala e inicia Harness UI

Empieza a trabajar en tu repositorio en dos pasos:

1. [Instala Harness UI](installation.md): instala el paquete que reúne la aplicación de terminal (CLI) y el servicio web.
2. [Configura tu primer Agente](setup.md): conecta un modelo mediante una clave de API o una suscripción, concede permisos de ejecución e inicia tu primera conversación.

No necesitas preparar archivos de configuración ni una base de datos. En cuanto recibas respuesta al primer mensaje, puedes empezar a trabajar en la terminal o el navegador.

## Elige cómo trabajar

Harness UI se adapta a tu entorno de trabajo:

- **Terminal (TUI):** ejecuta `a13n-harness-ui` desde cualquier directorio de proyecto. La TUI te permite seguir trabajando en el shell con atajos de teclado, tarjetas interactivas para tomar decisiones e instrucciones que puedes ajustar durante la ejecución. [Aprende a usar la interfaz de terminal](everyday-use.md).
- **Navegador (WebUI):** ejecuta `a13n-harness-ui webui` y abre el enlace que muestra el comando. La WebUI incluye una vista con formato para Markdown, un explorador de archivos plegable, diffs con resaltado de sintaxis y paneles de terminal integrados. [Consulta la guía de la WebUI](webui.md).
- **Interacción por voz (modo Live):** habla directamente con un agente desde la WebUI. El audio se transmite por WebRTC con baja latencia, así que puedes orientar al agente sin usar el teclado mientras revisas cambios de código. [Conoce el modo de voz Live](live-mode.md).
- **Editores y clientes ACP:** conecta Zed, JetBrains AI Assistant o tus propios scripts por stdio mediante `a13n-harness-ui acp`. [Conecta un cliente ACP](agent-client-protocol.md).

## Configura el entorno de trabajo

Harness UI se configura mediante tres tipos de recursos declarativos:

| Recurso      | Para qué sirve                                                                                        | Dónde se configura                                   |
| :----------- | :---------------------------------------------------------------------------------------------------- | :--------------------------------------------------- |
| **Modelo**   | Credenciales del proveedor, IDs de modelos del proveedor y opciones de generación                     | Directorio `models/` o asistente de configuración    |
| **Agente**   | Instrucciones de sistema, modelo predeterminado, permisos de herramientas y subagentes personalizados | Directorio `agents/`                                 |
| **Proyecto** | Raíces de trabajo, opciones locales y entornos vinculados de forma predeterminada                     | `.a13n-project.yaml` o raíces del espacio de trabajo |

Consulta las [recetas de configuración](configuration-recipes.md) para ver ejemplos listos para usar o la [referencia de configuración](configuration.md) para conocer toda la sintaxis YAML.

## Adapta el flujo a tu proyecto

Personaliza y amplía el entorno de trabajo conforme cambien las necesidades de tu proyecto:

- **Conecta otros modelos:** cambia entre OpenAI, Anthropic, Gemini o servidores locales de Ollama con la guía de [modelos y autenticación](models-and-authentication.md).
- **Organiza subagentes:** define funciones especializadas, como revisar código o investigar, con la guía de [agentes y subagentes](agents-and-subagents.md).
- **Enseña procedimientos repetibles:** escribe guías estructuradas en Markdown con [Agent Skills y Content Plugins](skills-and-content-plugins.md).
- **Conserva tus notas de trabajo:** guarda directrices personales y recuerdos del proyecto entre conversaciones mediante la [memoria basada en archivos](configuration.md#file-memory).
- **Conecta herramientas externas:** incorpora ecosistemas de herramientas mediante [MCP](mcp.md) y muestra componentes interactivos en el navegador con [MCP Apps](mcp-apps.md).
- **Agrega herramientas nativas y web:** habilita el control de escritorio (Computer Use), la extracción de contenido web y las búsquedas con las [herramientas nativas y web](native-and-web-tools.md).

La [referencia de comandos](command-reference.md) reúne todos los argumentos de la CLI y los comandos que empiezan con `/`.

## Comparte y retoma el trabajo

La base de datos local guarda automáticamente el contexto de las conversaciones, el historial de ejecución y los borradores.

- **Continuidad de las conversaciones:** puedes cerrar la pestaña del navegador o salir de la TUI sin perder el trabajo. Para retomarlo, ejecuta `/resume` en la TUI o selecciona el hilo en la barra lateral de la WebUI.
- **Recuperación ante cierres inesperados:** si el proceso termina de forma imprevista, Harness UI conserva los borradores intermedios y guarda puntos de control de la ejecución que permiten reanudarla con un clic.
- **Acceso colaborativo:** Harness UI funciona como un entorno de confianza con privilegios amplios. Al compartir una instancia con un equipo local, también compartes las credenciales, los archivos de proyecto y las terminales de esa instancia.

Para un despliegue centralizado y multiinquilino que requiera roles de usuario detallados y clústeres de workers remotos, despliega [Service](../a13n-service/index.md).

## Integra Harness UI

Harness UI ofrece interfaces programáticas para tus integraciones:

- **Incorpora la aplicación Python:** importa y monta el entorno completo en aplicaciones de escritorio propias o en servicios locales mediante la [interfaz de la aplicación Python](embedding.md).
- **Automatiza por HTTP:** integra scripts de terceros, extensiones de editores o webhooks mediante la [API HTTP](http-api.md).
- **Integra solo el motor de ejecución:** para ejecutar agentes sin la capa de interfaz, usa directamente el [SDK de Harness](../a13n-harness/getting-started.md).
