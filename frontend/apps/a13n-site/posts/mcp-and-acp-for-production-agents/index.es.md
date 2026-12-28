---
title: MCP y ACP para agentes en producción
description: Conecta un servidor MCP en Python mediante stdio o Streamable HTTP, sigue el recorrido de los nombres de herramientas y las credenciales OAuth y aloja un agente de programación con el Agent Client Protocol.
date: '2026-12-18'
authors: [a13n team]
---

Un desarrollador le pide a un agente de programación que explique por qué falló una compilación. El agente necesita el registro de compilación, el árbol de código fuente y una forma de ejecutar una prueba. El mes que viene quieres cambiar de agente sin tener que volver a emitir las credenciales del sistema de compilación para cada CLI. ¿Dónde conviene implementar la integración?

Encarga las consultas de compilaciones a un servidor **Model Context Protocol (MCP)**. Haz que el host se conecte al agente de programación mediante el **Agent Client Protocol (ACP)**. La diferencia está en quién decide qué hacer a continuación. Una herramienta MCP responde a una solicitud concreta. Un agente ACP recibe un prompt, decide qué pasos seguir e informa al cliente de su progreso. Un mismo proceso puede ser agente ACP y cliente MCP.

## Empieza con una llamada a una herramienta que puedas observar

Un servidor MCP puede ofrecer herramientas para realizar operaciones y recursos para acceder a datos que el cliente puede leer mediante una URI. Un informe de pruebas con una URI conocida encaja en el modelo de recursos. Buscar el informe de un commit concreto requiere un argumento, por lo que conviene ofrecer esa búsqueda como herramienta. Comprueba qué interfaces pone tu cliente a disposición del modelo: un host que adapta las herramientas para que el modelo las invoque como funciones necesita una función de búsqueda.

Este es un pequeño servidor MCP en Python. Los datos de prueba incluyen dos compilaciones para que puedas comprobar que el cliente envió el commit correcto, incluso si el mismo usuario puede ver ambas.

```python title="builds.py"
from fastmcp import FastMCP

server = FastMCP("builds")
reports = {"c17": "build 81: passed", "c18": "build 82: test_export failed"}


@server.tool
def search(commit: str) -> str:
    """Find the build report for an exact commit identifier."""
    return reports.get(commit, "No matching build")


if __name__ == "__main__":
    server.run(transport="stdio", show_banner=False)
```

Una vez instalado FastMCP, configura el [cliente MCP de Harness UI](/docs/a13n-harness-ui/mcp/) para que ejecute el script. Usa las rutas absolutas al intérprete de ese entorno y al archivo guardado. El host inicia el subproceso e intercambia mensajes del protocolo a través de la entrada y la salida estándar.

```yaml title="mcp/builds.yaml"
schema_version: "2"
kind: mcp_server
id: mcp-builds
name: Build reports
transport:
  command: /absolute/path/to/python
  arguments: [/absolute/path/to/builds.py]
expose_roots: false
tools: [search]
```

Selecciona `mcp-builds` en la configuración de la conversación. Pide la compilación de `c18` y revisa la llamada a la herramienta y su resultado. Lo importante es comprobar que la herramienta recibió `c18` y devolvió `build 82: test_export failed`. Prueba también con un commit desconocido. Si el modelo sustituye una compilación que no encuentra por la más reciente, puede dar un diagnóstico convincente sobre el código equivocado.

## Sigue el nombre desde el descubrimiento hasta el envío de la llamada

Ahora conecta un sistema de seguimiento de incidencias. Ambos servidores publican `search`. Durante el descubrimiento, el cliente puede enumerar las herramientas de cada servidor con `tools/list`. El host tiene que distinguir las dos opciones con nombres idénticos y dirigir cada `tools/call` al servidor correcto.

En el ejemplo anterior, Harness UI usa estos nombres en distintos puntos:

| Dónde configuras la herramienta                   | Nombre                  | Qué selecciona                                     |
| ------------------------------------------------- | ----------------------- | -------------------------------------------------- |
| `tools` del servidor                              | `search`                | El nombre original en el servidor de compilaciones |
| `tools` del agente, con el prefijo predeterminado | `builds_search`         | El nombre que se muestra al modelo                 |
| Regla de permisos de la herramienta               | `mcp/mcp-builds/search` | El servidor y la operación que se autorizan        |

Si personalizas `tool_prefix`, cambia el nombre que ve el modelo. Un grupo de Tool Search llamado `builds` sustituye el prefijo automático. En ese caso, la lista de herramientas permitidas del agente usa `builds__search`. Si una herramienta desaparece al reorganizar los grupos, compara la lista del servidor, la lista de herramientas permitidas del agente y la regla de permisos, en ese orden. El prefijo resuelve la ambigüedad. Los permisos determinan si la llamada puede continuar.

## Cambia la conexión a Streamable HTTP

