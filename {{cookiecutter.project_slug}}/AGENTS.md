# {{ cookiecutter.project_name }} development guide

Read `README.md`, the existing source and tests before changing this project. The App is trusted code installed in Service and packaged independently. Keep canonical code and documentation in English.

## Boundaries

- Keep the App ID `{{ cookiecutter.app_id }}` consistent across the entry point, definition and any routers. The pinned `a13n-service` dependency in `pyproject.toml` is the host version.
- `make dev` runs the host locally with PostgreSQL, Redis and objects in `.a13n-dev/objects`. First bootstrap enables the App. Restarting leaves existing organization policy intact.
- Use `app_router` for authenticated business routes. It checks workspace `read` and organization enablement. Use `require_workspace_access` from `a13n_service.app_sdk` for stronger verbs and enforce business permissions and tenant scope in the App.
- Public `app_webhook_router` handlers must verify the sender, resolve the tenant and check `is_app_enabled` from `a13n_service.app_sdk` before acting.
{% if cookiecutter.surface != 'backend-only' -%}
- Use the host `@a13n/console` bridge and React tree. Do not create another React root or bundle a second runtime. Scope CSS to this App.
{% endif %}
## Optional persistence

Add an `AppDatabase`, models and migrations only when the App needs durable business data. Follow the [App persistence guide](https://github.com/converge-ai-labs/agent-foundation/blob/main/docs/a13n-service/app-plugins.md#persist-business-data).

- Store native resource IDs as values and use the App SDK for native operations. Native ORM joins and foreign keys via `database.reference(...)` are opt-in dependencies on the Service schema. Coordinate upgrades and test against the target schema.
- Import `short_session` and `transaction` from `a13n_service.app_sdk`. Use `runtime.storage` and keep sessions short, outside external I/O, waits, streams and model or tool execution.
- Register the same `AppDatabase` on `AppDefinition` and use its `metadata` for models. Use `database.name(...)` and `migration_name(...)` for owned identifiers. Resolve any prefix override before model imports and keep it consistent across processes and upgrades.
- Generate revisions with `a13n-service apps db revision` against a disposable PostgreSQL database. Review locks, data changes, portable names and rolling compatibility. Keep migrations independent of Core and other Apps.
- Startup migration belongs to `all`/`control` or an operator job, independently of organization enablement. Workers, readiness checks and callbacks never prepare schemas.

## Validation and delivery

Run `make verify` to check the source, build both distributions and test the installed wheel. After setup, `make check` checks Python only and `make test-wheel` tests an existing wheel. CI also rebuilds and tests a wheel from the source distribution.

Add tests for authorization, tenant isolation and persistence as those capabilities are introduced. For persistence, run `apps db check` against the installed package with a PostgreSQL role that can create disposable databases.

Preserve unrelated work and keep changes focused. Publishing packages, creating remote repositories, pushing, deploying and merging require user authorization; build/test instructions alone grant none of those actions.
