---
title: Ingeniería integrada con el cliente (FDE)
sidebarTitle: Ingeniería con el cliente
description: 'Completa un despliegue autohospedado de Service en la nube del cliente: configura la infraestructura, conecta modelos y MCP, define la aprobación de herramientas y transfiere la operación.'
---

Entrega un flujo de trabajo completo al cliente antes de ampliar la plataforma. Por ejemplo, crea un agente que lea notas de un proyecto y proponga próximos pasos. Después, pide al equipo del cliente que pruebe el resultado y apruebe cualquier cambio en sus sistemas. Esta guía abarca el despliegue, la integración, las pruebas de aceptación y la entrega.

Service ejecuta Console, la API HTTP, los workers y el almacenamiento que gestiona Service en la infraestructura del cliente. Elige backends de modelos, herramientas, trazas y memoria de registros que cumplan los requisitos del cliente, ya que recibirán los datos que les envíes. Si el cliente quiere ejecutar agentes en el propio proceso de una aplicación Python existente, integra [Harness](../a13n-harness/index.md) directamente.

```mermaid
flowchart TB
    Deploy["Despliega Service"] --> Models["Conecta los modelos"]
    Models --> Systems["Conecta los sistemas"]
    Systems --> Build["Crea agentes"]
    Build --> Control["Controla las llamadas a herramientas"]
    Control --> Review["Revisa las ejecuciones"]
    Review --> Build
    Review --> Handover["Transfiere la operación"]

    class Deploy,Build,Control,Review a13n
    class Models,Systems ext
    class Handover success
```

## Despliega Service en la nube del cliente

Empieza con una cuenta de despliegue que pertenezca al cliente, una URL pública acordada y responsables para PostgreSQL, Redis, el almacenamiento de objetos y las claves de cifrado. Todos los procesos de Service deben usar los mismos almacenes persistentes y el mismo conjunto de claves. Para el almacenamiento de objetos puedes usar un bucket compatible con S3 o un volumen compartido.

