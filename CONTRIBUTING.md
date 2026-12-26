# Contributing

Contributions to Agent Foundation are welcome: documentation fixes, reproducible bug reports, examples, tests, and focused features all help. Harness is the agent execution foundation; Harness UI is its interactive playground for individuals and trusted small teams; Service is the managed-agent runtime. Start with the component your change affects.

The project uses GitHub Issues for discussion and progress tracking, and pull requests for reviewed changes. Repository-wide engineering standards live in [DEVELOPMENT.md](DEVELOPMENT.md); this guide owns setup, validation, and contribution workflow.

For suspected security vulnerabilities, follow [SECURITY.md](SECURITY.md) and report privately to [support@converge.ai](mailto:support@converge.ai). Do not post vulnerability details in public issues or pull requests.

## Find your path

| Contribution                             | Start here                                                                                                                       | Validation                                                              |
| ---------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| Report a bug                             | Search existing issues; include the component, version or commit, reproduction, expected result, and actual result               | Remove credentials and private content from logs and diagnostic reports |
| Improve user documentation               | Edit `docs/` and preview with `make docs-serve`; see [Documentation Changes](#documentation-changes)                             | `make docs-build` and formatting for changed Markdown                   |
| List a Remote MCP server                 | Submit a community listing as described in [MCP Integrations](#mcp-integrations)                                                 | Verify the endpoint and run the site tests                              |
| Write a blog post                        | Add `frontend/apps/a13n-site/posts/<slug>/`, preview with `make site-serve`; see [Blog Posts](#blog-posts)                       | Site tests, `make site-build`, and formatting for changed Markdown      |
| Improve Harness                          | [Harness quickstart](docs/a13n-harness/getting-started.md) and [local scenarios](dev/harness/README.md)                          | Focused package tests and affected consumers                            |
| Improve Harness UI                       | [Local UI development](dev/harness-ui/README.md); `make cli` or `make webui`                                                     | Checks for the affected App, terminal, or browser behavior              |
| Improve Service or Console               | [Local Service development](dev/service/README.md); `make dev`                                                                   | Relevant Service/Console checks; migration checks when applicable       |
| Propose a product or architecture change | An issue describing the problem and unresolved decisions                                                                         | Accepted contracts and implementation stay aligned in the PR            |
| Champion a feature                       | Open or comment on a proposal issue with your production use case, constraints, and validation plan; see [Champions](#champions) | Shape the design and validate the shipped behavior on real workloads    |

For a first change: fork the repository, create a focused branch, make the smallest useful change, run the relevant checks, and open a pull request explaining the outcome. A typo or clear documentation correction does not need a design proposal. You do not need the full Service stack for a documentation-only change.

Read [Local setup](#local-setup) and [Local validation](#local-validation) for the toolchain and exact check-selection policy. [Documentation changes](#documentation-changes), [Writing issues and pull requests](#writing-issues-and-pull-requests), and [Releases](#releases) cover those specific workflows.

## Repository Language

Write repository code, specifications, and canonical documentation in English. UI translation resources and localized user documentation contain their target-language text.

## Before You Start

Search the existing [issues](https://github.com/converge-ai-labs/agent-foundation/issues) before opening new work.

Open an issue before implementing a change with unresolved product, architecture, security, compatibility, or scope questions. Use the issue to describe the problem, constraints, alternatives, and progress. Trivial corrections may go directly to a pull request when no material discussion is needed.

Do not add proposals, RFC drafts, discussion logs, or progress tracking to `spec/`. Once an issue reaches an accepted conclusion, update the specification directly in the same pull request as the implementation or as a focused specification pull request.

Before changing a surface, read the relevant sections of this guide, [DEVELOPMENT.md](DEVELOPMENT.md), and the directly owning specification. Service, persistence, migration, streaming, worker, logging, and container changes require their applicable engineering rules. Reuse sections already read unless they changed.

## Champions

A champion needs a feature for a real use case, brings concrete problem context, and invests time in getting the design and outcome right.

Open or comment on the proposal issue. Explain what you are building, why existing extension boundaries such as Harness capabilities, custom tools, Skills, or plugins do not meet your needs, and what you can contribute: domain requirements, reproducible fixtures, or validation on real workloads.

Maintainers prioritize proposals backed by one or more champions with production or other real-world use cases over speculative additions. Feature proposals without a champion stay in the backlog until someone with real context steps up or maintainers schedule the work directly.

Champions help shape the design and validate the result. Writing the implementation is optional. Iterate with maintainers in the GitHub Issue and use [Slack](https://join.slack.com/t/a13n/shared_invite/zt-4embv13zr-JfXjmJQop4Y9y6K3NH0kDQ) when synchronous discussion helps. When a championed feature ships, maintainers credit champions with a `Co-authored-by` trailer, which carries their credit into the generated release notes.

## Local Setup

Install the tools needed for the surface you are changing. Documentation and Python work use Git, Python 3.13, uv, and Make. Frontend work adds Node.js and pnpm; Rust work adds the Rust toolchain; Service development and container-backed checks add Docker. `make install` prepares the full development checkout, including frontends and Git hooks.

Full-checkout requirements:

- Git
- Python 3.13
- [`uv`](https://docs.astral.sh/uv/getting-started/installation/)
- Make
- Node.js 24 and pnpm (frontend workspace)
- A stable Rust toolchain with `rustfmt` and Clippy
- Docker when generating PostgreSQL migrations, running container-backed integration tests, or validating images

Clone your fork and install the locked development environment and Git hooks:

```bash
git clone git@github.com:YOUR_NAME/agent-foundation.git
cd agent-foundation
make install
```

The frontend pnpm workspace lives under `frontend/`: applications in `frontend/apps/` and shared UI source in `frontend/packages/`. `frontend/package.json` pins pnpm; install that version before running `make install`. Service SDK development uses the separate repositories' own setup instructions.

`make dev` runs this checkout's Service, scripted model and Console on its own PostgreSQL and Redis and prints the Console URL and local sign-in; `make dev-reset STATE=seeded` adds representative content. See [the local Service guide](dev/service/README.md) for commands, isolation, seeding and private development resources. Service does not automatically load `.env`; deployments override settings with `A13N_` sectioned variables, which local development keeps away from its Service. Local traces go to the machine-shared Langfuse (`make langfuse-up`) whenever it runs.

`dev/harness/.env.example` and `dev/harness-ui/.env.example` provide separate Langfuse-first development profiles with commented Logfire alternatives. `make harness-dev`, `make cli`, `make webui`, and `make harness-ui-smoke` automatically copy a missing `.env` from its sibling `.env.example`, leaving existing private files unchanged even when templates are newer. Use `make env-init` to prepare both files without starting an application. `HARNESS_ENV` and `HARNESS_UI_ENV` select alternate files; a missing alternate file requires its own sibling `<path>.example` rather than silently falling back to the repository defaults. See the [Harness](dev/harness/README.md) and [Harness UI](dev/harness-ui/README.md) development guides. `.env.harness.example` remains optional reference material for other embedded Harness workflows. Existing examples and Service E2E targets load private environment files only at their explicit launcher boundaries.

The repository selects Python 3.13 through `.python-version`. Python component and example CI uses the canonical Python 3.13 interpreter on pull requests and `main` pushes. Daily scheduled and manual runs cover Python 3.13, 3.14, and 3.15. Canonical check jobs (`checks`) and release builds run on Python 3.13. Python packages are uv workspace members under `packages/`; Rust crates under `crates/` are validated by the same top-level merge gate.

For concurrent Service worktrees, the development resolver assigns stable checkout-specific loopback ports, a Console host name and isolated stores while reusing one machine-owned Langfuse stack. Use `make dev-status` to discover URLs; do not assume fixed ports. The [local Service guide](dev/service/README.md) owns lifecycle and recovery details.

## Engineering Standards

Apply [Code Quality and Design](DEVELOPMENT.md#code-quality-and-design) when implementing or reviewing features, bug fixes, and refactoring across repository languages and components. Read additional engineering rules for the boundaries affected by the change. For deployable services, these include:

- service I/O is async-first;
- database access uses one canonical engine/session factory and short transaction scopes;
- database sessions never span streams, agent runs, external calls, waits, or background-task boundaries;
- streaming FastAPI routes complete database-backed authentication and initial reads before constructing the response;
- logging, process lifespan, role selection, image construction, and graceful shutdown use shared service infrastructure;
- `a13n-service` uses one artifact for all-in-one, control and worker deployment roles.

Keep transport handling, application orchestration, domain behavior, and infrastructure adapters separated. Update the accepted design in `spec/` when a change alters ownership, lifecycle, compatibility, security, or deployment semantics; do not use the development guide to introduce product architecture implicitly.

## Compatibility Baselines

Harness owns fixed compatibility inputs under `packages/a13n-harness/tests/fixtures/compatibility/`. Its existing package CI reads those committed inputs and checks their meaning, not only parsing. Host-specific configuration persistence and startup retain small consumer integration tests rather than duplicating the Harness baseline. These cases are representative regression coverage, not a guarantee for every historical dependency or package combination.

Before an agent modifies, deletes, moves, or replaces an established baseline, it must obtain explicit human agreement and explain the accepted input or behavior affected. Do not regenerate fixtures, remove legacy spellings, or weaken semantic assertions just to make an implementation change pass. Prefer adding cases while retaining previous inputs. Initial baseline creation and refinement may proceed within an explicitly authorized compatibility task.

PRs changing the baseline must explicitly request human compatibility review and explain the impact. The metadata-only PR workflow posts or updates a review notice when this directory changes, including renames and removals. The notice is not approval or a branch-protection gate; ordinary reviewer routing remains in `MAINTAINERS.md`. Baseline tests run in existing component CI without a separate release matrix or automatic schema-version changes.

## Local Validation

Use the Makefile as the stable development interface:

| Command                          | Purpose                                                            |
| -------------------------------- | ------------------------------------------------------------------ |
| `make help`                      | List available commands                                            |
| `make install`                   | Synchronize locked workspace and application dependencies          |
| `make setup`                     | Prepare this checkout's stores, schema and local administrator     |
| `make dev`                       | Prepare and start the model, Service and Console in the background |
| `make dev-foreground`            | Run the same applications attached to this terminal                |
| `make dev-stop`                  | Stop this checkout's running applications                          |
| `make service-dev`               | Run only local Service and the scripted development model          |
| `make dev-reset STATE=empty`     | Rebuild owned Service storage without example data                 |
| `make dev-reset STATE=seeded`    | Rebuild owned Service storage with fictional resources and history |
| `make dev-state-check`           | Check local development tools; seed a disposable instance          |
| `make dev-status`                | Report this checkout's identity, ports and listener state as JSON  |
| `make dev-env-list`              | List this machine's checkouts and their local instances            |
| `make dev-env-prune`             | Preview orphaned local stores and stale checkout registrations     |
| `make dev-down`                  | Stop this checkout's infrastructure; preserve data and Langfuse    |
| `make env-init`                  | Initialize missing Harness development `.env` files                |
| `make cli`                       | Run Harness UI with Git-ignored config/data in `var/harness-ui/`   |
| `make webui`                     | Build browser assets and start WebUI with a generated login link   |
| `make cli-landing`               | Try CLI first-run setup in temporary state, deleted on exit        |
| `make webui-landing`             | Try WebUI first-run setup in temporary state; Ctrl+C cleans up     |
| `make harness-dev`               | Run SDK observation scenarios with `dev/harness/.env`              |
| `make harness-ui-smoke`          | Run a scripted real-App observation smoke test                     |
| `make langfuse-up`               | Start the machine-shared local Langfuse trace backend              |
| `make langfuse-down`             | Stop shared Langfuse while preserving all local trace data         |
| `make langfuse-reset`            | Delete all local Langfuse data; required to adopt a changed stack  |
| `make format`                    | Apply repository formatting hooks                                  |
| `make lint`                      | Run non-mutating repository lint checks                            |
| `make deps-check`                | Check each Python package's dependency declarations with deptry    |
| `make typecheck`                 | Run `ty check` on Python sources and development tooling           |
| `make docs-serve`                | Serve the documentation site at `/docs` with live reload           |
| `make docs-build`                | Test localization, build the documentation site, and check links   |
| `make site-serve`                | Serve the landing page and blog with live reload                   |
| `make site-build`                | Build the landing page and blog, with the docs under `/docs`       |
| `make service-e2e`               | Run Service end-to-end scenarios with disposable stores (Docker)   |
| `make service-e2e-check`         | Check E2E code, fixtures and selection without Docker              |
| `make service-e2e-docker`        | Build and test the native Docker environment provider              |
| `make console-review`            | Launch a disposable Service and Console for manual browser review  |
| `make test`                      | Run Python workspace tests                                         |
| `make verify`                    | Run only the checks and tests that local changes can affect        |
| `make examples-check`            | Lint and type-check the independent examples                       |
| `make examples-check-all`        | Build and run the complete independent examples gate               |
| `make eip-check`                 | Verify generated EIP artifacts and shared Python/Rust wire models  |
| `make service-contract-generate` | Export the Service contract and regenerate Console types           |
| `make service-contract-check`    | Check Service exports and Console type drift without changes       |
| `make rust-check`                | Format-check and lint the Rust workspace with default features     |
| `make rust-vm-lint`              | Lint the selected Envd VM backends on Linux                        |
| `make frontend-sync`             | Install the locked frontend workspace dependencies                 |
| `make frontend-check`            | Check frontend formatting, types, and generated contracts          |
| `make frontend-test`             | Run frontend unit and interaction tests                            |
| `make frontend-check-all`        | Check, test, and build all frontend applications                   |
| `make build`                     | Build all workspace packages and applications                      |
| `make images`                    | Build the a13n-service and sandbox images                          |
| `make image-check`               | Build and smoke-check both container images                        |
| `make check`                     | Apply formatting, then run fast checks with four parallel workers  |
| `make check-all`                 | Run the complete component gates, including tests and builds       |

Local Service and Langfuse containers rotate Docker logs. See [the local Service guide](dev/service/README.md) for the storage limits, how to confirm pruning, and how to replace a shared Langfuse definition.

This section owns validation policy; agent guides and skills refer here rather than adding separate gates. Select local checks by the behavior changed and its dependency impact. Start with the smallest checks that cover that impact, include consumers of changed shared behavior or contracts, and stop when those risks are covered. Full application suites, builds, and container checks need a corresponding runtime, packaging, or deployment risk. Ordinary implementation and PR handoff do not require running every gate locally; CI retains the complete applicable suites.

`make verify` assists selection: it lints changed files, selects Python tests through impact maps or imports, and selects frontend tests through Vitest's import graph and declared file dependencies. Rust workspace changes select lint and tests, EIP inputs select generated artifact checks, and Service contract inputs select drift checks for the exported contract and Console types. Inspect `make verify VERIFY_ARGS=--dry-run` before executing a broad plan. Focused Make targets or explicit test files are equally valid when the required scope is already known. `VERIFY_ARGS=--consumers` includes affected downstream Python tests; use it when the shared behavior warrants consumer checks. `VERIFY_ARGS=--base origin/main` selects the whole branch; the default starts there and, after a passing run, selects changes since that run. Without prior results, cover the complete intended change. Merge and rebase updates must account for incoming changes and interactions, not only textual conflicts.

Manifest metadata and static-tool settings do not select application tests. Lockfile selection follows resolved dependency consumers; shared environment changes and unknown lock structure conservatively widen the scope. Independent Vite build configuration selects declared build fixtures, or a project build when none exists, while shared Vitest configuration selects its project suite. Package documentation and license text do not select runtime tests unless a test declares them as inputs. Unknown runtime resources and unmapped Python modules still fall back to the owning suite, with a reason in the plan: missing dependency evidence is not proof of no impact.

Python test selection uses a recorded impact map when available and the import graph otherwise. `make impact-record` explicitly runs package suites under coverage and stores per-test function mappings in the machine cache (`~/.cache/a13n/impact/`), shared across worktrees. Recording is optional maintenance, not a prerequisite for a small change. Selection compares changed functions with the nearest recorded commit; module-level and class-body edits include tests touching that file. A large affected set stays a selected set rather than expanding by test-count threshold. `make impact-status` reports map age, and the import graph covers unmeasured sources. Migration revisions declare their database migration checks; changed models and callers additionally select their own tests. CI and `make test` still run every applicable suite.

Changed Python test files run in full so new, renamed, and reparametrized tests are included; a test file changed since its map was recorded also runs in full instead of its recorded node IDs. Deleted Python sources select their recorded dependents, or the owning package suite when no map covers the source; renamed files retain the old path for dependency selection. Deleted frontend files select their project, including application consumers for shared frontend packages. Missing files are excluded from formatting and type-check commands.

Tooling changes use the Python import graph, including script-local imports, plus explicit file and command dependencies in `scripts/verify_dependencies.py`. Declared inputs may also name package or frontend tests. A changed test selects itself and its importers; ordinary tooling Markdown does not select Python tests unless explicitly declared as a test input. Add a dependency entry when a tooling test reads a file, dynamically loads a script, or launches a subprocess instead of importing the implementation. Declarations are additive, including transitive callers of Python entry points. Unknown tools and deleted Python sources conservatively select `scripts/tests`; shared `conftest.py` changes select their existing subtree. The plan explains dependency selections and fallbacks. Workflow changes also select their declared tests and run actionlint using Automation CI's version and options; deleting a workflow or changing actionlint configuration validates the remaining workflows. CI keeps its full applicable suites rather than using this local selection.

The Service contract pre-commit hook runs `make service-contract-generate` on relevant source changes and leaves exports and Console types unstaged for review. Commit `proto/a13n-service/` and the Console generated types together. `make service-contract-check` verifies drift without modifying files. Service CI checks the exports; Console CI checks its generated client. See [Service contract exports](proto/a13n-service/README.md) for owned inputs and downstream notifications.

For test-suite performance changes, follow [Test coverage and runtime](DEVELOPMENT.md#test-coverage-and-runtime). For frontend test design, see [Frontend Tests](DEVELOPMENT.md#frontend-tests).

Start with the fastest relevant Make targets and add meaningful tests for behavior changes. Run affected tests within each component and include the relevant consumer tests when a shared contract changes. A change spanning several components requires the relevant checks within each component. Use `make check` for repository-wide static validation; it does not run tests or application builds. Use `make check-all` to reproduce the complete repository gate, or when validation/build changes affect all components. Ordinary implementation and commit/PR handoff do not require a local full-repository run; CI retains the complete applicable component gates. Complete applicable [migration checks](#database-changes), [image checks](DEVELOPMENT.md#container-image), and `make docs-build` for changes to `docs/` or the documentation site. Instruction-only changes need formatting, link checks, and structural validation of changed skills; they do not require unrelated application suites.

Reuse successful results whose relevant source, dependency, configuration, and environment inputs remain unchanged. `make verify` saves each successful check even when another fails; Python selections run separately by package so one package failure does not discard another's result. Reuse checks the command, tracked inputs, transitive workspace dependencies, and local tool environment. Cache scopes are conservative and may rerun a check after another change within its owning package. Verification runs in the same worktree share an OS-backed lock at `git rev-parse --git-path a13n-verify.lock`, held before snapshot/cache reads through the final result write, including `--full`, explicit paths, and `--no-cache`. A competing run waits, then reads the completed run's records. Other worktrees and test workers within a run remain independent. The OS releases the lock when its owner exits; read-only `--dry-run` does not wait. This lock does not impose a machine-wide CPU or memory limit. Use `VERIFY_ARGS=--no-cache` after changing external services or ignored runtime inputs, or to force a fresh branch validation; `--full` always runs its gates afresh. A commit or PR update alone does not invalidate them. After a fix, rerun affected checks; expand only for new changes, failures, or unresolved risk. Do not repeat covered checks merely to run both `make check` and `make check-all`. Report exact commands and outcomes, including failures and unavailable checks; a partial gate is not a passing full gate. Required CI checks remain unchanged.

Use `make format` for formatting alone; `make check` applies the same formatters before its fast checks, while `make check-all` does not apply them. Installed pre-commit hooks format supported changed files automatically. Review formatter edits and, if a commit hook rewrites a file, stage the intended result before committing again. Never bypass hooks.

The Markdown hook runs `uv run --locked mdformat`, sharing the repository's Python environment and locked formatter plugins with direct Make checks. Keep `uv` on PATH; activating `.venv` or wrapping `git commit` in `uv run` is unnecessary. Formatter dependencies belong in `pyproject.toml` and `uv.lock`, not a separate hook environment. The shared `.mdformat.toml` exclusion requires Python 3.13 or newer.

`a13n-service` integration tests use fixture-owned Testcontainers. Application `A13N_*` variables never select test infrastructure. Loopback SSE and fixture-owned S3 clients bypass ambient proxies.

Testcontainers is pinned to 4.13.1 because 4.15.0 can read Ryuk port mappings before Docker publishes them; upgrades must verify mapped-port startup with Ryuk enabled. Unreturned SQL connections, unhandled thread exceptions, and unraisable exceptions fail the test gate.

a13n Service CI runs the complete service test selection across eight duration-balanced standard GitHub-hosted runners, each with four workers. Test files are discovered on every run, including new nested files, and must execute without skips. Historical file durations only balance shards; new files receive the current suite's median weight, and each shard starts with the longest estimated files while preserving file-level worker grouping. Native Browser and management-provider tests run in a separate job that installs Chrome; Envd integration remains in its owning protocol gate. The checks job runs logging tests, type checks, and the Service contract export. Console assets and Python distributions build in that job on packaging inputs, shipped Console or shared UI inputs, and whenever the checks job runs outside a PR. The disposable local development stack runs in its own job. The `a13n Service Python` check requires every selected matrix job to pass. A change confined to `docs/a13n-service/**` runs the checks job, including distribution builds, without selecting Service test shards or the native job. See [the workflow](.github/workflows/ci-a13n-service.yml) for worker counts, timing output, and timeout settings. Local `make test` uses seven workers for a13n Service and sizes the other Python suites to the machine's CPU count; a selection starts at most one worker per selected test file, a single file runs without xdist workers, and `make verify` runs a selection whose recorded impact-map time is under ten seconds without workers; whole-workspace runs are serialized per machine so concurrent checkouts do not starve each other. Tests are grouped by file unless explicitly marked with `xdist_group`; each worker owns its containers. PostgreSQL fixtures give each test an independent database cloned from a template built from the ORM metadata plus its table rules; `test_migrations.py` upgrades an empty database through the generated revisions and checks that they build the same schema and rules. The `service`, `serve`, and `executing` fixtures reuse a copy of the fixed OSS OpenAPI contract per application within each worker, while keeping applications, MCP tools, runtimes, and stores independent. The OSS fixture includes HTTP routes individually and uses their declared public matchers to defer app-local dependency compilation until a route is used; matching requests still use FastAPI's own dispatch and dependency overrides, and each original router lifecycle runs once. Extended Distributions and direct `build_app` calls compile their own contracts; contract tests retain the production generation path.

Scheduled and manual runs of [Service CI](.github/workflows/ci-a13n-service.yml) and [UI Tests](.github/workflows/ci-a13n-harness-ui.yml) each include an `unlocked-dependencies` smoke job. Each job installs the application and its workspace libraries from the checkout in a fresh Python 3.13 environment, resolves third-party packages without `uv.lock`, and runs the CLI with `--help`. Service checks that reading the PostgreSQL clock leaves a pending update unflushed and that the update commits. Harness UI imports WebUI, writes to SQLite and verifies the value after reopening the database.

Consumer CI selects dependency runtime sources and package-root metadata/build hooks, while dependency test-only changes run in their owning component. Harness CI owns its native command lifecycle tests on Linux and Windows. Shared root fixtures and dependency locks still select consumers. Repository CI owns lint and dependency checks. On a verified PR merge checkout, ordinary Python runtime changes retain full lint and dependency checks; package test-only changes use the hygiene tier. Automation CI owns actionlint and executable CI and release tooling tests, including Python test sharding and failure reports. Its release inputs include every Python and Rust manifest read by the release tests. UI distribution runs only its asset and distribution tooling tests, alongside the actual frontend and wheel checks.

### Console Localization

Run `pnpm --dir frontend --filter a13n-console run test:i18n` after changing Console interface copy, translation catalogs, language preferences, or the localization checks. The existing Console/shared frontend CI test command discovers the same test files, so these checks need no separate workflow.

Console owns its interface translations; shared components receive application-owned strings, and components that translate props internally own that wrapper contract. Follow the established catalog terminology for product nouns and actions while preserving product, protocol, and identifier names. Add repository-owned copy to every supported Console locale catalog under its complete English message key. Use `{{name}}` interpolation instead of assembling translated sentences from values, and provide the i18next plural forms required by each locale rather than choosing suffixes in application code.

Keep user/model content, configuration source, commands, paths, identifiers, logs, and external diagnostics in their original language. Source-coverage exemptions must name the exact file and text and explain why that content is preserved; do not exempt directories or broad substrings. Add positive and negative checker fixtures when extending the recognized translation wrappers or preserved-content boundaries.

UI Tests runs the complete Linux suite across four duration-balanced shards, each with four file-grouped workers on a standard GitHub-hosted runner. Pull requests and `main` pushes use Python 3.13; daily and manual runs cover 3.13–3.15. UI type checking runs once in a separate job. Service and UI Python shards share `scripts/run_python_tests.py`; their `.github/*-test-durations.json` weights are per-file sums of JUnit testcase seconds from a complete CI run. Refreshing those weights changes scheduling, never test discovery. Local UI tests size their workers to the machine.

App behavior tests opt into `migrated_databases`, which copies an empty SQLite database migrated once per worker. Each App opens its own file through the real storage lifecycle. Migration and database-construction tests use fresh databases, and the fixture never replaces existing databases. Independent PTY and ACP subprocess scenarios use separate `xdist_group` marks because each owns its process and temporary home.

[Console CI](.github/workflows/ci-a13n-console.yml) owns Console and shared frontend checks, including generated Service client drift. It runs Console tests across three Vitest shards, with shared package tests on one shard. The checks and build run separately. Console's `unit` and `dom` projects reuse worker environments; files that require per-file isolation run in `unit-isolated` or `dom-isolated`.

[UI Tests](.github/workflows/ci-a13n-harness-ui.yml) selects WebUI unit shards for frontend changes. The protocol project starts real Apps for HTTP/WebSocket/SSE tests; it and the generated-client, formatting, and TypeScript checks also run for backend contract inputs. Other Python changes verify the exported OpenAPI against the checked-in contract in the Python checks job, catching transitive schema changes without a JavaScript installation. WebUI unit tests use three shards, each with four workers and reused worker environments; protocol tests use one worker with per-file isolation.

PRs and `main` pushes affecting shipped WebUI assets build them on Windows and validate the wheel and sdist on Linux. Package metadata, built-in Skill content, and distribution tooling also select Linux packaging without a Windows frontend build. Daily and manual runs validate both builds unconditionally.

PRs selecting Python tests run core native integration and changed UI test files on one Windows runner with four workers. UI Python source changes also select importing test files; if the import graph adds more than 20 files, the job logs the cap and runs the core and directly changed tests.

Daily and manual runs always run the full Windows suite across two shards. On a `main` push that changes UI Python test inputs, CI scans the 30 most recent `main` workflow runs. It skips the suite if it encounters an active full run before a completed one. Otherwise it starts the suite if the previous result failed, is unavailable, tested a commit outside the current history, or completed at least six hours ago, or if at least five `main` commits touching the counted inputs have landed since it ran. Failed push and daily full runs update one tracker issue assigned to `Wh1isper`; the next passing push or daily full run comments and closes it. `UI (Linux)` and `UI (Windows)` require successful classification and successful checks for every job selected on their platform.

a13n-envd CI runs protocol and client checks alongside native behavior and release-size jobs. Daemon inputs select four slim behavior jobs on PRs, with desktop and VM jobs added for their respective inputs. Release-size jobs run on PRs that change build or dependency inputs, and on `main` pushes that also change Envd source or protocol inputs. Daemon changes on `main` select every behavior variant; daily and manual runs select all protocol, client, daemon, and size jobs. Behavior jobs use unoptimized binaries without debug symbols, with Cargo caches separate from release builds. The `a13n-envd checks` job requires every selected job to succeed and every unselected job to skip.

Service E2E CI runs memory and recovery journeys together and their complement on two separate runners, with a separate Docker journey using the source-matched CI sandbox. Deployment and Docker jobs share a single checkout build when the published image cannot be reused. Direct deployment inputs select Kind and Helm checks on PRs and `main` pushes. Service guides, the OpenAPI export, and Console-only changes do not start Service E2E CI. Scheduled and manual runs exercise both Service E2E and Kind/Helm suites. Both run their selected scenarios with `--require-all`, so a journey whose dependency is missing fails instead of skipping; it then reports the collected, executed and skipped journeys. Ordinary journeys share Control and two Workers through the installed CLI against disposable PostgreSQL, Redis and object stores, with a fresh Workspace per journey; process-fault journeys own a dedicated Service stack. Run `make service-e2e` locally with Docker, `make service-e2e-docker` for the native Docker environment journey, and `make service-e2e-check` to check fixtures, configuration and journey selection without Docker. The `Service E2E` aggregate check requires both support checks and scenarios to succeed. These opt-in tests stay outside `make test`; manual browser checks use `make console-review` and the [Console review guide](dev/service/console-review.md). The [Service E2E guide](e2e/service/README.md) owns the journeys and their dependencies.

Container CI builds and smoke-tests selected images. Browser and sandbox code changes use AMD64; direct Docker, toolchain, or container workflow inputs add ARM64 to the selected browser and sandbox builds. Manual runs build every image on its supported CI architectures. Sandbox binary jobs follow the variant and architecture pairs needed by the selected images; development and release image workflows keep their multi-architecture builds.

Select directories, files, or pytest node IDs with `PYTHON_TEST_DIRS`. Paths in the same package run in one pytest process; packages run separately in first-selected order, stopping on failure. Without a selection, all workspace suites run. Use `PYTHON_TEST_WORKERS` to override concurrency, including `0` for a small serial reproduction:

```bash
make test PYTHON_TEST_DIRS='packages/a13n-service/tests/test_secrets.py packages/a13n-service/tests/test_uploads_assets.py' PYTHON_TEST_WORKERS=2
```

For frontend work, `check` performs static checks, `test` runs tests, and `build` produces assets. `test` runs one project at a time so each project's Vitest workers have the machine to themselves. Run the complete frontend gate once when all three are needed; builds do not repeat type checking. Use the existing package filter and test-file arguments for focused validation:

```bash
pnpm --dir frontend --filter a13n-console run check
pnpm --dir frontend --filter a13n-console test src/features/skills/import.test.tsx
```

## PR Change Overview

The [PR Change Overview workflow](.github/workflows/pr-change-breakdown.yml) maintains one `github-actions[bot]` comment on each PR, including drafts. It refreshes on opening, pushes, reopening, readiness, and base-branch edits without changing the PR body or adding a merge gate. The comment identifies the head and base commits, summarizes file counts and textual additions/deletions by purpose, highlights Core libraries & services in a native GitHub alert, separates UI & presentation, and provides colored category markers, component totals, and collapsible file tables with diff links. The focus alert shows each code area’s share of textual changes; percentages are omitted when the entire diff has no textual delta.

[Classification rules](.github/scripts/pr-change-rules.cjs) own ordered path matching and component ownership. Core libraries & services covers runtime libraries and services, including Harness UI application/server logic. UI & presentation covers browser sources and the Python terminal adapter (`interactive/`, `terminal.py`, `terminal_projection.py`, and `display_history.py`), independent of programming language. Tests, generated files, documentation, and tooling retain their own categories. Each file belongs to exactly one category; specific rules precede source-directory fallbacks, and unmatched paths remain visible as Unclassified. Generated EIP paths reuse the existing generator manifest. Update these rules when introducing a new repository surface. Classification loads the report script, rules, and generator manifest together from the trusted default-branch revision that runs the workflow (`github.sha`), including for PRs targeting template branches without repository automation. Rule changes take effect after merging into the default branch. The workflow never executes PR head code or requires a model key or third-party bot.

Statistics cover the current PR diff, not accumulated commits. Renames count once under their new path, removals retain their old path, and inline tests remain classified with their source file. GitHub line counts describe textual changes, not review risk; binary changes and pure renames may report no textual delta. If the files API returns fewer files than the PR reports (including its 3,000-file limit), the comment explicitly marks all statistics as incomplete. Long file and component lists are shortened to fit the comment while preserving statistics for every returned file. Reports collected across a concurrent head/base change are discarded; the next PR event refreshes the comment.

## PR Labels

The labeling job in the [PR Labels workflow](.github/workflows/pr-labels.yml) adds changelog labels when a PR is opened or marked ready for review. That job does not run on each push or label edit; the independent compatibility-review notice also refreshes on pushes and reopening. Draft PRs skip code CI; marking a PR ready starts the applicable path-filtered checks, and later code pushes rerun them. Labels do not gate CI. Open work in progress as a draft to avoid spending CI time before review. Write the usual Conventional Commit title; no manual label step or extra merge gate is required:

| Title type                                          | Label           |
| --------------------------------------------------- | --------------- |
| `feat`, `perf`                                      | `enhancement`   |
| `fix`, `revert`                                     | `bug`           |
| `docs`                                              | `documentation` |
| `chore`, `refactor`, `test`, `ci`, `build`, `style` | `chore`         |

A `!` in the title or a `BREAKING CHANGE:` / `BREAKING-CHANGE:` footer adds `breaking-change` on these events. Describe the impact and migration in the PR body. Existing type labels are preserved; unknown title types and legacy `a13n-` scope aliases get advisory notices. Later title edits do not relabel the PR; adjust labels directly when needed. Use `enhancement` or `bug` for user-visible changes rather than leaving them as `chore`. Labels are classification hints, not a guarantee that compatibility has been reviewed. The metadata-only workflow never checks out or executes PR head code.

Release notes always retain breaking entries that match the channel's paths; `chore` and `skip-changelog` omit non-breaking entries. Other labels take precedence in this order: `enhancement`, `bug`, `documentation`. A `perf` title with `enhancement` and no `bug` or `documentation` goes under Performance. Without a category label, `feat`, `fix`/`revert`, `perf`, and `docs` supply the category. The generator uses the live PR title (or recorded title for a direct commit) and the recorded commit body. It does not read the live PR body. If you add a breaking footer to the PR body later, apply `breaking-change` directly. See the [release-notes guide](.github/release-notes/README.md) for selection and rendering details.

### Canonical Scopes

Use `type(scope): summary` with one primary scope from this table. Agents use these scopes for commits and PR titles; human contributors can use ordinary titles without blocking a merge.

| Scope             | Use for                                                              |
| ----------------- | -------------------------------------------------------------------- |
| `harness`         | Embeddable execution foundation and Environment execution            |
| `stream-protocol` | Shared observation and stream protocol                               |
| `harness-ui`      | Harness UI application, terminal, and WebUI                          |
| `service`         | Service runtime, API, deployment, and Environment management         |
| `console`         | Service's browser Console                                            |
| `envd`            | Envd daemon, EIP, Python client, and sandbox image                   |
| `logging`         | Independent logging library                                          |
| `ui`              | Shared `frontend/packages/a13n-ui` only                              |
| `environments`    | Cross-owner Environment changes spanning Harness and Service or Envd |
| `docs`            | Cross-cutting documentation and contributor guides                   |
| `site`            | Public website, blog, and documentation site infrastructure          |
| `release`         | Release tooling and publication maintenance                          |
| `ci`              | Continuous integration and verification automation                   |
| `deps`            | General dependency maintenance                                       |
| `repo`            | Repository-wide work without a more specific owner                   |

Keep the `a13n-` prefix in package, distribution, executable, directory, and release tag names; omit it in title scopes. Use the owning scope for a single-owner Environment change, and name features or modules such as ACP, MCP, Composer, WebUI, or Browser in the summary. Use `chore(release):` for pin-only release maintenance.

## Releases

Create a stable release with canonical version `X.Y.Z` or a release candidate with `X.Y.Z-rc.N`, where `N` is a positive integer without leading zeroes. The release tag must point to a commit whose required CI checks have passed. Keep source project versions at `0.0.0` and workspace dependencies unversioned. Do not commit release-only version bumps: each release workflow injects the tag version and the owning table from root `release-dependencies.toml` into its known manifests and lock files in the ephemeral checkout, validates the resulting source, and then builds and publishes it. Release workflows do not repeat the full CI test or lint suites. Harness and Harness UI release workflows only prepare versions, build distributions, publish them, and create GitHub Releases; they do not run artifact checks, dependency compatibility matrices, or application/native-runtime smoke checks. Their validation belongs to local development and CI. The canonical cross-ecosystem RC identity is `X.Y.Z-rc.N`; Python package metadata and artifact names use its standard PEP 440 normalization, `X.Y.ZrcN`.

Release workflows reuse the existing GitHub Environments and their secrets; environment names are infrastructure identifiers, not package names. Keep these environment names when renaming components, and update their deployment tag policies to match the owning workflow's canonical release tag pattern instead of creating replacement environments. Preserve other environment protection settings.

GitHub Releases remain authored by GitHub Actions. The first notes line is `Release initiated by @<account>.`, using `GITHUB_ACTOR`, the account that pushed the release tag. Workflow reruns retain that original attribution rather than using the rerun initiator. Local notes previews omit the attribution when `GITHUB_ACTOR` is unset. Entries use the GitHub PR title or commit subject, stripping recognized Conventional Commit types and eliding a scope that matches the release channel. Other scopes remain visible in bold. Each listed PR credits its author, GitHub-linked authors and co-authors from the PR commits and the merged commit, and submitted reviewers. The Contributors section deduplicates those accounts and the release initiator; excluded PRs do not contribute accounts. See [the release-notes guide](.github/release-notes/README.md) for attribution details.

GitHub Release creation is retry-safe: when the canonical tag already has a Release, the shared creation script succeeds without changing its notes or assets or comparing them with a rebuild. Lookup failures other than a missing Release remain errors. Read-only notes previews still render even when a Release exists.

When bootstrapping an empty registry namespace, publish dependency owners before their consumers:

1. publish the a13n-envd release so `a13n-envd` and `a13n-envd-client` exist;
2. publish the independent a13n Logging release so `a13n-logging` exists; this can run independently or in parallel with the a13n-envd release;
3. publish the Harness release group after compatible `a13n-envd-client` and `a13n-logging` releases are available;
4. publish Harness UI after compatible releases of its dependencies are available from PyPI;
5. publish a13n Service after its compatible library dependencies, including `a13n-logging`, are available.

Harness releases use `release/a13n-harness-v<version>`. The workflow assigns exactly the same version to `a13n-harness` and `a13n-stream-protocol`, pins the published Protocol dependency to that exact Harness version, builds both wheels and source distributions, publishes them through the `harness-pypi` environment, and attaches all four artifacts to one GitHub Release.

Cross-group dependencies live in root `release-dependencies.toml`, following the [dependency compatibility lines](spec/repository-model.md#dependency-compatibility-lines). Review bounded requirements when consuming newer APIs or crossing a breaking compatibility line; do not bump them for every dependency patch. Harness UI and Service each pin both Harness-group dependencies to the same exact reviewed version. When releasing Harness, review whether both consumers should advance their pins and validate the updated consumers before publication. Harness and its consumers constrain Pydantic AI to one reviewed minor line; update that line only with compatibility validation. Release preparation preserves exact same-version dependencies within the Harness group.

When updating Harness pins in `release-dependencies.toml` (patch, minor, major, or RC), `Automation CI` runs release-tooling validation plus a Python 3.13 `--no-sources` smoke check against the published dependencies for each consumer whose pin changed. The check uses `--refresh-package` for both `a13n-harness` and `a13n-stream-protocol` so stale uv index metadata cannot hide a newly published release. Because `release-dependencies.toml` stays outside package `pyproject.toml` manifests, pin-only updates do not trigger product CI suites or development image rebuilds.

Harness UI releases use `release/a13n-harness-ui-v<version>`. The UI version advances independently. The workflow injects its exact Harness-group pins and bounded independent dependency requirements, builds the private WebUI into the sdist and wheel alongside the Python CLI and reusable App, publishes through `agent-ui-pypi`, and attaches the two artifacts to one GitHub Release. The GitHub Release follows Python publication; no Harness UI image is built or published. The private frontend has no independent npm publication. Publish the required Envd release (daemon, client, and sandbox images) before its consumers. Publish the reviewed Harness and Stream Protocol release before the independently versioned Harness UI and Service releases that pin it. Confirm each dependency's published artifacts are available before publishing its consumer.

Local EIP derives its canonical native version from installed `a13n-envd-client` metadata, not a packaged version file or a latest-release lookup. Automatic acquisition requires public access to the co-versioned daemon's archives; a private repository does not provide anonymous download access. This runtime prerequisite does not gate publication. Source client version `0.0.0`, missing metadata, or invalid metadata blocks only managed acquisition; source development can use an explicit validated executable override. Full Control does not require managed acquisition.

a13n Logging releases use `release/a13n-logging-v<version>` and advance independently of Service, Harness, and Harness UI. The workflow versions only `a13n-logging` and its root lock entry, builds its wheel and source distribution, publishes through the existing `foundation-pypi` environment using `PYPI_TOKEN`, and attaches both artifacts to one GitHub Release. The environment's deployment tag policy must allow `release/a13n-logging-v*` alongside `release/a13n-service-v*`; the token must permit publishing `a13n-logging`. No new environment is required.

a13n Service releases use `release/a13n-service-v<version>`. The workflow versions the repository root and `a13n-service`; it publishes only the `a13n-service` Python distribution through the `foundation-pypi` environment, the a13n-service image for `linux/amd64` and `linux/arm64`, and the Helm Chart at the same version as `oci://ghcr.io/converge-ai-labs/charts/a13n-service`, and attaches the Compose files `a13n-service.yaml`, `a13n-service-quickstart.yaml`, and `a13n-service-browser.yaml`, with their Service images pinned to the release, to the GitHub Release. Service also publishes the companion `a13n-browser` runtime image at the same version for `linux/amd64` and `linux/arm64`. Service promotes `latest` after publishing the chart and GitHub Release. The independent Browser image workflow owns Browser `latest`; it rebuilds on relevant main changes, weekly, and manually, testing each architecture before publishing. RCs do not advance `latest`. Environment sandbox images remain owned by Envd, not Service. Its reviewed sandbox pin must already exist in GHCR. The [Service Environment provider contract](spec/a13n-service/08-providers.md#environment-providers) owns the reviewed daemon and sandbox selection. Service takes its Python client range and exact Harness and Stream Protocol pins from `release-dependencies.toml` ([Dependency Compatibility Lines](spec/repository-model.md#dependency-compatibility-lines)) for publication. It excludes and does not republish `a13n-logging`, Harness, or Harness UI, and selects compatible published Harness libraries through its own dependency management.

The Service release prepares Console and Skill assets in the locked workspace before injecting publication metadata. The Python publish job and both Service image platforms consume the same built wheel. The `release-wheel` stage exports third-party constraints from the release revision's `uv.lock` with `uv export --locked --no-dev --package a13n-service --no-emit-workspace`. It applies those constraints when installing the wheel and its published dependencies without workspace sources.

When release packaging inputs change, Service CI builds the `a13n-service:wheel-smoke` image with matching wheels from the checkout and checks the installed `sqlalchemy`, `alembic`, `fastapi` and `starlette` versions against `uv.lock`. Before publication, the release workflow tests the installed Service wheel against its published Python dependencies and the reviewed sandbox. It runs a process, pages through its retained output, releases both, and verifies that the HTTP recovery path can replace a confirmed closed Session from a checkpoint on the same Device generation.

If the Service release fails after PyPI and both images are published, resume it from `main` with `gh workflow run release-a13n-service.yml --ref main -f resume_run_id=<original-run-id>`. Resume while the original Python build artifact is still retained. The workflow checks the original publication jobs and tag commit, verifies both exact images in GHCR against that commit, and resumes the chart, GitHub Release, and stable image promotion without rebuilding or republishing exact artifacts. Run the same resume again with the original tag-run ID if a resume attempt fails. An existing draft GitHub Release must be completed before promotion can proceed. Keep the original tag unchanged.

After promotion, the template job verifies that Service `latest` still points to the release digest, then advances only the `service_version` default on `template/app-plugin` with a normal Git commit. It skips release candidates and equal or older versions. The template branch owns its own checks; this mechanical update does not run a new verification matrix or modify existing generated projects.

a13n-envd releases use `release/a13n-envd-v<version>`. The workflow versions the Cargo workspace, `a13n-envd-client`, and their lock files with one canonical release identity. It builds the Python wheel and source distribution concurrently with Linux GNU and macOS tar archives plus Windows x64 and ARM64 ZIP archives. After every distribution and the crate package validate, the workflow creates the GitHub Release with the Python distributions, native archives, and `SHA256SUMS`, before publishing `a13n-envd-client` to PyPI with `PYPI_TOKEN` from the `agent-envd-client-pypi` environment. Crate publication uses `CARGO_REGISTRY_TOKEN` from `agent-envd-crates-io` and is independent of client publication. The standard, slim and desktop sandbox variants publish only after both registry jobs succeed. Standard and slim tooling copy slim daemon artifacts, desktop copies ordinary artifacts, and opt-in VM images copy VM artifacts; `SANDBOX_VARIANT` selects `standard` (the default), `slim` or `desktop` in the shared Dockerfile. Its Debian 13 (Trixie) runtime copies the two Linux binaries from the same workflow's `build-binaries` artifacts instead of recompiling Rust under QEMU; both Linux targets build natively on Ubuntu 24.04 runners. Ordinary and slim binaries exclude VM backends. All six targets publish ordinary and `-slim` archives; slim disables default Cargo features, while ordinary enables the default `desktop` feature. Linux adds opt-in `-vm` archives and a second image axis (`ENVD_VARIANT=vm`), independent of `SANDBOX_VARIANT`; VM builds enable the `vm` Cargo feature, install `protoc`, and select BoxLite's prebuilt-runtime mode (`BOXLITE_DEPS_STUB=2`). Microsandbox runtime bytes are embedded once through an Envd static. VM images use `vm`, `slim-vm`, and `desktop-vm` stable tags, `dev-vm`, `dev-slim-vm`, and `dev-desktop-vm` development tags, and corresponding exact-version suffixes. RCs advance no stable selectors. The image job extracts each archive into `tmp/sandbox-binaries/{amd64,arm64}/a13n-envd` and selects `ENVD_BINARY_SOURCE=prebuilt`. Each target image verifies the daemon's flavor and version before publication. Local image builds default to `ENVD_BINARY_SOURCE=source`, compiling the current checkout with the Trixie Rust builder and sharing the release runtime stages. Development publication also selects `ENVD_BINARY_SOURCE=prebuilt`: it builds the same checkout on native `ubuntu-24.04` (AMD64) and `ubuntu-24.04-arm` (ARM64) runners with per-target Cargo caches, then downloads both same-run binaries into the image job. QEMU is used only for image packaging, not Rust compilation. Release retries use the published version to skip existing releases; they do not compare rebuilt native or crate bytes. Standalone installers own archive SHA verification using the published `SHA256SUMS` file. A visible GitHub Release proves native assets are available, not that registry or image publication completed. Successful completion of the overall workflow is the all-channel completion signal. Linux binaries target the current GitHub-hosted Ubuntu/glibc baseline; use the sandbox image for `linux/amd64` and `linux/arm64` when a fixed userspace is required.

After all Envd release publication jobs succeed, the promotion job sets the sandbox aliases and commits `a13n-envd/stable.txt` to the independent `release-metadata` branch, creating it without source history when absent. It uses the job's `GITHUB_TOKEN` with `contents: write`; no new secret, PAT, GitHub Pages configuration, or manual branch creation is required. Repository and organization policies must allow this token to create and fast-forward that branch. If a ruleset covers all branches, allow the metadata publication without weakening `main` protection. If writing metadata fails, rerun the promotion job. It rechecks all six aliases before writing the pointer, even when the last attempt already moved the aliases. A newer alias blocks an older attempt, and RCs skip the job. The pointer first becomes available after a stable release containing this automation completes; until then, use explicit `--version` installation/update commands. The [Envd release contract](spec/a13n-envd/08-protocol-source-client-and-generation.md#compatibility-and-release) owns discovery and publication semantics.

After each stable Envd release, update the Envd dependencies of Harness UI and Service and publish a new version of each consumer. Once the daemon archives, Python client, and sandbox images are published, raise the `a13n-envd-client` minimum for both consumers in `release-dependencies.toml` to the new Envd version. Keep the upper bound within the reviewed compatibility line, and review Harness's client requirement when that line changes. Update Service's reviewed managed Envd version, which also selects its default sandbox image tags. Before publishing the next version of each consumer, verify that Harness UI selects the matching managed daemon from the installed client and that Service installs the pinned daemon and selects the published sandbox images.

For a Service release that requires HTTP Session loss evidence, publish the Envd daemon, client and sandbox images that support it first, then publish the matching Harness and Stream Protocol pair. Update Service's reviewed daemon version, default sandbox and exact Harness-group pins to those published artifacts before publishing Service. The release check must use the installed Service candidate and its default HTTP sandbox to close a Session, retain its checkpoint and verify that an ordinary borrow can open a replacement. A failed recovery check blocks publication. Envd 0.12.0 does not supply the required responder identity; a successful connection, live attach or close against it does not cover recovery after loss.

Envd CI runs common native/EIP tests on slim, desktop-specific checks on ordinary builds and VM-specific checks on Linux VM builds. The parallel size matrix builds the same native flavor/target combinations with the unchanged release profile, packages them with the repository license, and checks binary/archive budgets of 28/14 MiB for slim, 32/16 MiB for ordinary and 224/128 MiB for VM builds. All remain below the updater's 256 MiB limit. Linux VM binaries must contain exactly one complete Microsandbox runtime archive. Measurement failures fail the required daemon gate and retain JSON reports. The trusted `workflow_run` reporter updates one PR comment from those reports, including fork PRs, without executing PR code with write permission. The reporter becomes active after its workflow reaches the default branch.

Service SDKs release from the independent `converge-ai-labs/a13n-sdk-{python,go,rust,typescript}` repositories, and the remote CLI from the Rust SDK repository, not from tags in this repository. Follow the owning repository's contributor and release guides.

An RC publishes the same registry and downloadable artifact set as its corresponding stable channel and creates a GitHub prerelease. A stable release creates a normal GitHub Release. Pushing the component tag also generates its changelog automatically from Git history: first-parent commits qualify through product source, user docs, and shipped asset paths. Changes that only match shared paths are grouped separately, except breaking changes. A Dependencies section shows the net change in the channel's release requirements between the two tags. [PR labels](#pr-labels) and commit markers determine categories and exclusions. Comparison bases come from the same channel and must be ancestors of the release tag: an RC uses an earlier RC for the same target, otherwise the preceding stable release; a stable release uses the preceding stable release. Service requires a published GitHub Release at the comparison tag. The Full Changelog link is explicitly a repository-wide comparison. Optional reviewed notes at `.github/release-notes/<component>/<version>.md` add highlights or upgrade instructions, without introducing a required release step. See [the release-notes guide](.github/release-notes/README.md) for scope details and read-only preview.

A push to `main` that changes a development image input builds and publishes only the affected images through [Development Images](.github/workflows/images.yml). Service and standard sandbox use mutable `dev` tags; slim and desktop sandboxes use `dev-slim` and `dev-desktop`, without per-build `sha-*` tags. Manual development-image publication is restricted to `main`. The OCI revision label retains the source commit; use an image digest when an exact deployment reference is needed. Development publication does not repeat image smoke tests. Overwriting `dev` does not guarantee removal of older GHCR package versions; no automatic registry deletion or retention job is configured. An RC image publishes only its exact `X.Y.Z-rc.N` tag (plus the variant suffix for slim and desktop sandboxes) and never modifies stable selectors. Stable releases publish exact `X.Y.Z` tags (with sandbox variant suffixes), then [promote the stable aliases by digest](spec/repository-model.md#release-identity). Exact-image jobs reuse a previously published tag only if both platforms match the release version and revision. If promotion is interrupted, rerun the failed job to finish the alias set; a newer version already visible on any Envd alias blocks older runs from modifying the set. Use release commits containing the promotion workflow for maintenance releases too. Release image builds check `BUILD_VERSION` against the installed Python distribution or compiled daemon version, not only OCI labels. Service and Harness UI read their actual installed Python metadata at runtime; Service's optional deployment/Worker build label does not replace its OpenAPI or CLI package version. The sandbox daemon embeds Cargo's package version. Replace each placeholder registry secret in its scoped GitHub Environment before the corresponding release.

After image promotion reaches `main`, do not rerun image publication from an older workflow revision, including with **Re-run all jobs**. GitHub uses the tag's original workflow and older jobs write stable aliases directly. For an eligible failed Service tag run, use the Service resume procedure above from the updated `main` with the original run ID. It checks the existing exact images without running the old image jobs. For other releases that still need image publication, use a new release version on a commit containing the promotion workflow and leave the old tag unchanged.

## Database Changes

Database changes follow the migration contract in [DEVELOPMENT.md](DEVELOPMENT.md#migrations).

Do not create Alembic revision files manually or autogenerate against an existing developer or shared database. Generate every `a13n-service` revision through the stable repository target:

```bash
make db-migrate msg="describe the schema change"
```

The target starts the local PostgreSQL service when needed, rebuilds schema history in a disposable database, autogenerates and formats the revision, and removes the temporary database. Review the generated migration rather than treating a clean model diff as proof of safety. A new table belongs in its package's `tables.py`, declares its trigger rules there and is registered in the distribution's `tables` ([Service layout](spec/a13n-service/02-layout.md)); the migration environment renders those rules into the revision.

A schema-change pull request must explain lock duration, scans or rewrites, rolling old/new compatibility, index strategy, bounded backfill, interruption and rerun behavior, and rollback or forward repair. Prefer additive expand-and-contract changes. The shared image auto-migrates `all` and `control` replicas under advisory locking; deployments with a dedicated migration job disable replica auto migration. Worker-only processes never migrate.

After merging or rebasing schema changes, run `uv run --locked python scripts/check_migration_heads.py`. This database-free check reads the Harness UI and Service OSS Alembic graphs and reports every conflicting head and revision file. The pre-commit hook always runs it, including merge commits whose migration files have no textual conflict. Reconcile concurrent branches with a reviewed merge revision; preserve revisions that may already be applied.

Run migration graph, clean-upgrade, schema-parity, and relevant PostgreSQL lock/concurrency tests. Record any required timeout override and its rationale in the pull request.

## Documentation Changes

- Keep user-facing documentation in `docs/` and keep each continuous Markdown paragraph on one source line; preserve semantic line breaks, separate list items, tables, and code blocks. The shared `.mdformat.toml` rule applies through the existing formatting hooks and `make lint`.
- Lead with Agent Foundation's own product boundaries: Harness is the foundation; Harness UI is the playground and interactive workbench; Service operates managed agents. Describe user outcomes before implementation details.
- Target each documentation section to its primary audience and mental model:
  - **Harness and Stream Protocol (`docs/a13n-harness/`, `docs/a13n-stream-protocol/`):** Write for Python developers embedding agent execution in their own applications. Center explanations on the three-lifetime separation (build-time `AgentSpec` / `AgentDefinition`, per-run `RunBindings`, and portable `HarnessState`), runnable Python examples, type-safe tool composition, subagent delegation, CodeAct orchestration, and AG-UI event projection.
  - **Harness UI (`docs/a13n-harness-ui/`):** Write for developers and DIY builders using the terminal TUI and browser WebUI. Progress from immediate repository workflows (`/steer`, `/goal`, file and diff inspection) to signature collaboration modes (Live voice, Host Browser, Bot, Coordinator workers) and DIY customization (YAML configuration recipes, Markdown subagents, `SKILL.md` workflows, and Git-backed Content Plugins).
  - **Service (`docs/a13n-service/`):** Write for platform engineers, team administrators, and application integrators operating a self-hosted multi-tenant platform. Focus on deployment and day-2 operations, workspace RBAC and credential governance, Agent Composer with private credential cards, Memory Spaces (including Dreams-style conversation knowledge extraction and candidate diff review), enterprise MCP/OAuth connections with on-demand tool discovery, recurring Schedules, and SDK/HTTP integration.
  - **Environments, Envd, and Logging (`docs/environments/`, `docs/a13n-envd/`, `docs/a13n-logging/`):** Write for infrastructure and sandbox integrators. Contrast Native execution with Envd EIP execution (OS sandboxing, egress domain/credential policies, computer use, device telemetry) and separate target lifecycle management (`EnvironmentProvider`), inert target connectors (`EnvironmentConnector`), and per-run execution scopes (`EnvironmentExecution`).
- Structure pages progressively from shallow to deep without omitting material technical details: open with the user goal and a minimal runnable or actionable path, expand signature capabilities in full concrete depth (complete signatures, field tables, configuration fragments, and lifecycle flows), and group concurrency contracts (`ETag` / `If-Match`, `Idempotency-Key`), failure recovery, and operational bounds into dedicated tables, callouts, or reference sections.
- Write direct, user-centric, anti-defensive prose: state what the product does, how to configure or call it, and how to verify the result. Do not open pages or paragraphs with caveats, apologies, or defensive disclaimers (such as `"X alone does not prove Y"`, `"A reply alone is not evidence"`, `"does not establish"`, or `"without confusing A with B"`). Frame prerequisites, scope limits, and verification steps positively.
- Write precisely, borrowing from ASD-STE100: one term for one meaning, as the owning glossary or specification defines it; one fact or instruction per short sentence; numbered imperative steps for procedures; a named referent instead of an ambiguous "it" or "this".
- Name components as their page titles do: Harness, Harness UI, Service, Console, Stream Protocol, Envd, and WebUI; write `a13n-*` names only as package or binary names in code. Service and overview pages write concept nouns in lowercase (agent, thread, run); Harness and Harness UI pages capitalize defined resources (Agent, Thread, Run, Model, Project). On Service pages a bare "session" is the Service session; elsewhere "Session" is an Envd Session; qualify any other kind. "assistant" names only the model-message role; the actor is the agent.
- Keep third-party framework branding out of product introductions and feature pitches. Retain exact imports, configuration keys, protocol names, integration names, and attribution where needed for accurate technical instructions and licensing; do not invent replacement APIs to hide a dependency.
- Keep README, component entry pages, and package descriptions consistent with implemented capabilities. Distinguish Harness UI's trusted shared instance from Service's managed identities, permissions, and durable execution.
- `docs/` holds Markdown pages and navigation JSON only. English files keep their existing names; translations use `.<locale>.md`, `.<locale>.mdx`, and `meta.<locale>.json`. Each language's navigation orders its pages using the same logical slugs; list every new, moved, or removed page there.
- Start every page with search-intent-driven `title` and `description` front matter (quoting values that contain `: `), plus `sidebarTitle` when the navigation needs a shorter label. Name the concrete user task, capability, and high-value technical terms in `description` so search engines, social previews, and site search surface the page accurately. The site renders the title, so the body does not repeat it as a `#` heading. In the browser title the site follows a page title with its section, as in `Environments | Harness | a13n`, and a section landing page with the `description` of its `meta.json`, so a title does not repeat the section name.
- Write plain Markdown that also reads well on GitHub and in the bundled Harness UI configuration Skill. The site enhances a few portable forms: GitHub alerts such as `> [!NOTE]` become callouts, a fence `title="app.py"` labels a code block, consecutive fences with `tab="Python"` become tabs, and `mermaid` fences render diagrams.
- Keep diagram labels short and prefer top-down layouts that fit the reading column. A diagram may mark node categories with `class Node <category>` using `a13n`, `app`, `store`, `ext`, `success`, `warning`, or `danger` ([Documentation Pages](spec/frontend/design-system.md#documentation-pages)); sequence diagrams write the line as a comment, `%% class Participant <category>`. A diagram must read correctly without categories, as on GitHub. Translated diagrams keep the same node IDs and classes.
- Author and verify English documentation first, then translate user-facing prose into natural, idiomatic technical Chinese (`zh-CN`), preserving meaning, prerequisites, and operational boundaries while avoiding literal machine-translation phrasing or awkward passive clauses. Keep product names, identifiers, commands, and terms such as agent and skill where appropriate. Synchronize affected translations whenever canonical prose changes.
- Link other pages by relative English file path, such as `models.md#credentials`. The site resolves the target in the current language and keeps the canonical English heading IDs in translated pages. Preserve heading count, order, and depth in translations. The site build fails on any broken internal link or anchor.
- Use `.mdx` only for composed pages such as the site home page. Pages under `docs/a13n-harness-ui/` stay `.md` because the Skill bundles them verbatim.
- `frontend/apps/a13n-docs` owns the documentation site: layout, theme, and Service API reference pages generated from `proto/a13n-service/openapi.json`. English pages use unprefixed paths under `/docs/`; translated pages use `/docs/<locale>/`. Pages declare reciprocal `hreflang` links to their published translations (`zh-Hans` for Simplified Chinese) and `x-default` for the English page. Chinese API reference pages differ from the English ones by a few sentences, so they are marked `noindex` and declare no translation. The app also publishes `/docs/sitemap.xml` with every indexable documentation page, and English-only `llms.txt`, `llms-full.txt`, and Markdown under `/docs/md/`; the bundled Harness UI configuration Skill stays English. Machine-readable OpenAPI and Schema downloads remain unchanged.
- Changes to Service OpenAPI summaries or descriptions also require updating `frontend/apps/a13n-docs/lib/locales/openapi.zh-CN.json`, including summaries generated from route function names. See [Service contract exports](proto/a13n-service/README.md).
- Run `make docs-build` after documentation or site changes. It runs localization tests before building, then checks exported pages and links; missing API translations fail before the build.
- The canonical documentation site is [a13n.dev/docs](https://a13n.dev/docs/). The landing page in `frontend/apps/a13n-site` owns the site root.
- The `Site` GitHub Actions workflow builds both applications, publishes build artifacts for pull requests, and deploys `main` to the `a13n-site` Cloudflare Pages project.

## MCP Integrations

The [MCP integrations directory](https://a13n.dev/integrations/) publishes built-in presets and community listings. Maintainers curate the built-in Service presets in `packages/a13n-service/a13n_service/providers/tools/mcp_servers.json` and do not accept unsolicited self-nominations there. Third-party providers can submit one file per server at `frontend/apps/a13n-site/integrations/community/<key>.json`. Community listings appear on the site only.

```json
{
  "key": "example-search",
  "name": "Example Search",
  "description": "Search your team's indexed documents.",
  "url": "https://mcp.example.com/mcp",
  "auth": "headers",
  "header_names": ["x-api-key"],
  "documentation_url": "https://docs.example.com/mcp/",
  "requirements": "Create a read-only API key in workspace settings."
}
```

- `key` must match the filename stem and `^[a-z][a-z0-9-]{0,63}$`. Use single hyphens between words so `mcp-<key>` is a valid Harness UI ID. Choose a key distinct from every built-in preset.
- Use plain text without HTML or Markdown for `name` (1–128 characters), `description` (1–160) and optional `requirements` (1–300). Describe what the tools do and any required accounts, plans or permissions.
- `url` must be a publicly reachable Streamable HTTP MCP endpoint. Link the vendor's official setup documentation in `documentation_url`, not a connector directory. All URLs must use HTTPS, have a public host, omit credentials and fit in 2,048 characters.
- Set `auth` to `oauth`, `none`, `bearer` or `headers`. Only `headers` requires and allows `header_names`: 1–32 distinct lowercase [HTTP header names accepted by Service](spec/a13n-service/04-resources.md#connections), never values. Use `bearer` for `Authorization`.
- If you publish a “Connect with a13n” section on your own docs site, link to [Service tools](https://a13n.dev/docs/a13n-service/tools/) or [Harness UI MCP](https://a13n.dev/docs/a13n-harness-ui/mcp/) there and include your section URL in `a13n_guide_url`. Omit `logo_url` and any other fields.

In the PR description, disclose your affiliation and explain how you verified the endpoint, authentication and tool discovery. Omit credentials and private output. Run `pnpm --dir frontend --filter a13n-site run test` and preview your listing with `make site-serve`. Maintainers may remove stale or broken listings.

## Blog Posts

- `frontend/apps/a13n-site/posts/` holds one folder per post, named by its slug, which is also its address: `posts/<slug>/index.md` publishes at `https://a13n.dev/blog/<slug>/`. Write the slug as lowercase words joined by hyphens, and keep a published folder's name.
- English `index.md` is required. Add `index.zh-CN.md` beside it to publish at `https://a13n.dev/blog/zh-CN/<slug>/`. Translate the title, description, and body; retain the original date, author profiles, report attribution, and heading order and levels so both editions share section links. Link to Chinese blog posts and documentation where available.
- Start each edition with front matter: `title`; `description`, the line under the title that also describes the page to search and social previews; `date` as `YYYY-MM-DD`; and `authors` as a list of names or profiles. A profile contains `name`, `url`, and `avatar`, with HTTPS URLs; it renders a linked avatar and name and adds the profile to the article's structured data. For example, `authors: [{name: Zhongsheng Ji, url: 'https://github.com/Wh1isper', avatar: 'https://avatars.githubusercontent.com/u/43375501?s=80'}]`. Plain names remain supported. The build rejects a post with a missing or invalid field.
- An article adapted from a report can credit its source with optional `report` front matter: `title`, `url`, and `author` containing `name`, `url`, and `avatar`. URLs use HTTPS. The page shows the report author's avatar and source link, and cites the report in structured data; `authors` still names the adapted article's authors.
- Write plain Markdown that also reads well on GitHub: one source line per paragraph, `##` sections, `###` subsections, GFM tables, and footnotes for notes. Section headings automatically populate the page's table of contents, shown beside the article on wide screens and in a disclosure above the text on smaller screens. The first paragraph is the lede, and a blockquote is set as a pull quote. A fence `title="path/to/file.py"` names a code block; untitled blocks show their language as on the documentation site and use its code palette.
- Use `<details>` and `<summary>` for supporting material that readers can expand. Leave blank lines around the Markdown inside them. Inline HTML, like SVG figures, is trusted repository source and must be reviewed with the post. Wide tables scroll within the reading column on phones.
- An image alone in its paragraph becomes a figure captioned by the image title; a leading `Figure 1.` is the caption's label, as in `![Timeline of a session moving between workers](timeline.svg "Figure 1. Worker A stops.")`. Use `图 1.` for the label in Chinese captions. Keep one copy of each image beside `index.md` and use the same relative path in both editions.
- Draw diagrams and the optional `cover.svg` as SVG with the site's drawing classes instead of colors, so they take the page's faces and lines: `pf` faint, `pl` ink, and `pa` indigo lines; `fa` indigo, `fi` ink, and `ff` gray fills; `band` for an indigo tint; and `pt` for mono labels, with `ink` or `acc` for emphasis. `dash`, `thin`, and `thick` modify a line. The post page shows the cover's drawing alone, cropped to its lines; the index shows its labels where they stay readable. Diagrams keep their drawn width on phones and scroll sideways.
- Benchmark covers retain their numbers and labels using `class="benchmark-cover"`; `cover-detailed` and `cover-compact` groups provide the wide and narrow layouts. Their original view box is preserved so the labels remain part of the composition.
- Preview with `make site-serve` at `/blog/`; edits reload the page. Each post gets a generated social card at `/blog/<slug>/og.png`, so keep `og.png` out of the source folder. The Chinese routes under `/blog/zh-CN/` have their own previews and RSS feed. Run the site tests and `make site-build` to generate both editions and feeds and validate canonical sitemap entries.

## Specification Changes

- Keep accepted product and architecture design in `spec/`.
- State the resulting design directly and consistently.
- Keep alternatives under debate, open questions, meeting notes, progress, and issue history in GitHub Issues.
- Link the issue that established the motivation and agreement from the pull request rather than copying its discussion into the specification.

See [spec/repository-model.md](spec/repository-model.md) for the normative repository boundaries.

## Writing Issues and Pull Requests

Agents must follow the writing guidance in this section when drafting or updating Issue and PR titles and bodies. Human contributors may adapt it at their discretion; this section adds no mandatory writing format for humans. Existing contribution and validation requirements still apply.

Before creating an Issue, read the applicable repository template under [`.github/ISSUE_TEMPLATE/`](.github/ISSUE_TEMPLATE/) and follow its title prefix, body fields, and required checks. This applies equally to browser, CLI (including `gh issue create`), and API creation. When supplying a title and body directly, reproduce the template's structure explicitly; do not substitute commit or PR title conventions for the Issue template. Verify the title and body against the selected template before submitting.

Start the main description with a concise explanation that a reader unfamiliar with the discussion can understand: the triggering scenario, the problem and its impact, and the desired or resulting behavior. Use the existing Issue problem field or PR Summary rather than adding a duplicate overview.

- In Issues, distinguish observed behavior, desired outcomes, and proposed solutions or open decisions. Label uncertain causes and proposed flows explicitly.
- In PRs, explain the final before/after behavior and material boundaries or compatibility effects. Keep the explanation and any visuals aligned with the final diff as scope changes. Avoid work logs and file inventories as substitutes for explaining the change.
- Choose the smallest view that clarifies the point: Mermaid for interactions, flows, or states; a short `diff` for a local change; pseudocode for logic; a shallow text tree for calls or file responsibilities; or a table for comparisons. Use a visual when it makes relationships or changes easier to understand; a short paragraph is enough for a simple correction.
- Place each visual beside the brief text it supports. Keep only the participants, steps, files, or states needed to understand the issue or change. Use concrete names and keep facts separate from proposals in diagrams as well as prose.
- Use GitHub-native Markdown and fenced code blocks, including `mermaid` for diagrams. Do not rely on HTML artifacts or external interactive pages for the explanation. GitHub supports Mermaid in [Issues and pull requests](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/creating-diagrams).

Keep reproduction steps, constraints, implementation details, and validation in the relevant sections after the opening explanation. Scale detail to the change instead of filling every available visual format.

For PR validation, briefly explain how the changed behavior was verified and identify material gaps or known failures. Focus on relevant regression coverage, necessary manual or real-provider checks, and evidence not apparent from CI. Use GitHub checks as the source of CI status rather than copying routine CI, formatting, diff-check, or commit-hook results into the body. Include exact commands only when needed for reproduction or review. Simple changes may need only a sentence; do not invent manual checks or a fixed checklist to fill the section. This presentation guidance does not reduce required local validation or CI gates.

## Pull Requests

A pull request should:

1. Link the relevant issue when one exists.
2. Explain the motivation and material changes. For significant design changes, explain the current need for added mechanisms and the effect on understanding and maintenance cost, using the [code quality principles](DEVELOPMENT.md#code-quality-and-design). Routine changes need only a proportionate explanation.
3. Update affected specifications, docs, tests, and automation.
4. Summarize validation evidence and material gaps following the [PR writing guidance](#writing-issues-and-pull-requests).
5. Request reviewers according to `MAINTAINERS.md`.

Keep commit messages in English. Credit human [champions](#champions) who helped shape and validate a shipped change with a `Co-authored-by: Name <email>` trailer on a PR commit or the squash merge commit. Use an email linked to the champion's GitHub account so the generated release notes can credit them.

Do not add an agent as a co-author. If assistant attribution is required, use only:

```text
Assisted-by: NAME <email>
```

### Agent Attribution

If an agent materially writes or modifies changes in the PR, start the PR body with a visible Markdown blockquote before `## Summary`, even if a human opens the PR. Review or advice alone does not require attribution. Use this format:

```markdown
> This pull request includes changes prepared by <agent tool> using `<model ID>` on behalf of @<human GitHub username>.
```

Name the actual agent tool and model that produced the changes, and use the GitHub username of the human responsible for the contribution. If multiple tool/model pairs materially contributed, use one quoted paragraph per pair in the same blockquote. Confirm any unknown details before posting; do not guess. Attribution identifies responsibility; the PR checklist records whether the human author has reviewed and understood the changes.
