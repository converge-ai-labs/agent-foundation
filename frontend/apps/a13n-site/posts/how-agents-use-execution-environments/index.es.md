---
title: Cómo usan los agentes los entornos de ejecución
description: Cómo combina Harness el contexto del entorno, las herramientas y los resultados de la ejecución para que los agentes puedan trabajar con archivos, ejecutar programas y completar tareas.
date: '2026-11-17'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

Un usuario le pide a un agente que analice un archivo CSV, identifique las tendencias mensuales de ventas y genere un gráfico. En el [artículo anterior](/blog/es/where-agents-run-their-commands/), vimos dónde puede hacerse ese trabajo: en el equipo local, en un sandbox junto con el agente o en un entorno de ejecución separado.

Supongamos ahora que la aplicación ya ha seleccionado un entorno y ha colocado el CSV en su directorio de trabajo. ¿Cómo lo usa el agente en la práctica?

El modelo necesita saber dónde está el archivo y qué operaciones tiene a su disposición. También necesita herramientas para leer y escribir archivos, ejecutar programas y recuperar los resultados.

En [a13n Harness](/docs/a13n-harness/), intervienen tres elementos: el contexto le indica al modelo qué entornos están disponibles, las herramientas definen las operaciones permitidas y Harness envía las llamadas a herramientas al entorno seleccionado para que se ejecuten allí.

## Qué información recibe el modelo de Harness

Harness proporciona al modelo lo necesario para actuar: el contexto del entorno y las herramientas.

El contexto del entorno describe a qué puede acceder la ejecución actual: los nombres de los entornos, sus rutas raíz, el entorno predeterminado, las operaciones permitidas y la disponibilidad conocida. El contexto se genera a partir del conjunto actual de entornos y se actualiza cuando ese conjunto cambia.

Las definiciones de las herramientas describen las operaciones y sus parámetros. Los conjuntos de herramientas también incluyen instrucciones: cómo se selecciona un entorno a partir de una ruta, cómo se lee un archivo y cómo se espera a que termine un comando o se consulta su salida. Las herramientas de archivos, de shell y de escritorio incluyen instrucciones específicas para sus operaciones.

Para la tarea del CSV, el usuario o la aplicación indica cuál es el archivo de entrada. El contexto le dice al modelo qué entornos están disponibles y cómo referirse a ellos. Las herramientas de archivos y de comandos proporcionan las operaciones necesarias para leer los datos y ejecutar el análisis.

![El contexto y las herramientas de Harness conectan el modelo con el entorno seleccionado.](context-tools-execution.svg "Figura 1. Harness proporciona el contexto y las herramientas, envía las operaciones al entorno y devuelve la información de la ejecución.")

## ¿Por qué combinar el acceso a la shell con herramientas específicas?

Una de las primeras decisiones es si se le da al modelo acceso solo a la shell o si se complementa ese acceso con herramientas específicas.

- **Solo la shell.** El modelo usa comandos para leer archivos, editar código y ejecutar programas. Hay menos interfaces de herramientas y los programas de línea de comandos existentes ofrecen mucha flexibilidad. El modelo también debe construir los comandos y encargarse de los argumentos, los caracteres de escape y los formatos de salida. Los permisos se complican: para permitir solo la lectura de archivos, por ejemplo, hay que limitar lo que los comandos de la shell pueden hacer en la práctica.
- **Shell y herramientas específicas.** Una interfaz general para ejecutar comandos convive con operaciones específicas para leer archivos, editar texto y controlar procesos. El modelo puede indicar directamente una ruta, un intervalo de líneas o el texto que quiere reemplazar. La aplicación también puede conceder acceso por operación. A cambio, hay que mantener más herramientas y gestionar las funciones que se solapan para que siga siendo fácil elegir cuál usar.

Harness sigue el segundo enfoque. El acceso a la shell permite al modelo ejecutar scripts, invocar programas de línea de comandos y combinar operaciones. Las herramientas específicas ofrecen interfaces uniformes para tareas habituales como leer parte de un archivo, hacer una edición de texto precisa, esperar a que termine un proceso o interactuar con un escritorio.

