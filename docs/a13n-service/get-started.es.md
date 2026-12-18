---
title: Autohospeda Service con Docker Compose
sidebarTitle: Inicio rápido
description: Despliega a13n Service en local con Docker Compose, crea la cuenta de administrador, conecta un proveedor de LLM y ejecuta tu primer agente en Console.
---

Esta guía te lleva de un directorio vacío a tu primera conversación con un agente en Console. Ten a mano Docker con Docker Compose, `curl` y una clave de API de un proveedor de modelos. El despliegue usa imágenes ya publicadas: no necesitas Python, Node.js ni compilar el código fuente. Las llamadas al modelo usan tu cuenta del proveedor y pueden generar cargos.

Si ya tienes acceso a Service, empieza por [Usar Console](use-platform.md) o [Conectar tu aplicación](connect-application.md).

## Inicia el despliegue con Docker Compose

Ejecuta estos comandos en una terminal. Crean un directorio, descargan el archivo Compose y esperan a que los servicios estén listos:

```sh
mkdir a13n-service
cd a13n-service
curl -fL https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/deploy/docker/compose/a13n-service.yaml -o a13n-service.yaml
docker compose -f a13n-service.yaml up -d --wait --pull always
curl -fsS http://127.0.0.1:8080/readyz
```

La comprobación de disponibilidad debe devolver `"status":"ready"`. Abre <http://127.0.0.1:8080> para usar Console. Si el arranque falla, consulta [Solución de problemas](#troubleshooting) antes de seguir.

Este despliegue ejecuta Service, Console, PostgreSQL y Redis. Solo publica la dirección de loopback indicada y monta el socket Docker del host, con lo que Service obtiene permisos para controlar Docker en el host. Cuando puede acceder a ese motor, Service prepara un proveedor de Docker y la plantilla de entorno `Linux Sandbox` para cada espacio de trabajo. Para esta primera conversación, que solo usa el modelo, no necesitas un sandbox.

