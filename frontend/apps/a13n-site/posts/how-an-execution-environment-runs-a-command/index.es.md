---
title: Cómo se ejecuta un comando en un entorno de ejecución
description: Sigue un script de Python desde la llamada a una herramienta de Harness hasta que se convierte en un proceso en ejecución. Descubre cómo envd captura su salida y qué se conserva al cerrar la sesión.
date: '2026-11-24'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

En el [artículo anterior](/blog/es/how-agents-use-execution-environments/), el modelo inspeccionó un CSV de ventas y escribió un script para calcular el total de ventas de cada mes. Luego Harness ejecutó `python analyze.py` en `/workspace`. El script tarda unos minutos. Mientras tanto, el modelo puede comprobar los requisitos del informe y recuperar el gráfico más tarde.

Iniciar el script y consultar el resultado son dos llamadas a herramientas distintas. Mientras el modelo lee la plantilla del informe, ¿quién sigue la ejecución de Python en el equipo de destino y recoge su salida? En este ejemplo, esa es la función de envd.

## ¿Por qué hace falta envd?

Tanto los datos de ventas como el script de análisis están en `/workspace` en el equipo de destino. Harness necesita leer los archivos e iniciar Python en ese equipo, y recuperar los resultados. [Envd](/docs/a13n-envd/), el servicio de ejecución de a13n, se ejecuta en el equipo de destino o dentro del sandbox. Le proporciona a Harness una interfaz común para trabajar con archivos y procesos en distintos equipos.

Para elaborar el informe de ventas, envd cumple cuatro funciones.

- **Leer y escribir archivos.** Harness puede usar envd para leer el encabezado de `sales.csv`, guardar el script del modelo como `analyze.py` y recuperar el `chart.png` resultante.
- **Iniciar y gestionar procesos.** envd inicia el comando en el directorio de trabajo solicitado. Harness puede consultar el estado de un proceso en segundo plano, esperar a que termine o pedirle a envd que lo detenga si se cancela la tarea.
- **Capturar la salida del comando.** envd registra por separado la salida estándar y la salida de error estándar. El modelo puede volver para leer los mensajes de progreso del script o averiguar por qué falló Python.
- **Gestionar las sesiones y sus recursos.** envd lleva un registro de los procesos y de la salida de cada sesión de ejecución. Cuando una sesión se cierra o caduca, envd detiene los procesos que siguen en ejecución y elimina sus registros de comandos y su salida temporal.

![envd vincula los archivos del espacio de trabajo, un comando de Python en ejecución, dos flujos de salida separados y la sesión a la que pertenecen los recursos temporales.](envd-capabilities.svg "Figura 1. Qué gestiona envd en el equipo de destino durante el análisis de ventas.")

Una **sesión de ejecución** agrupa operaciones de un mismo titular, normalmente a lo largo de una o más ejecuciones del agente en el mismo hilo. Cada sesión tiene un directorio de trabajo predeterminado y mantiene un registro de los procesos que inicia y de la salida que generan.

Cada vez que se ejecuta el agente se inicia una **ejecución**, que puede incluir varias llamadas a herramientas. Una sesión puede abarcar varias ejecuciones. Cuando una ejecución termina normalmente, Harness deja de usar la sesión y envd puede mantenerla disponible. Si se cierra la sesión de forma explícita o se deja que caduque, se limpian todos los recursos de la sesión.

## ¿Cómo llega a envd una llamada a una herramienta?

Una forma de ejecutar envd es como servidor HTTP. Cuando el modelo solicita ejecutar un comando, Harness verifica que el entorno actual lo permita. El adaptador del entorno usa entonces el cliente de envd para enviar una solicitud HTTP con el identificador de la sesión. envd usa ese identificador para localizar la sesión, inicia allí el comando y envía el resultado en la respuesta HTTP.

![Harness comprueba el acceso a la shell y envía process.start por HTTP. Antes de iniciar el comando, envd lo registra en la sesión junto con las dos tuberías de salida. Luego devuelve un identificador.](command-request.svg "Figura 2. Inicio de Python en segundo plano. El proceso y su salida quedan asociados a la sesión antes de que el programa empiece a ejecutarse.")

En un mismo equipo, Harness y envd también pueden comunicarse mediante la entrada y la salida estándar. Un equipo remoto puede abrir una conexión WebSocket inversa para recibir solicitudes. Los tres transportes admiten las mismas operaciones para iniciar comandos y consultar el estado de los procesos.

## ¿Cómo se convierte un comando en un proceso?

envd prepara el comando con el directorio de trabajo y la configuración de la shell que indica la solicitud. El directorio de trabajo determina cómo se resuelven las rutas relativas. Python busca `analyze.py` en `/workspace`. Cuando el script llama a `open("sales.csv")`, abre `/workspace/sales.csv`.

