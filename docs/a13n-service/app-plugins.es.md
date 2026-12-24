---
title: Amplía Service con plugins de App
description: Empaqueta e instala plugins de App de confianza escritos en Python para agregar a Service API personalizadas, páginas de Console, tablas de base de datos, plugins de Harness y métricas.
---

Los plugins de App amplían Service con API específicas de un dominio (`/api/v1/apps/<app_id>/...`), tareas periódicas en segundo plano por organización, fábricas de plugins de Harness, tablas de PostgreSQL y páginas de Console. Para ello reutilizan la autenticación, los espacios de trabajo y el entorno de ejecución de agentes de Service.

> [!IMPORTANT]
> Los plugins de App se ejecutan dentro del proceso de Service, con sus mismos permisos. Instala las mismas versiones de los paquetes en todos los procesos `control` y `worker` (o `all`) y habilita cada App por organización.

## Genera y ejecuta una App en local

Genera un proyecto independiente a partir de la [plantilla de plugins de App](https://github.com/converge-ai-labs/agent-foundation/tree/template/app-plugin) e inicia los servicios locales:

```bash
uvx cookiecutter gh:converge-ai-labs/agent-foundation --checkout template/app-plugin
cd my-service-app
make dev
```

`make dev` inicia PostgreSQL y Redis, ejecuta las migraciones y arranca Service con recarga automática. Service almacena los objetos en el directorio local `.a13n-dev/objects` y habilita tu App al crear la organización local por primera vez. Después, puedes habilitar o deshabilitar la App en **Settings → Organization → App plugins** de Console. Consulta [`examples/service-app-plugin`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/service-app-plugin) para ver una implementación de referencia completa.

## Registra una definición de App

Publica una fábrica sin argumentos en `a13n_service.app_plugins` con una clave que coincida con `AppDefinition.app_id`:

```toml title="pyproject.toml"
[project.entry-points."a13n_service.app_plugins"]
"acme.reports" = "acme_reports.app:definition"
```

```python title="acme_reports/app.py"
from a13n_service.app_definitions import AppDefinition
from a13n_service.tenancy.app_plugins import app_router
from a13n_service.tenancy.requests import Actor, WorkspaceId

router = app_router("acme.reports")


@router.get(
    "/summary",
    name="get_acme_report_summary",
    openapi_extra={"x-a13n-mcp": True, "x-a13n-mcp-effect": "read"},
)
async def summary(actor: Actor, workspace_id: WorkspaceId) -> dict[str, str]:
    return {"workspace_id": workspace_id, "requested_by": actor.id}


def definition() -> AppDefinition:
    return AppDefinition(app_id="acme.reports", name="Reports", routers=(router,))
```

- **`factory_keys`:** Declara qué fábricas de plugins de Harness pertenecen a la App. Se registran en `a13n_harness.plugins` (consulta [Plugins y extensiones](../a13n-harness/plugins.md#publish-a-plugin-factory)). Por ejemplo, `factory_keys=frozenset({"acme.audit"})`.
- **`OrganizationSweep` y `startup`:** Usa `startup(runtime, stack)` para los recursos propios de cada proceso y `OrganizationSweep` para las tareas periódicas en segundo plano de las organizaciones habilitadas, con coordinación entre réplicas.

## Usa el SDK de App dentro del proceso y los sellos de ejecución

Importa `a13n_service.app_sdk` para gestionar hilos y programaciones nativos de Service y credenciales de tráfico saliente de la App en transacciones atómicas con las tablas de tu aplicación:

- **Hilos y envío de mensajes:** Llama a `threads.prepare_admission(session, runtime, workspace_id, principal_id, app_id=...)` antes de bloquear filas de la App. Luego llama a `threads.create_thread_in_transaction` o `threads.submit_message_in_transaction` con una cuenta de servicio del espacio de trabajo que tenga el permiso `run`. Usa `threads.update_thread_resources` para actualizar un hilo raíz y sus hilos descendientes que comparten el entorno.
- **Credenciales de tráfico saliente propias de la App:** Gestiona los tokens con `egress.create_app_credential`, `rotate_app_credential` y `revoke_app_credential`. Usa sus variantes `*_in_transaction` para confirmar los cambios en la misma transacción que el estado de la App. Las sesiones activas reciben una notificación después de la confirmación.
- **Vinculaciones de tráfico saliente de un hilo:** Llama a `threads.update_app_egress_secrets` con `set_secrets` (`egress.SecretReference`) o `remove_envs` sobre un subárbol inactivo de hilos que comparten entorno. Se conservan los destinos existentes y los secretos de otros propietarios. Al inicializar una vinculación aún sin configurar, pasa `initial_destinations` (por ejemplo, `AllowlistDestinations(mode="allowlist", hosts=("api.example.com",))` de `a13n_envd_client.eip.v1`).
- **Sellos de ejecución:** Registra `RunSealSubscription(callback, timeout=5)` en `AppDefinition(run_seals=(...,))`. De forma predeterminada, recibirás avisos cuando una ejecución termine con el estado `completed`, `failed` o `cancelled`. Para incluir `waiting`, pasa `statuses=frozenset({"completed", "failed", "cancelled", "waiting"})` a `RunSealSubscription`. Los avisos pueden perderse o llegar más de una vez. Concilia el estado persistente en un `OrganizationSweep`.

## Guarda los datos de la aplicación

Usa `AppDatabase` para administrar las tablas y migraciones de tu App en PostgreSQL. Guarda los identificadores de recursos nativos como valores en las tablas de la App. Esta nota guarda el ID del espacio de trabajo como una cadena indexada:

```python title="acme_reports/models.py"
from a13n_service.app_database import AppDatabase
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

database = AppDatabase("acme.reports", migrations="acme_reports:migrations")


class Base(DeclarativeBase):
    metadata = database.metadata


class Note(Base):
    __tablename__ = database.name("notes")
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[str] = mapped_column(index=True)
    body: Mapped[str]
```

`app_router` comprueba el permiso `read` en el espacio de trabajo y que la App esté habilitada en la organización antes de invocar el controlador. Comprueba explícitamente `write` antes de insertar una nota y limita las consultas de la App al espacio de trabajo autorizado. Usa `short_session` para las lecturas y `transaction` para las escrituras, ambos de `a13n_service.app_sdk`:

```python title="acme_reports/app.py (continued)"
from a13n_service.app_sdk import require_workspace_access, transaction
from a13n_service.tenancy.requests import CurrentRuntime
from pydantic import BaseModel

from .models import Note, database


class NoteCreate(BaseModel):
    body: str


@router.post("/notes", name="create_acme_note", status_code=204)
async def create_note(note: NoteCreate, actor: Actor, workspace_id: WorkspaceId, runtime: CurrentRuntime) -> None:
    async with transaction(runtime.storage) as session:
        await require_workspace_access(session, actor, workspace_id, "write")
        session.add(Note(workspace_id=workspace_id, body=note.body))
```

Pasa `database=database` a `AppDefinition`. Luego crea y verifica las migraciones con la URL de una base de datos PostgreSQL desechable:

```bash
a13n-service apps db init --app acme.reports
a13n-service apps db revision --app acme.reports -m "create notes" --scratch-url "$APP_TEST_POSTGRES_URL"
a13n-service apps db check --app acme.reports --scratch-url "$APP_TEST_POSTGRES_URL"
```

`control`, `all` o `a13n-service migrate` actualizan los esquemas de Core y de las Apps instaladas antes de que arranquen las réplicas `worker`.

Las uniones con el ORM nativo y las claves foráneas son opcionales. Usa `AppDatabase.reference(...)` para resolver una clave foránea nativa sin asumir las migraciones de la tabla referenciada. Las tablas nativas quedan fuera del contrato de compatibilidad del SDK. Fija la versión de Service con la que probaste tu App, coordina las dos actualizaciones y verifica el historial de migraciones y la ruta de actualización con el esquema de destino.

## Agrega una página a Console

Empaqueta un punto de entrada ESM del frontend y deja `@a13n/console` como dependencia externa. Exporta un `AppContribution` como exportación predeterminada y vincula `Frontend` a `AppDefinition`:

```tsx
import { React, bridgeVersion, useApp, useQuery } from "@a13n/console";
import type { AppContribution } from "@a13n/console";

function ReportsPage() {
  const app = useApp();
  const summary = useQuery({
    queryKey: app.queryKey("summary"),
    queryFn: async ({ signal }) => (await app.request("/summary", { signal })).json(),
  });
  return <div>{summary.data?.workspace_id}</div>;
}

export default {
  bridge: bridgeVersion,
  pages: [{ id: "reports", label: { en: "Reports", "zh-CN": "报告" }, component: ReportsPage }],
} satisfies AppContribution;
```

```python
from a13n_service.app_plugins import Frontend

frontend = Frontend(
    package="acme_reports", directory="static", entry="index.js", styles=("index.css",)
)
```

Exporta las declaraciones de TypeScript para habilitar el autocompletado en el editor y ejecutar `make typecheck` con:

```bash
python -m a13n_service.console_sdk frontend/.console-sdk/index.d.ts
```

## Publica métricas personalizadas

Emite métricas propias de tu aplicación con `opentelemetry-api` bajo el prefijo de tu App. Service las exporta en el endpoint `/metrics` junto con las métricas del host:

```python
from opentelemetry import metrics

meter = metrics.get_meter("acme.reports")
previews = meter.create_counter("acme.reports.previews", description="Report previews completed")
```

Limita la cantidad de valores posibles de los atributos. No uses ID de espacios de trabajo, usuarios o ejecuciones, URL sin procesar ni secretos como etiquetas de métricas.

## Despliega y habilita Apps

1. Instala exactamente las mismas versiones de los paquetes wheel de las Apps en todos los entornos `control` y `worker` (y ejecuta `a13n-service migrate` si desactivaste la migración automática).
2. Si quieres habilitar Apps durante la primera inicialización, configúralas en `service.toml`:

```toml
[plugins]
bootstrap_enabled_apps = ["acme.reports"]
```

3. Habilita o deshabilita una App instalada para una organización en **Settings → Organization → App plugins** o mediante la API (obtén el ETag de la organización con `GET` y luego llama a `PUT /api/v1/organizations/{org_id}/app-plugins/acme.reports` con `If-Match` y `{"enabled": true}`). Las ejecuciones ya aceptadas conservan su lista de Apps habilitadas hasta que terminan.