El [archivo Compose del repositorio](https://github.com/converge-ai-labs/agent-foundation/blob/main/deploy/docker/compose/a13n-service.yaml) usa la imagen publicada con la etiqueta `latest`. Los archivos de cada versión publicada fijan su versión correspondiente. Desde una copia local del repositorio, `make compose-up` inicia el mismo despliegue y muestra su URL de Console.

## Registra tu cuenta de administrador

1. Abre Console y regístrate con tu correo electrónico y una contraseña de al menos **8 caracteres**. No hay una cuenta de administrador predeterminada.
2. La sesión se inicia automáticamente. Continúa en la organización y el espacio de trabajo que se acaban de crear.
3. Guarda las credenciales para volver a entrar. Los reinicios conservan tu cuenta y tus datos; los demás usuarios se incorporan mediante [invitaciones](identity.md#invitations).

La primera persona que se registre será el administrador. Durante la configuración, mantén el acceso al despliegue local limitado a la dirección de loopback. Si otras personas pueden llegar al despliegue antes de que abras Console, [inicialízalo con el comando de operador](#initialize-a-shared-deployment) antes de exponerlo.

## Agrega un modelo

1. Abre **Models → Add model**. Si aún no hay ningún proveedor conectado, se abre directamente el formulario de conexión. Si ya hay alguno, selecciona **Connect a new provider**.
2. Elige un tipo de proveedor, por ejemplo, OpenAI o Anthropic, ingresa su clave de API y selecciona **Connect provider**.
3. Elige un modelo del catálogo o selecciona **Custom model** e ingresa el ID que usa el proveedor.
4. Dale un nombre al modelo, comprueba su ID en el proveedor y la API seleccionada y elige **Add model**. Si usas un servidor compatible con OpenAI, selecciona la API que admite, por ejemplo, **OpenAI Chat Completions**.

Elige un modelo al que tenga acceso tu cuenta del proveedor. De forma predeterminada, las solicitudes salientes requieren HTTPS. Para usar un servidor HTTP sin cifrar, autoriza antes su origen exacto en la [configuración de solicitudes salientes](configuration.md#outbound-requests). En [Modelos](models.md) se detallan los tipos de proveedor disponibles.

## Crea y prueba un agente

1. Abre **Agents → Create manually**.
2. Ponle `Project notes`, selecciona tu modelo e ingresa estas instrucciones: `Turn project notes into two concrete next steps. Keep the answer brief.`
3. Selecciona **Create agent**. Console guarda la configuración inicial como una revisión inmutable en **Versions**.
4. Selecciona **Try agent** y envía: `Draft ready; review pending; release planned for Friday. What should I do next?`
5. Espera la respuesta y envía este mensaje de seguimiento: `Make the first step more specific.`

Ya tienes un agente guardado y un hilo que conserva la conversación. La redacción exacta depende del modelo. Comprueba que la respuesta trata las notas y que la segunda respuesta aprovecha el contexto anterior. Para este flujo solo necesitas un modelo e instrucciones. Agrega herramientas, entornos y memoria cuando la tarea los requiera.

Sigue con [Usar Console](use-platform.md) para volver al hilo, crear ramas y responder a preguntas o solicitudes de aprobación.

## Usa la API

En el menú del agente, selecciona **Connect to app**. Copia la URL de Service y el ID del agente. Sigue [Conectar tu aplicación](connect-application.md) para crear una clave de API del espacio de trabajo, enviar un mensaje desde un SDK o por HTTP y examinar la ejecución en Console.

## Detén, reinicia o restablece el despliegue

Ejecuta estos comandos desde el directorio que contiene `a13n-service.yaml`:

```sh
# Stop containers and keep the data volumes.
docker compose -f a13n-service.yaml down

# Start again with the same accounts, conversations, credentials, and files.
docker compose -f a13n-service.yaml up -d --wait
```

Mantén el mismo proyecto de Compose y los mismos volúmenes. Para actualizar, elige la versión de destino y sigue el [procedimiento de copias de seguridad y actualización con Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#backups-and-upgrades).

Para restablecer el despliegue, primero [elimina los entornos gestionados](environments.md#stop-rename-and-delete) desde Service. Sus contenedores están fuera del despliegue de Compose y Service necesita sus registros para eliminarlos. Luego ejecuta `docker compose -f a13n-service.yaml down --volumes` para **eliminar de forma permanente todos los datos del despliegue**. La próxima vez que lo inicies, tendrás que registrar una nueva cuenta de administrador.

## Solución de problemas

| Qué ves                                                          | Qué hacer                                                                                                                                                                                                                                           |
| ---------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| El puerto 8080 está ocupado                                      | Inicia con `A13N_PORT=8081 docker compose -f a13n-service.yaml up -d --wait` y abre <http://127.0.0.1:8081>. Conserva esa configuración de puerto cada vez que lo inicies.                                                                          |
| El arranque no termina                                           | Revisa `docker compose -f a13n-service.yaml ps -a` y `docker compose -f a13n-service.yaml logs service`. Service tiene que acabar la migración y quedar listo.                                                                                      |
| La comprobación de disponibilidad incluye `"degraded":["redis"]` | Comprueba el contenedor de Redis y su conexión. Service sigue disponible, aunque la aceleración que depende de Redis esté degradada.                                                                                                                |
| Console te pide que inicies sesión                               | El despliegue ya está inicializado. Usa la cuenta que registraste; reiniciar no la restablece.                                                                                                                                                      |
| El modelo no responde                                            | Comprueba la clave del proveedor, el ID del modelo en el proveedor, la API seleccionada y el acceso de la cuenta. Si el endpoint usa HTTP sin cifrar, comprueba que su [origen esté autorizado](configuration.md#outbound-requests) explícitamente. |

## Despliega Service

En un despliegue compartido, configura la URL pública y el acceso antes de exponer Service. Proporciona PostgreSQL, Redis, almacenamiento de objetos compartido y una clave de cifrado, tal como se indica en [Infraestructura necesaria](configuration.md#required-infrastructure).

Elige una guía de despliegue:

- [Un solo host con Docker Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#single-host-deployment-with-native-docker): ejecuta todos los servicios en un mismo equipo y usa su Docker Engine para los entornos.
- [Kubernetes con Helm](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes): ejecuta Deployments separados para el plano de control y los workers, con un Job de migración. La guía incluye valores para un clúster local de kind.

Service se distribuye como paquete de Python `a13n-service`, como imagen `ghcr.io/converge-ai-labs/a13n-service` para `linux/amd64` y `linux/arm64`, y como chart de Helm `oci://ghcr.io/converge-ai-labs/charts/a13n-service`. Sigue la guía elegida hasta que `/readyz` indique que está listo.

## Inicializa un despliegue compartido

Usa `bootstrap` para crear la cuenta de administrador antes de permitir que otras personas accedan a un despliegue sin inicializar. En el despliegue de Compose anterior, espera a que Service arranque y ejecuta lo siguiente desde el directorio que contiene su archivo YAML:

```sh
docker compose -f a13n-service.yaml exec service \
  a13n-service --config /app/service.toml bootstrap --email admin@example.com
docker compose -f a13n-service.yaml restart service
```

Sustituye `admin@example.com` por tu correo electrónico. El comando solicita una contraseña y muestra en JSON los ID de la organización, el espacio de trabajo y el usuario. Al reiniciar se preparan los valores predeterminados del espacio de trabajo creado con `bootstrap` desde la CLI. Si usas otro tipo de despliegue, ejecuta el mismo comando `a13n-service` dentro del contenedor de Service configurado y programa su siguiente arranque con las herramientas de ese despliegue.

Inicia sesión en la URL pública configurada y [agrega un modelo](#add-a-model). Las solicitudes de autenticación del navegador usan el origen público de Service. Si la URL pública usa una dirección de loopback, `localhost` y `127.0.0.1` son intercambiables.