Hay dos razones principales para esta elección. En primer lugar, con parámetros y resultados explícitos, el modelo puede expresar directamente lo que quiere hacer y Harness puede comprobar si tiene permiso para esa operación. En segundo lugar, cada tarea requiere distintas capacidades. Una aplicación puede ofrecer solo herramientas de lectura de archivos para una tarea de investigación y añadir acceso a la shell cuando haga falta ejecutar un script de análisis. Harness selecciona las herramientas disponibles en función de las capacidades del entorno, los permisos de cada operación y la configuración de la aplicación.

Para analizar el CSV, el modelo puede inspeccionar los datos y escribir un script con las herramientas de archivos, ejecutar Python desde la shell y luego usar las herramientas de procesos para seguir la ejecución y las de archivos para revisar el gráfico. El modelo utiliza las mismas interfaces tanto si el backend usa las API locales como si usa Docker o un proveedor como E2B, Modal o Daytona.

## Cómo llega una llamada al entorno correcto

La [documentación sobre entornos de ejecución](/docs/environments/) describe el ciclo de vida del destino que Harness selecciona para cada llamada.

Una vez que el modelo elige una herramienta y sus argumentos, Harness envía la llamada al entorno de ejecución correspondiente.

El primer paso es seleccionar el destino. La aplicación especifica a qué entornos puede acceder la tarea y Harness le proporciona al modelo sus nombres y rutas raíz. En las operaciones con archivos, el entorno se determina a partir de la ruta del archivo. Para los comandos se puede seleccionar mediante un directorio de trabajo o el nombre del entorno. Si no se indica ninguno de los dos, Harness usa el entorno predeterminado que haya configurado la aplicación.

A continuación, Harness comprueba que el entorno seleccionado permita la operación y prepara el entorno y la conexión si hace falta. Por ejemplo, cuando el modelo pide ejecutar un script en un directorio de trabajo, Harness comprueba que el entorno al que corresponde ese directorio permita ejecutar comandos. La conexión se puede establecer en el primer uso y se accede mediante las mismas interfaces a los entornos que ya están listos.

Por último, Harness envía la operación al backend. Un backend local puede llamar a las API del sistema operativo; uno remoto puede usar el SDK de un proveedor o un servicio de ejecución que se ejecute en el entorno de destino. En el entorno seleccionado se leen los archivos, se ejecutan los scripts y se guardan los gráficos. El estado y la salida llegan al modelo en el resultado de la herramienta.

El modelo elige las operaciones y sus argumentos. Harness selecciona el destino, verifica los permisos y envía la operación. El entorno de ejecución aporta los recursos de cómputo y almacenamiento.

## Cómo se devuelven los resultados y continúa la tarea

