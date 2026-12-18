---
title: Dónde ejecutan los agentes sus comandos
description: Entornos de ejecución, aislamiento mediante sandbox y ventajas y desventajas de ejecutar los comandos junto con el agente o en un entorno separado.
date: '2026-11-11'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

Un usuario le pide a un agente que analice un archivo CSV. El agente inspecciona el archivo, instala las bibliotecas de Python que necesita, ejecuta un script de análisis y devuelve un gráfico.

Es un flujo de trabajo habitual, pero quien desarrolla la aplicación debe tomar una decisión: ¿dónde se ejecutan esos comandos? ¿En el servidor donde se ejecuta el agente, en un sandbox separado o en el equipo del usuario?

Esa decisión determina a qué datos pueden acceder los comandos, cuánto daño puede causar un error y qué ocurre con los archivos y los procesos al terminar la tarea.

## ¿Qué es un entorno de ejecución?

El modelo solicita llamadas a herramientas para llevar a cabo una tarea. El runtime del agente ejecuta esas llamadas y le devuelve los resultados al modelo. Las herramientas necesitan recursos de cómputo y almacenamiento: las CPU ejecutan scripts y procesan datos, y el sistema de archivos guarda los archivos de entrada, los programas y los resultados. Estos recursos permiten que un agente realice tareas como analizar datos, modificar código y generar gráficos.

Llamamos **entorno de ejecución**, o simplemente **entorno**, al destino donde el agente lee y escribe archivos, ejecuta programas o interactúa con un escritorio. Puede ser un equipo local, un contenedor Docker, una máquina virtual en la nube o el equipo de un usuario al que se accede por red.

Para analizar el CSV, el entorno determina dónde están los datos, qué versiones de Python y sus bibliotecas están disponibles y dónde se guarda el gráfico. En las tareas de programación, también contiene el código fuente, las herramientas de compilación y los servicios en segundo plano.

![Un agente solicita el análisis de un CSV. El entorno de ejecución usa la CPU para ejecutar Python y un sistema de archivos para guardar los datos de entrada, el script y el gráfico generado.](environment-capabilities.svg "Figura 1. El entorno aporta los recursos de cómputo y almacenamiento para la tarea. La interfaz que se muestra no implica que la ejecución tenga que ser remota.")

Cuando las tareas requieren instalar dependencias, iniciar servicios o reutilizar archivos en una ejecución posterior, la aplicación debe tomar más decisiones: cómo preparar el entorno, qué tareas pueden compartirlo y qué conservar o limpiar después.

## ¿Qué debe restringir un entorno?

Un entorno de ejecución le da al agente los recursos necesarios para trabajar con datos y generar resultados. La siguiente pregunta es cuánto acceso conceder: qué recursos puede usar el agente, qué operaciones puede realizar y a qué pueden afectar esas operaciones.

Las tareas de confianza en un equipo personal requieren restricciones distintas de las que necesita un servidor compartido que procesa tareas de varios usuarios.

La seguridad es lo primero, incluido el efecto que pueden tener los errores en el sistema anfitrión y en otras tareas. Un comando de borrado con una ruta incorrecta puede eliminar archivos de otro proyecto. El contenido no confiable también puede inducir al agente a acceder a datos ajenos a la tarea. Si los comandos se ejecutan con la misma cuenta del sistema operativo que el servicio de la plataforma, podrían acceder a la configuración del servicio, a credenciales o a archivos de otros usuarios. Por eso, la aplicación debe especificar a qué directorios y destinos de red se puede acceder y qué credenciales necesita realmente la tarea.

El consumo de recursos también debe tener límites. Un programa puede generar procesos sin parar, agotar la memoria o llenar el disco con registros. Sin límites, una sola tarea puede interrumpir el runtime del agente y afectar a otros agentes o servicios que se ejecutan en el mismo equipo.

Las dependencias y los ciclos de vida plantean otros problemas. Dos tareas pueden necesitar versiones distintas de una biblioteca de Python y un cambio de configuración del sistema para una tarea puede hacer que otra deje de funcionar. Los entornos separados facilitan la instalación independiente de dependencias, la limpieza al terminar una tarea y la posibilidad de empezar de nuevo con un entorno limpio.

Un sandbox puede hacer cumplir estas restricciones. Limita los recursos a los que puede acceder un programa y las operaciones que puede realizar, de modo que reduce su impacto en el sistema anfitrión y en otras tareas. Puede limitar el acceso al directorio de la tarea, restringir los destinos de red y poner límites al uso de memoria y CPU. Se pueden usar contenedores, máquinas virtuales y mecanismos de aislamiento del sistema operativo para crear sandboxes con distintas garantías de aislamiento y seguridad.