Antes de que la shell ejecute el comando, envd comprueba que se pueda acceder al directorio y que haya capacidad para otro proceso. Registra la ejecución en la sesión, reserva espacio para la salida estándar y la salida de error estándar, y conecta una tubería a cada flujo. La shell ya puede iniciar Python, que lee el CSV y suma las ventas.

Ese orden importa incluso si el script solo se ejecuta durante una fracción de segundo. Si no está instalada la biblioteca que genera el gráfico, Python podría terminar en el primer `import`. En ese momento, envd ya está siguiendo el proceso y leyendo su salida, por lo que Harness puede obtener tanto el código de salida como el error que indica qué biblioteca falta.

## ¿Quién se encarga de un proceso en segundo plano?

envd puede ejecutar un comando en primer plano o iniciarlo en segundo plano. Una llamada en primer plano espera a que termine el comando y devuelve su estado y su salida. Una llamada en segundo plano devuelve un identificador del proceso en cuanto envd confirma que el programa se ha iniciado. Las dos modalidades permiten ejecutar el mismo comando en el mismo directorio. En ambos casos, envd hace el seguimiento del proceso.

Supongamos que la llamada a la herramienta devuelve el control mientras Python sigue sumando las ventas de enero. El modelo puede usar una herramienta de archivos para comprobar en qué moneda deben expresarse los valores según la plantilla del informe. Cuando el modelo llama después a la herramienta de espera, Harness usa el identificador para localizar esa misma ejecución. Si el script sigue en marcha, Harness puede esperar a que termine. Una vez que termina, Harness puede recuperar el estado de salida y la salida del comando.

## ¿Adónde va la salida mientras el modelo se ocupa de otra cosa?

Supongamos que el script imprime un mensaje de progreso cada vez que termina de procesar un mes. Aunque Harness esté ocupado en otra parte, envd sigue leyendo la salida estándar y la salida de error estándar, y va agregando los datos de cada flujo a su propio archivo temporal. Las tuberías del sistema operativo tienen una capacidad limitada. Si nadie lee de una tubería y esta se llena, Python puede quedar bloqueado en el siguiente intento de escritura. Al leer de las tuberías a medida que el script se ejecuta, envd permite que siga avanzando.

![Dos mensajes de progreso de nueve bytes en stdout y un flujo stderr vacío. Harness puede leer el segundo mensaje desde la posición nueve, mientras que la posición de lectura de stderr sigue en cero.](command-output.svg "Figura 3. La segunda lectura de stdout continúa en la posición nueve, justo después del primer mensaje y su salto de línea.")

Harness puede leer un fragmento de la salida guardada, registrar la posición en la que quedó y retomar la lectura desde ahí. Cuando la salida es breve, normalmente basta con la vista previa que se devuelve al terminar el comando. Si un mensaje de error es más largo, Harness puede seguir leyendo. Cada flujo tiene un límite de tamaño. Si alguno lo supera, envd termina el comando, conserva los bytes que ya había guardado y marca la salida como incompleta.

## ¿Qué se conserva cuando termina el script?

Cuando el script termina correctamente, Harness puede recuperar el código de salida, leer el registro y usar una herramienta de archivos para abrir `/workspace/chart.png`. El código de salida le dice a Harness cómo terminó el comando. El registro ayuda a diagnosticar problemas con los datos. El gráfico es el archivo que pidió el usuario.

Los registros de los procesos y los de su salida siguen disponibles para su inspección una vez que termina el comando. Quien hizo la llamada puede liberar esos recursos cuando ya no los necesite. envd también elimina periódicamente los registros de ejecuciones completadas que llevan tiempo sin usarse. Si queda poca capacidad, envd elimina primero el historial que se puede descartar. Si aun así no libera suficiente espacio, rechaza el inicio del nuevo comando y permite que los procesos que funcionan con normalidad sigan su curso.

Si se produce una desconexión breve mientras Python genera el gráfico, el script puede seguir ejecutándose. Mientras la sesión original siga siendo válida, Harness puede reconectarse y comprobar si Python sigue trabajando o si ya guardó el archivo.

Cuando la aplicación cierra la sesión o esta caduca, envd empieza a detener los procesos que aún gestiona y a eliminar sus registros y su salida temporal. Si el gráfico se guardó en un directorio de trabajo persistente, se conserva tras la limpieza de la sesión. El tiempo que permanece disponible depende del ciclo de vida del almacenamiento que usa ese directorio.

![El modelo lee la plantilla del informe mientras Python agrega las ventas. Más tarde, Harness comprueba el gráfico. Al cerrar la sesión se eliminan el registro del proceso y los registros de salida, mientras que el gráfico permanece en el almacenamiento persistente.](background-lifetime.svg "Figura 4. La llamada a la herramienta devuelve el control, Python termina y la sesión se cierra en tres momentos distintos del mismo análisis.")