Un script de análisis puede terminar enseguida o tardar varios minutos. Los entornos de ejecución pueden admitir tanto la ejecución en primer plano como el inicio en segundo plano para adaptarse a distintas cargas de trabajo. Por ejemplo, el [SDK de E2B para JavaScript](https://github.com/e2b-dev/E2B/blob/main/packages/js-sdk/src/sandbox/commands/index.ts) ofrece ambas opciones:

- **Ejecución en primer plano.** La llamada espera a que termine el comando y devuelve el resultado. Es una opción práctica para operaciones cortas.
- **Inicio en segundo plano.** La llamada devuelve un identificador del comando mientras el programa sigue ejecutándose en el entorno. Quien hizo la llamada puede recibir los registros mediante funciones de devolución de llamada para la salida e invocar `wait()` para esperar a que termine y recuperar el resultado. Es una opción adecuada para tareas largas y para programas que deben seguir ejecutándose.

Harness pone estas capacidades a disposición del modelo mediante herramientas. Cuando el modelo llama a `shell_exec` en un entorno con control de procesos, Harness espera durante un intervalo inicial. Si el comando termina en ese plazo, devuelve el resultado. De lo contrario, devuelve una referencia de ejecución y el estado actual para que el modelo pueda hacer el seguimiento con herramientas como `shell_wait`. El modelo usa la misma herramienta para ejecutar el comando en ambos casos; no tiene que elegir de antemano un modo en segundo plano.

![Un comando breve devuelve el resultado final. Uno más largo devuelve una referencia mientras el mismo programa sigue ejecutándose.](command-waiting.svg "Figura 2. En entornos con control de procesos, shell_exec espera unos instantes antes de devolver un resultado final o una referencia de ejecución.")

Si el backend solo admite la ejecución en primer plano, la llamada subyacente espera a que termine el comando. Que el modelo tenga que esperar también depende de la política de ejecución de herramientas de la aplicación.

Así, los comandos breves pueden devolver un resultado en una sola llamada, mientras que los más largos quedan disponibles para su seguimiento. Si se permite la ejecución en paralelo, el agente puede avanzar en otras partes de la tarea que no dependan del comando mientras este se ejecuta.

Los resultados de las herramientas deben incluir tanto el estado de la ejecución como la salida. El estado le indica al modelo si un programa sigue en ejecución, si terminó o si falló. La salida contiene los resultados del análisis o los detalles del error. Juntos permiten decidir qué hacer después.

## De leer un CSV a entregar un gráfico

Veamos cómo encajan todas las piezas en la tarea original: analizar las ventas mensuales y generar un gráfico. Supongamos que la aplicación ha colocado `sales.csv` en el entorno seleccionado, ha indicado `/workspace/sales.csv` como ruta de entrada y ha concedido permisos para leer y escribir archivos, ejecutar comandos y controlar procesos.

1. **Proporcionar el contexto y las herramientas.** Harness le indica al modelo el nombre del entorno, su ruta raíz, las operaciones permitidas y su disponibilidad. También le proporciona las herramientas de archivos y de shell pertinentes, junto con sus instrucciones. El modelo puede identificar a qué entorno corresponde `/workspace` y cómo leer archivos, ejecutar comandos y seguir un proceso.

2. **Inspeccionar los datos y preparar un script.** El modelo usa una herramienta de archivos para leer el encabezado del CSV y algunas filas de muestra, y así confirma los nombres y formatos de los campos de fecha y ventas. Luego escribe `/workspace/analyze.py` para agrupar las ventas por mes y representar los resultados en un gráfico. El contenido de los archivos llega en los resultados de las herramientas; el contexto del entorno indica cómo acceder a ellos.

3. **Ejecutar en el entorno seleccionado.** El modelo llama a `shell_exec` con `/workspace` como directorio de trabajo y `python analyze.py` como comando. Harness selecciona el destino a partir de la ruta, verifica el permiso, prepara una conexión si hace falta y envía la llamada. El script usa la CPU del entorno para procesar los datos y su sistema de archivos para leer el CSV y guardar el gráfico.

4. **Seguir el estado de la ejecución.** Si el script termina rápido, el modelo recibe el resultado de inmediato. Si sigue en ejecución, Harness devuelve una referencia de ejecución y el modelo usa `shell_wait` para esperar y recuperar la salida. Si la ejecución indica que un campo tiene un formato no válido, el modelo puede inspeccionar los datos pertinentes, corregir el script y volver a ejecutarlo. Cada decisión se basa en el estado y la información devueltos.

5. **Revisar y entregar el resultado.** Una vez que el script termina correctamente, el modelo usa una herramienta de archivos para revisar el gráfico y comprobar que los meses, los valores y las etiquetas se ajusten a lo solicitado. Luego explica las tendencias de ventas y entrega el gráfico mediante la función de visualización o descarga de archivos de la aplicación.

![Un flujo numerado de análisis de un CSV que conecta el LLM, el contexto y las herramientas de Harness y el sandbox donde se ejecuta el script.](csv-workflow.svg "Figura 3. Del contexto a un gráfico verificado: las decisiones del modelo se convierten en llamadas a herramientas y los resultados de la ejecución orientan la siguiente decisión.")

En todo el proceso, el modelo elige qué hacer a continuación según la tarea y los resultados de la ejecución. Harness proporciona un contexto y unas herramientas uniformes, y envía las llamadas al entorno seleccionado. El entorno hace los cálculos y ejecuta las operaciones con archivos. El análisis se completa mediante esta secuencia de llamadas y resultados.

En este artículo vimos cómo se coordinan estas piezas desde el lado que hace las llamadas. En el próximo veremos qué ocurre dentro del entorno de ejecución: cómo recibe solicitudes, ejecuta comandos, gestiona su salida y administra los recursos que generan esas operaciones.