El entorno de ejecución indica dónde se ejecuta un programa y qué recursos están disponibles. El sandbox define cómo se aíslan y se restringen esas operaciones. Un entorno puede usar directamente el equipo local o funcionar dentro de un sandbox.

Las garantías dependen de los mecanismos de aislamiento y de su configuración. Un contenedor con privilegios excesivos o con permisos de escritura en directorios importantes del sistema anfitrión todavía puede afectar a ese sistema. Al usar un sandbox, hay que decidir explícitamente qué aísla y qué permite.

## Tres opciones de despliegue

Una vez definidas las capacidades y restricciones necesarias, la siguiente decisión es cómo desplegar el runtime del agente y el entorno donde ejecuta los comandos. Hay tres configuraciones habituales: ejecutar los comandos directamente en el equipo que aloja al agente, poner cada ejecución del agente y sus comandos en un mismo sandbox, o conectar el runtime a un entorno separado. Cada opción ofrece un equilibrio distinto en cuanto a permisos, gestión de recursos, ciclos de vida y costo de comunicación.

![Tres configuraciones: dos agentes que ejecutan comandos directamente en un mismo equipo, cada agente y sus comandos en un sandbox distinto dentro de un mismo equipo, y un runtime conectado a un entorno de ejecución separado.](deployment-options.svg "Figura 2. Tres formas de desplegar el runtime del agente y sus comandos. Un entorno de ejecución separado puede estar en el mismo equipo o en otro. El aislamiento depende de su configuración.")

### Ejecutar los comandos directamente en el equipo que aloja al agente

La implementación más sencilla permite que el runtime del agente inicie procesos hijo en el mismo equipo donde se ejecuta.

Esta opción funciona bien para las herramientas locales. Los archivos del proyecto y el software de desarrollo ya están en el equipo del usuario, de modo que los comandos pueden usarlos directamente. No hace falta sincronizar archivos ni establecer una conexión remota. Las tareas de confianza y los primeros prototipos requieren poca configuración.

La desventaja es que los comandos podrían acceder a recursos de los que depende el propio runtime del agente. Si ambos se ejecutan con la misma cuenta y sin restricciones adicionales, un comando podría modificar los archivos del runtime o leer credenciales a las que no debería tener acceso. Un consumo excesivo de recursos también puede impedir que el runtime siga funcionando.

La idoneidad de la ejecución directa depende del nivel de confianza de la tarea, de los permisos de la cuenta y de los demás usos del equipo. El trabajo interactivo en un equipo personal de desarrollo requiere restricciones distintas de las de un servicio que usan muchas personas.

### Ejecutar cada agente y sus comandos en un mismo sandbox

Otra opción es preparar un sandbox para cada ejecución del agente y alojar en él tanto el runtime como los comandos que este inicia.

Así, cada tarea tiene un despliegue autónomo. Los programas, las dependencias y los archivos están en un mismo entorno, e iniciar un comando no requiere una llamada de red. Si se configura bien el aislamiento, los cambios que haga una instancia pueden quedar confinados a ella. Al terminar la tarea, se puede eliminar el entorno completo.

El sandbox separa principalmente esa instancia de los sistemas externos. Dentro del sandbox, los comandos que comparten permisos y recursos con el runtime del agente todavía pueden modificar sus archivos, leer las credenciales a las que tiene acceso o agotar su memoria. Proteger el runtime requiere separar también los permisos y los recursos dentro del sandbox.

Sus ciclos de vida también están estrechamente ligados. Si se detiene o se reconstruye el sandbox, se detiene el agente que se ejecuta dentro. Para conservar los archivos de trabajo o reanudar el agente, hay que prever mecanismos de almacenamiento y recuperación. También hay que poner a disposición de cada instancia las dependencias del runtime del agente y mantenerlas.

Esta suele ser una opción sencilla para las tareas independientes y de corta duración que se pueden desplegar y eliminar como una unidad. Algunas aplicaciones también necesitan aislar el propio runtime del agente, por ejemplo, cuando carga código de extensiones que proporcionan los usuarios.

### Separar el runtime del agente de su entorno de ejecución

Una tercera opción es que el runtime acceda a un entorno de ejecución separado mediante una interfaz. El runtime y el entorno pueden ejecutarse en espacios aislados dentro del mismo equipo o en equipos distintos.

Así se puede gestionar cada parte por separado. El script de análisis se ejecuta en un entorno restringido, mientras que el runtime del agente conserva las capacidades que necesita para llamar a los modelos, registrar el estado de la tarea y procesar la entrada del usuario. El entorno de ejecución recibe solo el acceso que requiere la tarea.

Los archivos y los entornos también pueden mantenerse disponibles después de que termine una ejecución del agente. Tras un reinicio, el runtime puede volver a conectarse a un destino que siga existiendo. El directorio de trabajo puede quedar disponible para otras tareas cuando termine la actual.