1. Elige entre [Docker Compose en un solo host](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#single-host-deployment-with-native-docker) y [Helm en Kubernetes](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes). Service también se distribuye como paquete de Python `a13n-service`. Las imágenes publicadas admiten `linux/amd64` y `linux/arm64`. El chart de Helm crea Deployments para el plano de control y los workers, además de un Job de migración. Proporciona por separado la base de datos, Redis y el almacenamiento de objetos del cliente.
2. Configura la [infraestructura necesaria](configuration.md#required-infrastructure) y, si corresponde, los [proxies de salida](configuration.md#outbound-proxies). Aplica las variables de proxy a cada proceso de Service que las necesite.
3. [Inicializa la primera cuenta de administrador](get-started.md#initialize-a-shared-deployment) antes de dar acceso a otras personas.
4. Comprueba `/readyz` en los procesos desplegados e inicia sesión en Console. El estado de disponibilidad confirma que el proceso completó el arranque. En el paso siguiente, prueba el acceso al modelo por separado. Resuelve cualquier respuesta `degraded: ["redis"]` antes de dar por aceptado el despliegue compartido.

Anota en el registro de entrega la versión elegida, la ubicación de la configuración y los responsables de la infraestructura. Sigue la guía de despliegue para configurar la red y el almacenamiento de la plataforma del cliente.

## Usa las cuentas de modelos del cliente

Conecta una cuenta de modelos aprobada en el espacio de trabajo del cliente y guarda un modelo habilitado. Envíale una solicitud de texto breve para comprobar la conexión de inferencia de extremo a extremo.

| Configuración del cliente                    | Qué comprobar                                                                                                                                                                            |
| -------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Azure OpenAI, AWS Bedrock o Google Vertex AI | Selecciona `azure_openai`, `aws_bedrock` o `google_vertex`. Vertex AI admite una cuenta de servicio de Google Cloud o un gateway con clave de API.                                       |
| Gateway de modelos                           | Establece `base_url` si el tipo de proveedor lo admite. Puedes usar hasta 32 encabezados adicionales para el enrutamiento o la facturación. Service cifra sus valores y no los devuelve. |
| Servidor de modelos en la red del cliente    | Usa su origen como `base_url`. Si usa HTTP sin cifrar, agrega el origen a `providers.http_origins`.                                                                                      |

Consulta [Proveedores de modelos](model-providers.md) para conocer los campos del tipo seleccionado. Configura los [precios de los modelos](models.md#usage-and-prices) y revisa el uso registrado y el costo calculado después de la solicitud de prueba.

## Conecta los sistemas del cliente

Elige la integración que requiera la primera tarea:

| Qué exige la tarea                                           | Qué configurar                                                                                                                                                                         |
| ------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Consultar o modificar un sistema de negocio con herramientas | Una [conexión](tools.md#connections) MCP remota con autenticación por OAuth, token de tipo `Bearer` o encabezados estáticos. Selecciona por nombre las herramientas en `config.tools`. |
| Trabajar en un equipo del cliente                            | Ejecuta `a13n-envd` en el equipo y [registra un destino externo](environments.md#register-an-external-target). Solo la identidad que lo registró puede montarlo.                       |
| Crear archivos o ejecutar comandos en un sandbox             | Un [proveedor de entornos](environments.md#providers) que use Docker Engine del cliente o su cuenta de un servicio de sandboxes alojados.                                              |

Prueba una operación inocua con la identidad que ejecutará el flujo, por ejemplo, leer una nota de proyecto conocida. Comprueba tanto el resultado devuelto como el sistema del cliente. Resuelve los problemas de autenticación, red o selección de herramientas antes de agregar la integración al agente.

## Crea agentes con el cliente

1. Abre [Agent Composer](agent-composer.md) y describe los datos de entrada y el resultado que esperas: «Lee estas notas del proyecto y propón acciones de seguimiento con responsables. Pide permiso antes de crear tareas en nuestro sistema».
2. Revisa las instrucciones propuestas, el modelo seleccionado y las herramientas. Aprueba las escrituras en recursos que correspondan a la tarea acordada.
3. Pide al equipo del cliente que [pruebe en Console el agente guardado](use-platform.md) con notas representativas. Comprueba que proponga acciones concretas e indique cuáles no tienen un responsable conocido.
4. Ajusta el agente y repite la prueba con las mismas notas. Registra la revisión aceptada y el resultado de la prueba. Cada ejecución identifica la revisión guardada que utilizó.

Si una aplicación va a llamar al agente, repite el flujo aceptado con las credenciales de la aplicación. Sigue [Conecta tu aplicación](connect-application.md).

## Controla las llamadas a herramientas

Para empezar, configura en **Ask** las herramientas que escriben en el sistema del cliente. Haz una prueba de aprobación y otra de rechazo. Una ejecución en espera debe continuar solo después de que se envíen las respuestas pendientes. Usa **Allow**, **Deny** o **Automatic review** según lo requiera el flujo. La revisión automática usa un modelo para evaluar el riesgo: las llamadas por debajo del umbral se ejecutan; las que alcanzan o superan el umbral se rechazan o quedan a la espera de una persona. Consulta [Permisos de herramientas](agent-configuration.md#tool-permissions).

Configura `allowed_hosts` para las [solicitudes salientes](configuration.md#outbound-requests) compatibles. Aplica los límites del tráfico de shell y de otros flujos que Service no pueda inspeccionar en el perímetro del despliegue o del entorno.

Incluye en el procedimiento operativo cómo deshabilitar una conexión. Service comprueba la conexión antes de enviar cada llamada a una herramienta. Si la deshabilitas, bloqueas las llamadas posteriores, incluso en una ejecución en curso. Las solicitudes que ya se enviaron al sistema del cliente no se pueden cancelar de esta forma. Consulta [Conexiones](tools.md#connections).

## Revisa el trabajo del agente

Para cada caso de aceptación, registra los datos de entrada, el resultado esperado, el resultado real y el ID de la ejecución. Usa la vista Debug de Console para revisar la configuración, los detalles de ejecución, el uso y el costo.

- Para explicar una llamada a una herramienta o un fallo, configura un [backend de trazas](inspect-runs.md#traces) y abre **Traces**. Cada intento exporta sus spans.
- Para investigar un problema de ejecución recurrente, abre **Insights → Findings** y consulta las evidencias y las sugerencias de mejora. Consulta [Detecta y corrige problemas de ejecución](inspect-runs.md#find-and-improve-execution-issues).
- Para revisar cambios de acceso o de seguridad de las cuentas, consulta los [eventos de auditoría](identity.md#audit).
- Para establecer las comprobaciones operativas de registros, métricas y uso del espacio de trabajo, sigue [Monitoreo y solución de problemas](monitoring.md).

## Verifica una escritura en el sistema del cliente

Si el flujo crea issues, usa un repositorio de prueba conectado al servidor MCP del cliente. Confirma que la conexión exponga una herramienta para crear issues y que su credencial permita escribir en el repositorio de prueba. Selecciona solo las herramientas necesarias para la prueba y configura la herramienta de escritura en **Ask**.

1. Desde Console, pide al agente que cree un issue titulado `Service acceptance test` en el repositorio de prueba. Revisa el nombre de la herramienta, el repositorio de destino y el título antes de responder a la solicitud de aprobación.
2. Rechaza la solicitud. Busca el título en el repositorio y comprueba que no se haya creado ningún issue.
3. Repite la solicitud con las credenciales de la aplicación. Recupera las solicitudes pendientes, aprueba la escritura y [sigue la ejecución sucesora](connect-application.md#handle-a-waiting-result).
4. Abre el issue en el sistema del cliente y verifica el título y el repositorio. Registra su URL, el ID del hilo y el ID de la ejecución sucesora. Pide al cliente que abra el mismo hilo en Console y localice el resultado de la herramienta en Debug.

## Transfiere la operación al cliente

Completa la entrega con un administrador del cliente:

1. Asigna a los equipos del cliente sus [espacios de trabajo y roles](identity.md#organizations-and-workspaces). Pide a una persona del equipo que ejecute la tarea aceptada con su propia cuenta.
2. Proporciona a cada aplicación una [cuenta de servicio](identity.md#service-accounts) y sus propias claves de API. Verifica el funcionamiento de la aplicación con esas credenciales.
3. Registra la versión, la configuración, los responsables de las integraciones, la revisión aceptada del agente y el procedimiento para diagnosticar problemas. Haz una copia de seguridad conjunta de PostgreSQL, el contenido binario de los objetos y el conjunto de claves de cifrado. Luego verifica el [procedimiento de restauración](operations.md#backups) del cliente. Para recuperar las credenciales guardadas hace falta la clave con la que se cifraron.
4. Retira tus [permisos concedidos](identity.md#members-and-grants) al terminar el trabajo. Después, comprueba otra vez que el flujo funcione con los accesos del cliente.

La entrega termina cuando el cliente puede ejecutar, inspeccionar y mantener el flujo acordado con sus propios accesos.