Cuando varios hosts necesitan el mismo índice de compilaciones, ofrece la búsqueda a través de un endpoint MCP remoto con Streamable HTTP. Quien opera el servidor pasa a encargarse del proceso y de su acceso a los datos de compilación. El host se encarga de la conexión del cliente. En una aplicación que integra [Harness](/docs/a13n-harness/), la siguiente declaración en Python selecciona `search` en un endpoint existente:

```python
from a13n_harness import AgentSpec

spec = AgentSpec.from_dict({
    "capabilities": [{
        "MCP": {
            "id": "builds",
            "url": "https://builds.example.com/mcp",
            "local": True,
            "native": False,
            "allowed_tools": ["search"],
        }
    }]
})
```

Aquí `local` indica **quién realiza la llamada**. Harness ejecuta el cliente localmente y envía la solicitud a un servidor remoto. Si la identidad varía entre ejecuciones, [ContextualMCP](/docs/a13n-harness/mcp/) puede generar los encabezados a partir del contexto activo. Reutiliza un cliente abierto solo entre ejecuciones con la misma identidad y los mismos encabezados. Prueba con dos cuentas y una compilación que solo una de ellas pueda consultar. Haz las solicitudes en ambos órdenes. Así detectarás si la caché de clientes usa únicamente la URL como clave.

### Distingue los dos sentidos de las conexiones MCP de Service

Para un agente que se ejecuta en [Service](/docs/a13n-service/), registra el servidor de compilaciones como [conexión saliente](/docs/a13n-service/tools/). Según lo que admita el servidor, elige el flujo de código de autorización de OAuth para obtener el consentimiento en el navegador o el de credenciales de cliente para el acceso entre sistemas. Service cifra los tokens y las credenciales de conexión. Usa `mcp_headers` para los metadatos no confidenciales asociados al hilo. Vincula la conexión mediante `connection_tools`, configura los permisos y activa `tool_search` si quieres que el agente cargue los esquemas bajo demanda.

En sentido contrario, el cliente MCP de un operador puede consultar [el propio Service](/docs/a13n-service/mcp/) en `/api/v1/mcp/` con una clave de API del espacio de trabajo. Esa clave autoriza operaciones en Service. La autorización OAuth de la conexión al servidor de compilaciones permite acceder al sistema de compilación. Rotar la clave del espacio de trabajo no soluciona el problema si caducó la autorización del sistema de compilación.

## Deja que el agente de programación dirija la investigación

En [Harness UI](/docs/a13n-harness-ui/), añade un [agente ACP externo](/docs/a13n-harness-ui/agents-and-subagents/). Harness UI actúa como cliente: abre una sesión, envía el prompt y muestra las actualizaciones. El entorno de ejecución externo puede decidir comparar `c17` con `c18`, inspeccionar las diferencias y ajustar el comando para ejecutar solo las pruebas pertinentes. Si un editor inicia `a13n-harness-ui acp`, [los papeles se invierten](/docs/a13n-harness-ui/agent-client-protocol/): el editor es el cliente y Harness UI pone el agente a su disposición.

Ambos protocolos se encuentran en el puente MCP `harness-host`. Durante la configuración de la sesión, el agente externo puede descubrir las herramientas que ha preparado el host. Para realizar una llamada a través del puente se necesita un prompt activo. El host comprueba si la herramienta está disponible para la ejecución en curso y gestiona las aprobaciones necesarias antes de ejecutarla. Por eso, un catálogo guardado en caché durante la configuración puede incluir el nombre de una herramienta que no se podrá invocar en la siguiente ejecución.

Hay una segunda vía que debes tener en cuenta. Un ejecutable ACP iniciado localmente se ejecuta en el host de Full Control y hereda su entorno, salvo las variables privadas del puente. Una CLI con su propia shell o sus propias credenciales puede actuar al margen del puente. Usa allí ejecutables de confianza, mantén los secretos del sistema de compilación fuera del entorno heredado y revisa [dónde se ejecutan realmente los comandos](/blog/es/where-agents-run-their-commands/) antes de conceder acceso.

## Comprueba los límites de la integración cambiando un lado a la vez

Mantén el mismo servidor de compilaciones y cambia de agente de programación. Pídeles a ambos que diagnostiquen el fallo de `c18`. Compara el commit que pasan como argumento, la identidad de quien realiza la llamada y el ID de compilación devuelto. Los agentes pueden elegir secuencias de pruebas distintas. Después, mantén el mismo agente y retira el acceso a la compilación. Comprueba que la siguiente consulta con esa identidad falle y que el agente indique qué información le falta. Esas dos pruebas te permiten saber qué partes de la investigación puedes cambiar de forma independiente.

[Cómo elegir entre MCP, Agent Skills y ACP (en inglés)](/blog/mcp-vs-skills-vs-acp/) compara los límites de ambos protocolos con el procedimiento que se documenta en `SKILL.md`.