La relación entre agentes y entornos no tiene por qué ser uno a uno. Un agente puede usar varios entornos, por ejemplo, para ejecutar código en un sandbox en la nube mientras lee material autorizado del equipo de un usuario. Varios agentes autorizados también pueden usar el mismo entorno al mismo tiempo y compartir los archivos del proyecto, las dependencias y los servicios. Un agente puede analizar los registros de las pruebas mientras otro examina el código correspondiente, sin que cada uno necesite una copia completa del entorno. Aun así, hay que coordinar los cambios simultáneos para evitar que los agentes sobrescriban los archivos de los demás.

Estas capacidades requieren trabajo de ingeniería adicional. Se necesitan conexiones entre ambas partes, autenticación, transferencia de archivos y mecanismos para gestionar las interrupciones de la comunicación.

En particular, **que no llegue un resultado no significa que el comando no se haya ejecutado.** Puede que un comando haya modificado un archivo antes de que fallara la conexión al devolver el resultado. Tras reconectarse, la aplicación debe consultar los registros de ejecución o comprobar el estado real antes de decidir qué hacer. No puede limitarse a repetir todas las llamadas interrumpidas.

La separación por sí sola no garantiza la seguridad ni la recuperación. El entorno necesita restricciones de acceso adecuadas y hay que guardar el estado del agente. Que los procesos sigan ejecutándose tras una desconexión y que se pueda volver a leer su salida también son decisiones de diseño de la implementación del entorno.

Estas son las principales ventajas y desventajas:

| Configuración                                 | Ventaja principal                                                     | Costo principal                                                                        |
| --------------------------------------------- | --------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| Ejecutar directamente en el sistema anfitrión | Acceso sencillo a los archivos y al software existentes               | Los comandos pueden afectar al sistema anfitrión y a otras tareas                      |
| Poner el agente y los comandos en un sandbox  | El entorno completo de la tarea se despliega y se elimina como unidad | Hay que evitar interferencias internas; los ciclos de vida están estrechamente ligados |
| Separar el runtime del entorno                | Control independiente de permisos, recursos y ciclos de vida          | Más trabajo de comunicación, autenticación y gestión de fallos                         |

El grado de aislamiento depende tanto de la configuración del entorno como del lugar donde se despliegan los componentes. La configuración adecuada depende del nivel de confianza de la tarea, de dónde están los datos, de qué se necesita conservar y de la complejidad operativa que la aplicación pueda asumir.

## Cómo gestiona a13n los entornos de ejecución

En a13n, los [entornos de ejecución](/docs/environments/) son recursos que se pueden seleccionar y gestionar de forma independiente. Una aplicación puede usar directamente un entorno local o conectarse a un contenedor, a un sandbox en la nube o a un dispositivo remoto que ya exista, como el equipo de un usuario. Los comandos se pueden ejecutar de forma local y las ejecuciones del agente pueden reutilizar un sandbox existente.

Distinguimos entre gestionar un entorno y usarlo. Crear, iniciar, detener, renovar y destruir un destino son responsabilidades de gestión de recursos. Leer y escribir archivos o ejecutar comandos en un destino seleccionado son capacidades de ejecución.

Esta distinción hace explícitos los ciclos de vida. Al cerrar una conexión de ejecución se liberan la conexión y los recursos de ejecución que tiene asociados. El destino se conserva.

![La ejecución A del agente se desconecta, pero se conservan el entorno y sus archivos. Más adelante, la ejecución B vuelve a conectarse para reutilizarlos.](environment-lifecycle.svg "Figura 3. Cuando se configura la retención, el entorno puede seguir disponible una vez que termina una ejecución del agente. Mantener los procesos en marcha y restaurar el estado del agente requieren mecanismos aparte.")

Un entorno puede usarse sin quedar vinculado de forma permanente a una instancia del agente. Una tarea puede usar un entorno dedicado, una ejecución posterior puede reutilizar uno existente y varios agentes autorizados pueden compartir un entorno para colaborar.

Volvamos al ejemplo del CSV. Una aplicación local puede leer el archivo que selecciona el usuario. Un servicio compartido puede guardarlo en un sandbox con restricciones. Cuando los datos deben permanecer en el dispositivo del usuario, la aplicación puede conectarse al dispositivo y realizar las operaciones allí, pero también debe controlar qué se devuelve: un agente remoto puede solicitar el contenido de un archivo, y los resultados de las herramientas pueden enviar ese contenido o los resultados del análisis a la nube. Restringir los datos que se devuelven es un requisito aparte.

Sigue con [cómo usan los agentes los entornos de ejecución](/blog/es/how-agents-use-execution-environments/) para ver cómo Harness selecciona un destino, llama a sus herramientas y recibe los resultados.
