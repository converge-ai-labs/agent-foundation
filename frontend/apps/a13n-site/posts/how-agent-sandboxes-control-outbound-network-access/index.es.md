---
title: Cómo los sandbox de agentes controlan el tráfico saliente
description: Sigue una carga por HTTPS a través de envd para ver cómo un espacio de nombres de red de Linux, el DNS de la sesión y un proxy en Rust aplican la lista de dominios permitidos del sandbox.
date: '2026-11-27'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

En el [artículo anterior](/blog/es/how-an-execution-environment-runs-a-command/), envd inició `python analyze.py` en un entorno de ejecución. Python leyó los registros de ventas, sumó los importes por mes y guardó el gráfico en `/workspace/chart.png`. Pudo hacerlo todo sin conexión.

Ahora el usuario le pide al agente que suba el gráfico al servicio de informes de la empresa. Supongamos que el nombre público del host es `reports.example.com`. Cuando Python intenta conectarse por HTTPS, ¿quién decide si se permite la conexión?

## ¿Por qué restringir el tráfico saliente de un sandbox?

El gráfico contiene un total por mes. El script que lo generó puede leer los datos de cada venta. Un error en el código de carga o una biblioteca de terceros que se conecte a otro servicio podrían enviar registros privados a un destino que el usuario nunca autorizó.

Antes de iniciar Python, Harness puede comprobar si el agente tiene permiso para ejecutar un comando. Sin embargo, una vez en marcha, el proceso establece sus propias conexiones de red. La línea de comandos `python analyze.py` nos dice poco sobre los servicios a los que se conectará el script. Una **política de tráfico saliente** permite a la aplicación especificar a qué destinos pueden acceder los procesos del entorno.

Para esta tarea, la aplicación puede conceder acceso únicamente al servicio de informes. Eso limita quién puede recibir la carga. El script sigue siendo responsable de elegir el archivo correcto.

## ¿Qué políticas de tráfico saliente admite envd?

Si estás evaluando dónde ejecutar un sandbox, empieza por los [entornos de ejecución](/docs/environments/). La [documentación de Envd](/docs/a13n-envd/) explica cómo se conecta el runtime al sandbox que aplica la política de red.

Al abrir una sesión de ejecución, la aplicación elige un modo de red dentro de los límites del despliegue. Ese modo se aplica a los scripts y a sus procesos secundarios durante toda la sesión.

| Modo         | Acceso a la red                                           | Cuándo usarlo                                                                                      |
| ------------ | --------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| `deny`       | La sesión no tiene ruta hacia destinos externos.          | Para generar el gráfico en local.                                                                  |
| `controlled` | envd contrasta los destinos con la política de la sesión. | Para subir el gráfico a un servicio autorizado.                                                    |
| `inherit`    | La sesión usa el acceso a la red que ya tiene su entorno. | Para conservar las restricciones del despliegue, como las reglas `allow_out` de un sandbox de E2B. |

En modo `controlled`, hay dos formas de especificar los destinos. Supongamos que tanto el servicio de informes como el sitio de documentación tienen nombres de host públicos:

- **`public`** permite que el script se conecte por nombre a ambos sitios y a otros servicios públicos sin tener que enumerarlos de antemano. Todas las direcciones que se obtengan al resolver un nombre de host deben ser públicas.
- **`allowlist`** solo permite los destinos de la lista. Si la lista contiene únicamente `reports.example.com`, se permite subir el gráfico y se deniega la conexión al sitio de documentación. Los nombres de host deben coincidir exactamente, sin comodines, y se aplica la misma comprobación de direcciones públicas.

Si un script se conecta directamente a una dirección IP numérica, esa IP pública debe figurar explícitamente en la lista de destinos permitidos. Para subir nuestro gráfico, basta con el nombre de host del servicio de informes.

## ¿Cómo controla envd las conexiones de un proceso del sandbox?

El script usa una biblioteca HTTP de Python. El código de carga no llama a envd. ¿Cómo se aplica entonces la política?

En los despliegues Linux que admiten el control de tráfico saliente, envd ejecuta los procesos de la sesión en un **espacio de nombres de red** privado. Para esta carga por HTTPS, las reglas de **nftables** de ese espacio redirigen la conexión TCP saliente a un puerto de escucha local. El intermediario de envd, un proxy escrito en Rust que se ejecuta en la misma máquina, acepta la conexión y puede abrir otra hacia un destino autorizado.

