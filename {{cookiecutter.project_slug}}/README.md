# {{ cookiecutter.project_name }}

An independently packaged Service App (`{{ cookiecutter.surface }}`).

## Develop locally

Use Python 3.13, uv, Make and Docker Compose with `start_interval` support on Linux or macOS.{% if cookiecutter.surface != 'backend-only' %} Install Node.js 24 and pnpm 10.30.3 for the frontend.{% endif %}

```bash
make dev
```

`make dev` installs the pinned Service and this App's editable package in `.venv`. Compose starts PostgreSQL and Redis. Service runs on the host, serves its bundled Console and stores objects in `.a13n-dev/objects`.

The launcher runs migrations before starting Service. On an empty database, bootstrap creates a local organization, workspace and administrator and enables this App through `plugins.bootstrap_enabled_apps` in `service.dev.toml`. Restarts preserve the existing policy, including a manual disable.

Sign in at the **Console** URL with the credentials printed in the terminal. The **App plugins** link lets you check or change the organization's selection.
{% if cookiecutter.surface != 'backend-only' %}Open the App under **Apps** in the workspace sidebar.{% else %}This backend-only App has no Console page; its workspace-scoped endpoint is `GET /api/v1/apps/{{ cookiecutter.app_id }}/summary`.{% endif %}
{% if cookiecutter.surface == 'backend-only' %}
Create a workspace API key with **read** access, then use the URL printed by `make dev` to call the App:

```bash
export SERVICE_URL=http://127.0.0.1:8080  # Replace with the URL printed by make dev.
export A13N_API_KEY=your-workspace-api-key
curl --fail-with-body \
  -H "Authorization: Bearer $A13N_API_KEY" \
  "$SERVICE_URL/api/v1/apps/{{ cookiecutter.app_id }}/summary"
```

The API key selects its workspace, so no `X-Workspace-ID` header is needed.
{%- endif %}

- **Python:** Edit `src/`; the launcher restarts Service on save. To attach your IDE without restarts, run `make dev RELOAD=0`. Run `make dev` again after dependency or migration changes.
{% if cookiecutter.surface != 'backend-only' -%}
- **TSX/CSS:** Edit `frontend/src/`, wait for the rebuild, and reload the App page. Browser DevTools can use the development sourcemaps. Production builds use separate output.
{% endif -%}
- **Lifecycle:** Ctrl+C stops Service and the watch process. `make dev-down` stops the containers and preserves their volumes. Keep `.a13n-dev/` with the database: it contains local objects and the encryption key. Set `PORT=8081` when another checkout uses the default Console port 8080. Reuse the printed hostname so browser sessions stay separate across checkouts.
- **Upgrade Service:** Edit the pinned `a13n-service` dependency in `pyproject.toml` and rerun `make dev`. Commit the resulting `uv.lock` with your project.

{% if cookiecutter.surface != 'backend-only' -%}
## Develop the Console UI

Run `make setup` once for editor completions without starting Docker. It exports types from the installed Service to `frontend/.console-sdk/`, which is ignored by Git. `make typecheck` refreshes the declaration and runs TypeScript; `make verify` checks types before packaging. The dev watcher rebuilds TSX and CSS without waiting for a full type check.

Import components and React from `@a13n/console`. This module is external in Vite: the Console supplies React, routing, queries and the light/dark theme at runtime. Keep your own styles in CSS Modules. When upgrading Service, update the Python pin and rerun `make setup` to refresh the types before making frontend changes.

{% endif -%}
## Build and distribute

`make verify` checks the source, builds the wheel and source distribution (sdist), and tests the installed wheel in a temporary environment. Your editable install remains in place. Use `make test-wheel` to retest an existing wheel. `make install HOST_PYTHON=/path/to/host/.venv/bin/python` installs the wheel into a compatible Service environment; restart the host afterward. {% if cookiecutter.surface != 'backend-only' %}Bump the App package version when changing shipped frontend bytes, because production asset URLs are immutable within a package version.{% endif %}

On pushes and pull requests, GitHub Actions also rebuilds a wheel from the sdist and tests it. A separate `vX.Y.Z` tag workflow publishes verified distributions when configured with a `PYPI_TOKEN` in the `pypi` environment. The tag must match the project version.

## Where to make changes

- `src/{{ cookiecutter.module_name }}/app.py`: App definition{% if cookiecutter.surface != 'frontend-only' %} and the workspace-scoped `GET /summary` route{% endif %}. Service owns authentication, App activation and initial workspace admission; the App owns further business permissions.
{% if cookiecutter.surface != 'backend-only' -%}
- `frontend/src/index.tsx` and `frontend/src/app.module.css`: sample list, search, detail and edit flows using Console components. The reports are sample data; edits live in React state, not in the backend. The full-stack variant also demonstrates a workspace-scoped `useApp().request()` to `/summary`. The wheel and sdist carry prebuilt assets; a wheel rebuilt from the sdist does not require Node.js.
{% endif -%}
- `tests/test_installed_app.py`: installed entry-point discovery and the selected App surface.

## Extend the App

