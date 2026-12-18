---
title: Referencia de la API de Service
sidebarTitle: Referencia de la API
description: Referencia interactiva de OpenAPI 3.1 con todos los endpoints HTTP de Service, los cuerpos de solicitud, los esquemas de respuesta y los datos de los webhooks.
---

Usa esta referencia cuando ya sepas qué recurso de Service quieres consultar o modificar. La navegación agrupa las operaciones por área de la API. La página de cada operación muestra sus parámetros, cuerpos de solicitud, respuestas y ejemplos. Para una primera integración, sigue [Conecta tu aplicación](../connect-application.md) y vuelve aquí para consultar los campos específicos.

1. Busca la operación que corresponda al recurso y a la tarea. Revisa el método HTTP, la ruta, los parámetros obligatorios y el cuerpo de la solicitud.
2. Aplica las [convenciones de HTTP](../http.md) para la autenticación, las precondiciones de actualización, la idempotencia, la paginación y el tratamiento de errores. Usa credenciales con acceso al espacio de trabajo o al recurso de destino.
3. Adapta el ejemplo a la URL de tu despliegue y a los ID de tus recursos. Los ejemplos generados apuntan al despliegue local de inicio rápido en `http://127.0.0.1:8080`.
4. Consulta el esquema de respuesta junto con la guía del flujo de trabajo. Por ejemplo, [Agentes y ejecuciones](../agents-and-runs.md) explica cómo seguir una ejecución después de enviarla y cómo gestionar las esperas o la recuperación.

Para generar un cliente o importar la API en otra herramienta, usa el documento OpenAPI del despliegue al que te vas a conectar. El proceso de Service que atiende la API lo publica en `/api/v1/openapi.json`. El [JSON completo de OpenAPI](/reference/service-openapi.json) y estas páginas de operaciones se basan en la exportación del repositorio publicada con esta documentación. La versión del sitio público sigue la rama `main`.