![Python y nftables se ejecutan dentro del espacio de nombres de red de la sesión. El intermediario de envd se ejecuta en el mismo host del sandbox y se conecta al servicio externo de informes.](connection-path.svg "Figura 1. La carga por HTTPS cruza el límite de red de la sesión antes de llegar al intermediario.")

Las mismas reglas se aplican si el script cambia de biblioteca HTTP o inicia un proceso secundario para subir el archivo. Pero el proxy acepta una conexión TCP dirigida a una IP y la lista de destinos permitidos especifica un dominio. ¿Cómo sabe el proxy qué nombre solicitó el script?

## ¿Para qué sirve un servidor DNS propio de la sesión?

Quien configura la carga conoce el servicio de informes como `reports.example.com`. Ese nombre puede mantenerse aunque el servicio cambie de IP. A la inversa, dos sitios pueden compartir una IP pública, así que la dirección por sí sola le dice poco al proxy sobre qué sitio autorizó el usuario.

envd proporciona su propio servicio DNS a las sesiones con tráfico controlado. Cuando Python consulta el nombre de host del servicio de informes, el DNS de la sesión comprueba primero si está permitido. Si lo está, el DNS asigna una dirección **dentro de la sesión**, registra a qué nombre de host corresponde y devuelve la dirección a Python. Si el nombre no figura en la lista de destinos permitidos, la consulta se deniega en este punto.

![El servicio DNS comprueba reports.example.com y le asigna una dirección local de la sesión.](session-dns.svg "Figura 2. El DNS de la sesión mantiene la asociación entre el nombre de host y la dirección que entrega a Python.")

Python se conecta entonces a la dirección que recibió. El intermediario puede recuperar el nombre de host solicitado a partir de esa asociación. Cuando está listo para abrir la conexión con el servicio de informes, resuelve el nombre para obtener la dirección pública real.

## ¿Cómo aplica el proxy de Rust la lista de dominios permitidos?

Sigamos el recorrido de la carga por tres comprobaciones:

1. **¿Cuál era el destino original de esta conexión TCP?** Al aceptar la conexión redirigida, el intermediario lee la IP y el puerto de destino originales mediante la opción de socket de Linux `SO_ORIGINAL_DST`. Para esta carga, el puerto es el 443. El intermediario usa la IP para recuperar `reports.example.com` de la tabla de correspondencias del DNS de la sesión y luego comprueba si el nombre de host figura en la lista vigente de destinos permitidos.
2. **¿La solicitud HTTP indica el mismo sitio?** Tras negociar la conexión TLS con el script, el intermediario lee el encabezado HTTP `Host`. Lo compara con el nombre obtenido a partir de la IP de destino original. En este caso, tanto `Host: reports.example.com` como `Host: reports.example.com:443` coinciden. Si la solicitud indica otro sitio, se rechaza.
3. **¿A qué direcciones se resuelve ahora el nombre de host?** El propio intermediario resuelve el nombre. Si alguna respuesta contiene una dirección que no es pública, rechaza la conexión. De lo contrario, se conecta mediante una dirección validada, verifica el certificado TLS del servicio de informes y reenvía la carga.

![El intermediario compara el nombre de host obtenido del destino TCP con el encabezado HTTP Host antes de abrir una conexión con el servicio.](broker-checks.svg "Figura 3. La tabla de correspondencias del DNS de la sesión y la solicitud HTTP aportan dos fuentes independientes para identificar el nombre de host.")

## ¿Puede la aplicación revocar el acceso durante una carga?

Supongamos que el usuario decide dejar de compartir el gráfico mientras se está subiendo. La aplicación puede quitar el nombre de host del servicio de informes de la lista de destinos permitidos de la sesión. envd rechazará las conexiones nuevas a ese destino y cerrará las conexiones existentes afectadas por el cambio. Python puede seguir trabajando en el informe local. Los bytes que el servicio de informes ya haya recibido permanecerán allí.

El permiso se ajusta a la tarea: el gráfico puede generarse sin conexión, la aplicación puede conceder acceso a un único sitio para subirlo y puede revocar ese acceso cuando se deje de compartir.