Start with the [App authoring guide](https://github.com/converge-ai-labs/agent-foundation/blob/main/docs/a13n-service/app-plugins.md). The [App plugin specification](https://github.com/converge-ai-labs/agent-foundation/blob/main/spec/a13n-service/15-app-plugins.md) covers registration, policy and execution.

- **Native operations:** Use `a13n_service.app_sdk` for Threads, Schedules, App objects and other native resources. `app_router` checks authentication, workspace `read` and organization enablement. For writes, call `require_workspace_access(session, actor, workspace_id, "write")` and check business permissions.
- **Webhooks:** Register public `app_webhook_router` routes in `webhook_routers`. Verify the sender, resolve the tenant and check `is_app_enabled` from the SDK before acting.
- **Lifecycle:** Use `run_seals` and `environment_events` as best-effort hints. Reconcile missed or duplicate events in an `OrganizationSweep`. Use `environment_hooks` and `environment_run_hooks` for lifecycle callbacks. App provenance (`app_id`, `app_context`) records ownership, not authorization.
- **Providers:** Declare `providers` or use `provider_builder` for settings-dependent definitions. Service registers them at assembly; organization enablement controls discovery and new use.
- **Console:** Customize `AppContribution.navigation` or supply `ThemeAsset` themes through `Frontend.themes`.

## Add persistence when needed

Add models and migrations only when the App needs durable business data. Store native resource IDs as values in App tables and scope queries to the authorized workspace or organization. Import `short_session` and `transaction` from `a13n_service.app_sdk` and use `short_session(runtime.storage)` for reads and `transaction(runtime.storage)` for writes. Keep external I/O outside these scopes.

Native ORM joins and foreign keys are optional dependencies on the Service schema, outside the SDK compatibility contract. If you opt in, use `database.reference(NativeRow.__table__)` to resolve native foreign keys without owning native DDL. Coordinate Service and App upgrades and test migration compatibility against the target schema. See the [App persistence guide](https://github.com/converge-ai-labs/agent-foundation/blob/main/docs/a13n-service/app-plugins.md#persist-business-data) for a worked example.

Declare an `AppDatabase` and ordinary SQLAlchemy models in `models.py`, use its `metadata` on your declarative base, then import the module from `app.py` and pass the same database to `AppDefinition(database=database)`. Resolve deployment configuration before model imports:

```python
import os

from a13n_service.app_database import AppDatabase
from sqlalchemy.orm import DeclarativeBase

database = AppDatabase(
    "{{ cookiecutter.app_id }}",
    migrations="{{ cookiecutter.module_name }}:migrations",
    prefix=os.environ.get("{{ cookiecutter.module_name | upper }}_TABLE_PREFIX") or None,
)


class Base(DeclarativeBase):
    metadata = database.metadata

# On each owned model: __tablename__ = database.name("notes")
```

The default prefix derives from the full App ID. If you override it, choose a lowercase snake-case label starting with a letter, up to 24 bytes. Configure the same value for migration, control and worker processes. Changing an initialized binding does not move existing data.

From this project root, after adding the declaration and models:

```bash
uv run --no-sync a13n-service apps db init --app {{ cookiecutter.app_id }}
uv run --no-sync a13n-service apps db revision --app {{ cookiecutter.app_id }} -m "create business tables" \
  --scratch-url "$APP_TEST_POSTGRES_URL"
uv run --no-sync a13n-service apps db check --app {{ cookiecutter.app_id }} \
  --scratch-url "$APP_TEST_POSTGRES_URL"
```

Use a local or CI PostgreSQL role that can create and drop disposable databases. `revision` and `check` replay Core and this App in a fresh database. Review the generated Alembic draft for locks, data changes and rolling compatibility. Keep generated identifiers portable with `migration_name(...)` and review any raw SQL. The `src` package includes Python migration resources; add a PostgreSQL service to CI and run `apps db check` with the wheel installed to verify packaged history.

For deployment, install the App wheel consistently. By default, `all` and `control` startup migrate Core and every installed App database, even for organization-disabled Apps. Set `A13N_DATABASE__AUTO_MIGRATE_APPS=false` to manage App upgrades separately, or `A13N_DATABASE__AUTO_MIGRATE=false` to disable all startup migration and run `a13n-service migrate` in a dedicated job. Plain `migrate` includes installed Apps; `--no-apps` selects Core only. `migrate --check` checks live schema parity without creating a database. Use `a13n-service apps db status --app {{ cookiecutter.app_id }}` to inspect applied and packaged heads, or `apps db upgrade --app {{ cookiecutter.app_id }}` to apply only this App after Core is current. Startup validates every installed App database before callbacks. Workers, readiness and organization enablement never run DDL. Uninstalling the package retains its namespace and data.

## Create your GitHub repository

Generation creates local files. After reviewing them:

```bash
git init -b main
git add .
git commit -m "feat(app): initialize Service App"
gh repo create {{ cookiecutter.project_slug }} --private --source=. --remote=origin --push
```

Choose `--public` instead if appropriate. No license file or project license metadata is generated; choose your project's licensing terms before public distribution. Dependencies retain their own licenses.
