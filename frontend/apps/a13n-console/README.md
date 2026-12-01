# a13n Console

The private React and TypeScript web application for Agent Foundation Service. Console uses the shared `a13n-ui` design system and its private Service client. The display language follows the browser by default, with English as the fallback. Users can choose English, Simplified Chinese or Hindi in personal Preferences. Within Hindi text, the product terms Agent, Run, Thread, Session and Skill remain in English.

[Console design](../../../spec/frontend/console-design-guidelines.md) owns presentation; the [shared compositions catalog](src/shared/README.md) describes implementation APIs.

## Local development

From the repository root, start this checkout's PostgreSQL and Redis, apply migrations, and run the local scripted model, the Service and Console in the background:

```bash
make dev
```

The command returns once all three accept connections and prints the Console URL; `make dev-stop` stops them and `make dev-foreground` runs them attached. It writes this checkout's Service settings to `var/dev/service.toml`, with the Console origin as the Service public URL; no `.env` is required. Use `make dev-reset STATE=seeded` for fictional accounts and content, or `STATE=empty` for a fresh instance with the local administrator already created and no seeded business content. See [local Service development](../../../dev/service/README.md).

To run only Console against an already running Service:

```bash
make frontend-sync
pnpm --dir frontend --filter a13n-console dev
```

The local launcher assigns a stable Console port per checkout and passes the matching Service upstream. Run `make dev-status` to discover both URLs. A direct Vite invocation reads the Service upstream from `A13N_CONSOLE_SERVICE_URL` (default `http://127.0.0.1:8000`). Configure the Service public origin as the Console origin so invitation, recovery, email confirmation, connection authorization returns, cookies, and origin checks use the same browser boundary. Email flows require the Service SMTP configuration.

## Application surfaces

- Workspace Agents with configuration, immutable versions, and lifecycle controls.
- Sessions with threads, runs, retained and live output, attachments, waiting feedback, steering, interruption, and queued messages.
- Models and providers, Skills and versions, file Memories with their history and mounts, and Environment providers, templates, and instances.
- Connectors, and remote MCP connections and tool discovery.
- [Schedules](../../../docs/a13n-service/schedules.md) for recurring work; [Findings](../../../docs/a13n-service/agents-and-runs.md#find-and-improve-execution-issues) for diagnosing and improving agents.
- [Memory Spaces and standalone file or record memories](../../../docs/a13n-service/memory.md).
- [Environment dashboards, data sources and Devices](../../../docs/a13n-service/environment-monitoring.md), plus [desktop assistance](../../../docs/a13n-service/environments.md#computer-use).
- Run attempt details, Traces and [retained tool executions](../../../docs/a13n-service/agents-and-runs.md#retained-tool-executions).
- Workspace, organization, and personal settings, membership, invitations, API keys, service accounts, sessions, and audit events.

Existing hidden configuration is preserved when editing supported fields.

Console uses Service permission hints for navigation and controls; the Service authorizes every request. API keys are workspace-bound, and one-time credentials are displayed only when created. The application has no demo data or embedded credentials.

## Service contract

Console owns `src/service-client/`; it does not install, build, or release with an external Service SDK. HTTP types are generated from `proto/a13n-service/openapi.json`, not edited by hand. After changing a Service route or model, run `make service-contract-generate`; `make service-contract-check` detects drift without modifying files. Transport, session/CSRF, and session stream tests run against the internal client.

## Validation and production build

```bash
pnpm --dir frontend --filter a13n-console check
pnpm --dir frontend --filter a13n-console build
make frontend-check-all
```

The production build is emitted to `dist/`. The Service serves it with the API on one origin: `make a13n-service-assets` places it in the `a13n-service` package, and the Service image builds it in its own stage. The design system showcase remains in `frontend/packages/a13n-ui/dev`.

Console tests use Node.js for `*.test.ts` and the Service client transport test. Browser and React `*.test.tsx` files use jsdom and load the DOM setup. The `test` command runs all projects. Use `--project='unit*'` for all Node.js tests or `--project=dom` for jsdom tests. The `unit-shared-modules` project reuses imports across selected Node.js suites whose mutable state stays local to each test. Keep suites that mock modules, change globals, or mutate shared state isolated.

Keep real keyboard interactions where they are under test. Paste complete fixture URLs when only the resulting value matters. Use Vitest fake timers when testing timer behavior.
