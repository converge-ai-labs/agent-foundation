---
title: Service
sidebarTitle: Descripción general
description: Plataforma autohospedada de agentes de IA. Entorno de ejecución multiinquilino para agentes gestionados, con orquestación de workers distribuidos, RBAC empresarial y almacenamiento persistente.
---

**Service** es una plataforma autohospedada de agentes, tolerante a fallos y pensada para profesionales de ingeniería de plataformas, equipos de infraestructura y organizaciones empresariales. Gestiona identidades, el aislamiento de los espacios de trabajo, la ejecución duradera, la memoria a largo plazo y la programación de tareas en segundo plano en infraestructura distribuida.

En **Console**, su interfaz web fácil de usar, el equipo configura y prueba agentes de forma interactiva. Las aplicaciones y los microservicios se conectan a esos mismos agentes mediante los SDK oficiales o las API estándar de HTTP y SSE. Service separa el plano de control de los nodos de cómputo que ejecutan las tareas: estas siguen ejecutándose en segundo plano incluso cuando el usuario se desconecta.

## Por dónde empezar

Elige la guía de despliegue o de incorporación que mejor encaje con tu infraestructura actual:

| Etapa                                 | Ruta recomendada                                       | Resultado                                                                                                           |
| :------------------------------------ | :----------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------ |
| **Prueba local y prueba de concepto** | [Despliega Service con Docker Compose](get-started.md) | Console, PostgreSQL y Redis en funcionamiento y la primera respuesta de tu agente                                   |
| **Incorporación al equipo**           | [Usa Console](use-platform.md)                         | Acceso a un espacio de trabajo existente, a los agentes configurados y a hilos de colaboración                      |
| **Integración de aplicaciones**       | [Conecta tu aplicación](connect-application.md)        | Autenticación con claves de API, envío de ejecuciones en segundo plano y recepción de eventos en streaming          |
| **Despliegue en producción**          | [Despliega con Helm en Kubernetes](operations.md)      | Capas de control y de ejecución que escalan horizontalmente, con PostgreSQL gestionado y almacenamiento S3 externos |

## Crea un agente para tu trabajo

Para crear un agente, empieza por elegir las instrucciones y los modelos. Luego incorpora los recursos que necesita tu organización:

| Funcionalidad                          | Para qué sirve                                                                                            | Guía de configuración                 |
| :------------------------------------- | :-------------------------------------------------------------------------------------------------------- | :------------------------------------ |
| **Creación visual**                    | Describe flujos de trabajo en lenguaje natural y genera agentes con ayuda de la IA                        | [Agent Composer](agent-composer.md)   |
| **Conexiones a modelos**               | Configura endpoints de OpenAI, Anthropic, Gemini o instancias autohospedadas de vLLM u Ollama             | [Modelos](models.md)                  |
| **Integraciones empresariales**        | Incorpora servidores remotos del protocolo MCP (Model Context Protocol) y herramientas empresariales      | [Herramientas y conexiones](tools.md) |
| **Procedimientos operativos estándar** | Adjunta archivos de procedimientos con control de versiones y pautas específicas de tu área               | [Agent Skills](skills.md)             |
| **Ejecución en sandbox**               | Proporciona entornos aislados en contenedores para ejecutar comandos de shell y automatizar el escritorio | [Entornos](environments.md)           |
| **Memoria compartida del equipo**      | Conserva las decisiones, las preferencias y la documentación del proyecto entre sesiones                  | [Memoria](memory.md)                  |

Cada cambio de configuración genera una **revisión** inmutable y auditable, lo que facilita volver a una versión anterior y desplegar en producción de forma segura.

## Trabaja en conversaciones

Las conversaciones se organizan en una jerarquía que aísla cada nivel de trabajo:

```mermaid
flowchart TB
    Session["Sesión: contenedor lógico del proyecto"] --> Main["Hilo principal: conversación con el usuario"]
    Session --> Task["Hilo de tarea delegada: subagente especializado"]
    Main --> Runs["Ejecuciones: solicitudes para procesar entradas"]
    Runs --> Attempts["Intentos: asignaciones temporales a workers distribuidos"]

    class Session,Main,Task store
    class Runs,Attempts a13n
```

- **Sesiones:** agrupan hilos de colaboración relacionados bajo un contexto de proyecto común.
- **Hilos:** conservan el historial completo de la conversación, los archivos adjuntos y los registros de auditoría de las herramientas.
- **Ejecuciones:** representan solicitudes individuales para procesar entradas del usuario o reanudar tareas en pausa.
- **Intentos:** asignaciones temporales de ejecución a un worker concreto. Si la ejecución admite recuperación, el planificador puede reanudarla desde el último punto de control persistente. Si se interrumpe una llamada en tiempo real, inicia otra cuando el hilo vuelva a estar inactivo.

Cuando un agente se detiene para pedir confirmación al usuario, Console muestra los elementos pendientes en tarjetas interactivas. La API los devuelve como datos de una ejecución suspendida. Completa y envía todo el lote para reanudar la ejecución.

## Conecta tu aplicación

Los sistemas externos se integran mediante la API HTTP de Service y los SDK de cliente oficiales:

- **SDK:** integra tu aplicación con las bibliotecas oficiales para Python, TypeScript/Node.js, Go o Rust. Consulta [SDK y CLI](sdks.md).
- **Endpoints de streaming:** suscríbete a `/api/v1/sessions/{id}/stream` para recibir eventos tipados de AG-UI y SSE en tiempo real.
- **Voz en tiempo real:** usa la [API Realtime (alfa)](realtime.md) para intercambiar audio y texto en ambas direcciones con modelos de voz nativos.
- **Webhooks:** registra endpoints HTTPS para recibir notificaciones cuando una ejecución finalice o falle, o se active una tarea programada. Consulta [Webhooks](webhooks.md).
- **MCP de la plataforma:** conecta los IDE y las herramientas cliente directamente al endpoint MCP de Service para descubrir y gestionar recursos del espacio de trabajo.

## Opera un despliegue compartido

Service está diseñado para operar en producción en entornos empresariales:

- **Identidad y RBAC:** controla el acceso con [roles detallados de organización y espacio de trabajo](identity.md).
- **Configuración:** conecta clústeres externos de PostgreSQL, cachés de Redis, almacenamiento de objetos compatible con S3 y proxies de tráfico saliente. Consulta [Configuración](configuration.md).
- **Alta disponibilidad y operaciones:** escala por separado los nodos de control sin estado y los grupos de workers, y configura copias de seguridad automáticas. Consulta en [Operaciones](operations.md) las instrucciones de cada versión para conocer las rutas de actualización compatibles.
- **Monitoreo y telemetría:** audita el consumo de tokens, la latencia de las solicitudes y las trazas distribuidas con colectores de OpenTelemetry. Consulta [Monitoreo](monitoring.md).
- **Referencia de la API:** consulta los endpoints, los esquemas y los códigos de error en la [referencia de la API](api-reference/index.md).

Los recursos de Console se incluyen ya compilados en la imagen de la distribución de Python (`ghcr.io/converge-ai-labs/a13n-service`), por lo que no necesitas Node.js en producción.
