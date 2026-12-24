# Service App Cookiecutter template

This dedicated `template/app-plugin` branch generates an independent, GitHub-ready Service App project with your choice of a full-stack App, a Console frontend, or a Python backend. Every project includes a Makefile and GitHub Actions build/package checks. It has no license file or project license metadata. The existing `examples/service-app-plugin` on `main` remains a separate, unchanged integration example.

## Generate a project

```bash
uvx cookiecutter gh:converge-ai-labs/agent-foundation --checkout template/app-plugin
```

For a noninteractive project:

```bash
uvx cookiecutter gh:converge-ai-labs/agent-foundation --checkout template/app-plugin --no-input project_name="Orbit tools" project_slug=orbit-tools app_id=orbit.tools
```

Cookiecutter creates a local directory; the generated README explains how to build it, install it in Service and create a GitHub repository. Generation itself does not create a remote repository.

| Input | Default | Meaning |
| --- | --- | --- |
| `project_name` | `My Service App` | Nonblank, single-line Unicode display name without control characters |
| `project_slug` | `my-service-app` | Directory, distribution and suggested repository name |
| `module_name` | Derived from slug | Python import package |
| `app_id` | `example.my-app` | Stable identity of up to 128 characters. Start with a lowercase letter and separate lowercase alphanumeric segments with `.`, `_` or `-`. |
| `version` | `0.1.0` | Initial stable package version |
| `service_version` | Current stable template default | Exact Service dependency for the generated project |
| `surface` | `full-stack` | `full-stack`, `frontend-only`, or `backend-only` |

## Development and compatibility

Run `make dev` in the generated project and sign in at the printed Console URL. Compose runs PostgreSQL and Redis. Service runs on the host, serves Console and stores objects in `.a13n-dev/objects`. The first bootstrap enables the App for the local organization. Restarting preserves existing choices, including a manual disable. Use **App plugins** in organization settings to change them.

Every variant watches Python sources. Frontend variants also watch TSX/CSS and include a searchable list and editable detail view built with Console components. `make typecheck` uses declarations exported from the pinned Service wheel. Backend-only projects need no Node.js. `make verify` builds the wheel and source distribution and tests the installed wheel without replacing the editable install.

The pinned dependency lives in the generated `pyproject.toml`. Stable Service releases advance the Cookiecutter default for new projects; existing projects upgrade their dependency and lockfile explicitly. Generated projects can publish independently via their `vX.Y.Z` tag workflow.

## Maintain this branch

This is a template-only branch with its own history. Update it directly through focused commits; do not merge the monorepo tree into it or open a PR that replaces `main` with this tree. Keep generated repositories outside the monorepo's Python and pnpm workspaces.

Run the template checks from this branch:

```bash
uv venv --python 3.13
uv pip install -r requirements-dev.txt
.venv/bin/ruff check tests
.venv/bin/ruff format --check tests
.venv/bin/pytest tests -q
```

The branch workflow runs those tests, generates default, renamed, frontend-only and backend-only projects, and executes each project's setup, build, installed-wheel tests and source-distribution rebuild. Keep existing examples unchanged unless a separate change requests otherwise.
