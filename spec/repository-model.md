# Repository Model

## Purpose

This document defines the normative content and workflow boundaries of the Agent Foundation repository. It separates published documentation, accepted design, collaborative discussion, implementation, and contributor operations so that each durable fact has one clear home.

## Repository Surfaces

| Surface           | Responsibility                                                                                                          | Excludes                                                                                                          |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| `docs/`           | User-facing documentation written as Markdown and published as the project documentation site                           | Design drafts, issue history, progress tracking, and implementation planning                                      |
| `spec/`           | The current accepted product and architecture design                                                                    | Discussions, RFC drafts, alternatives still under debate, meeting notes, issue transcripts, and progress tracking |
| GitHub Issues     | Primary venue for proposals, open questions, design discussion, coordination, and progress tracking                     | Normative design or implementation state                                                                          |
| Pull requests     | Reviewed mechanism for changing specifications, documentation, code, tests, and repository automation                   | Long-running discussion that belongs in an issue                                                                  |
| `CONTRIBUTING.md` | Contributor setup, local development, validation, and pull-request workflow                                             | Product or architecture design                                                                                    |
| `DEVELOPMENT.md`  | Repository-wide code quality principles and engineering conventions with explicit component scope                       | Product semantics, package-specific commands, and rollout history                                                 |
| `AGENTS.md`       | Concise operational guidance for coding agents working in the repository                                                | Detailed design owned by `spec/` or engineering standards owned by `DEVELOPMENT.md`                               |
| `frontend/`       | Private pnpm workspace: application sources under `apps/`, shared UI sources under `packages/`                          | Python/Rust workspaces, standalone SDKs, generated assets, and independently published npm libraries              |
| `deploy/`         | Reviewed deployment assets by platform: `docker/` image builds and Compose, `kubernetes/` Helm Chart, and `monitoring/` | Application source, generated images, credentials, and environment-specific secrets                               |
| `e2e/`            | Opt-in end-to-end tests against deployed processes; Service owns `e2e/service/`                                         | In-process package tests, manual review tools, and production dependencies                                        |
| `dev/`            | Local development tools, manual review launchers, and shared external-service fixtures                                  | Automated end-to-end suites and production packages                                                               |
| `examples/`       | Runnable, tested developer examples of public integration and extension boundaries                                      | Normative design, published user documentation, production packages, and release artifacts                        |
| `packages/`       | Python 3.13 uv workspace packages whose distribution names use the `a13n-` prefix                                       | Design discussion and unrelated generated artifacts                                                               |
| `crates/`         | Rust workspace crates, including the native `a13n-envd` daemon                                                          | Python packages and local reference repositories                                                                  |
| `sdk/`            | Ignored optional checkouts of independently maintained Service SDK repositories                                         | Root language workspace membership, service implementation, and generated release artifacts                       |
| `proto/`          | Language-neutral protocol IDL and the Service contract exports                                                          | Handwritten language-local implementations, release artifacts, and normative design prose                         |

There is no repository-local `issues/` directory. "Issues" means the repository's GitHub Issues.

Workspace membership does not by itself select a release group. The Harness release group contains `packages/a13n-harness` and `packages/a13n-stream-protocol`; one `release/a13n-harness-v<version>` tag assigns the same version to both Python distributions and publishes them through one workflow. The published Stream Protocol artifact requires the exact Harness version. `packages/a13n-harness-ui` releases independently through `release/a13n-harness-ui-v<version>` and its published artifacts pin Harness and Stream Protocol to one exact reviewed release. Source manifests keep workspace dependencies unversioned and project versions at `0.0.0` so uv resolves local members during repository development. Release versions follow the stable and RC forms defined by [Release Automation](#release-automation). a13n Service releases exclude these packages and pin Harness and Stream Protocol to one exact reviewed release.

`packages/a13n-logging` is a shared library with an independent `release/a13n-logging-v<version>` release channel. Its workflow versions and publishes only the `a13n-logging` Python distribution through the existing `foundation-pypi` environment. a13n Service releases neither version nor republish logging. Consumers retain unversioned source workspace dependencies and consume published logging independently of their own release versions.

Environment execution contracts, portable state and codecs, operation helpers, native/EIP connectors, and execution implementations belong to `packages/a13n-harness` under `a13n_harness`. Target management contracts and vendor lifecycle implementations belong to `packages/a13n-service` under `a13n_service`; Service reuses the Harness execution definitions and shared types. There is no independent `a13n-environment` distribution, source package, or release channel. Execution support follows Harness releases and management support follows Service releases. Existing persisted state and EIP formats remain unchanged. [Environment Execution](a13n-harness/08a-environment-execution.md) and [Service Environment Management](a13n-service/06a-environment-management.md) own the boundary.

`packages/a13n-envd-client` participates in root Python development and validation but is versioned and published with `crates/a13n-envd` by the a13n-envd release workflow. Harness and Harness UI consume a compatible published version. The client owns only EIP transport/session behavior and never discovers, downloads, installs, or launches the native executable. Other release-group exceptions require an explicit owning specification and release workflow rather than inference from directory placement.

a13n-envd native releases publish immutable archives for Linux, macOS, and Windows x86_64/ARM64 plus `SHA256SUMS`. Repository-owned POSIX shell and Windows PowerShell installers bootstrap installations. The native `a13n-envd update` command owns subsequent release acquisition and executable replacement, including Host-selected versioned destinations. Hosts retain version selection and daemon lifecycle; there is no install database. The detailed installation and update contract is owned by [Protocol Source, Client, and Generation](a13n-envd/08-protocol-source-client-and-generation.md#executable-distribution-and-installation).

Harness UI resolves its native a13n-envd version from the installed `a13n-envd-client` distribution, which is co-versioned with the daemon. Its wheel and sdist contain neither a separate native version resource nor per-target asset metadata, hashes, or native binaries. The application lazily acquires only the current target for Local EIP; Native and extension Providers do not use this Host runtime cache. The detailed ownership is defined by [Projects, Threads, and Environments](a13n-harness-ui/04-projects-threads-and-environments.md#local-eip-runtime).

a13n Service SDKs live in the independent `converge-ai-labs/a13n-sdk-{python,go,rust,typescript}` repositories. Optional local checkouts can live under ignored `sdk/{python,go,rust,typescript}` directories, but are not tracked entries, submodules, workspace members, or inputs to main-repository build, test, documentation, and release gates. The Rust SDK repository also owns the companion `a13n-service-cli` project and its independent release channel.

Service owns its exported OpenAPI document and session-stream schema under `proto/a13n-service/`, specified by the [Service API contract](a13n-service/10-api.md). Each SDK repository owns its language-specific specification, concrete public API, implementation, SHA-pinned Service snapshot, generators, validation, and release automation. The main specification does not prescribe language-specific signatures, implementation structure, or CLI command design; applications retain business workflow ownership.

Projects under `examples/` may carry their own manifests and lock files when realistic packaging is part of the integration being demonstrated. They remain outside production package workspaces and release groups; example distribution names and artifacts are not platform packages.

`a13n-harness-ui` is the independently versioned Python library/distribution supplying the `a13n-harness-ui` executable. Bare invocation starts the native full-terminal CLI; `a13n-harness-ui webui` starts the foreground browser server over the same reusable `HarnessUiApp` boundary. Its wheel and sdist contain both adapters, the compiled browser asset tree and hash manifest, and the project license. `frontend/apps/a13n-harness-ui` is private frontend build input, not an independent npm package. Repository/release asset preparation requires Node.js; installed runtime and wheel rebuilds from the sdist do not.

Harness UI distributes its bundled browser through the Python wheel and sdist, with no official server image. [WebUI distribution](a13n-harness-ui/webui/03-distribution.md) owns that boundary. The Envd-owned `a13n-sandbox` image serves Agent execution; it does not contain or start Harness UI.

Maintained component source directories and public distributions use the same canonical `a13n-` name, such as `packages/a13n-harness` and `a13n-harness`. Python imports normalize hyphens to underscores, such as `a13n_harness`; the same rule applies to Harness UI, Stream Protocol, Envd client, Service, and logging. Independent Service SDK repositories own their package identities and publication metadata.

## Frontend Workspace

`frontend/` owns one private pnpm workspace and lockfile. `frontend/apps/a13n-console` is the React/TypeScript/Vite Service Console with its own translation catalogs. It consumes the public Service contract through its own private client and uses the shared design system; its product navigation, language selection and interaction boundary are owned by [Console](frontend/console.md). `frontend/packages/a13n-ui` owns shared React components, design tokens, and its independent development showcase, as defined by the [frontend design system](frontend/design-system.md). Its private source exports exclude the showcase.

`frontend/apps/a13n-harness-ui` is build input of the Harness UI Python distribution, and `frontend/apps/a13n-console` of the Service distribution and image, which serve them; neither has a release identity of its own, and neither distribution carries a frontend runtime. Both applications use the workspace build tooling; standalone SDK projects remain outside this workspace. The root Make targets integrate frontend installation, checks, and builds. Compiled assets and dependency directories are not committed.

## Change Flow

```mermaid
flowchart LR
    Idea[Proposal, question, or tracked work] --> Issue[GitHub Issue]
    Issue --> Alignment[Maintainer alignment]
    Alignment --> PR[Pull request]
    PR --> Spec[Accepted design in spec]
    PR --> Code[Implementation and tests]
    PR --> Docs[User documentation]
    PR --> Tooling[Repository automation]
```

Issues preserve discussion and progress. A conclusion becomes normative only when a pull request updates the relevant specification or implementation and is merged. Specifications describe the accepted state directly rather than embedding the discussion that led to it.

Trivial corrections may start as a pull request when no material discussion or tracking is needed. Any change with unresolved product, architecture, security, compatibility, or scope questions starts in an issue.

## Documentation System

Documentation sources live in `docs/` as Markdown pages with front matter; each language's navigation JSON owns its navigation order. English sources keep their existing paths; translations use locale suffixes such as `.zh-CN.md` or `.ja.mdx` with `meta.<locale>.json` navigation and the same logical page slugs. Markdown is the single content source: the same pages read correctly on GitHub and in the bundled Harness UI configuration Skill, and the site renders a few portable forms (GitHub alerts, fence titles and tabs, Mermaid) as richer components. `.mdx` is reserved for composed pages such as `docs/index.mdx`, the site home page. The canonical documentation site is `https://a13n.dev/docs/`.

- `frontend/apps/a13n-docs` is the private Fumadocs (Next.js) application in the frontend workspace that owns site layout, theme, and search, and generates the Service API reference from `proto/a13n-service/openapi.json`. It has no release identity.
- English pages use unprefixed paths under `/docs/`. Simplified Chinese, Japanese, Korean, Spanish, Brazilian Portuguese, German, and French use `/docs/<locale>/`. Each edition publishes the pages translated into its language; links to pages with no translation resolve to the English original. Navigation, search, page metadata, and site controls follow the page language. Corresponding headings retain the English source IDs so section links remain stable across languages.
- `/docs/llms.txt`, `/docs/llms-full.txt`, `/docs/md/`, and the bundled Harness UI configuration Skill consume English sources only. Published OpenAPI and Schema downloads retain the canonical machine contract; translations of API descriptions apply only to the human-facing reference. The Markdown outputs link site pages by their absolute, canonical URLs.
- The public site publishes an English index at `/llms.txt` with canonical links to its use cases, MCP setup guides, blog posts, and documentation. `/docs/llms.txt` remains the documentation-only index.
- `make docs-serve` runs the local documentation server.
- `make docs-build` performs the static export into `frontend/apps/a13n-docs/out/` and fails on any broken internal link or anchor.
- `frontend/apps/a13n-site` is the private Vite landing page at the site root. Its build also renders the posts in its `posts/` directory at `/blog/`. The English `/integrations/` directory combines [packaged Service MCP presets](a13n-service/08-providers.md#mcp-server-catalogue) with site-only [community listings](../CONTRIBUTING.md#mcp-integrations). Localized landing and blog navigation link to the corresponding documentation edition and the same integrations directory. It has no release identity.
- The site root publishes `/sitemap.xml` with the canonical URLs of indexable landing, blog, integrations, and documentation pages across published editions. The root `robots.txt` declares this sitemap. Builds generate and validate it from the assembled site's HTML metadata; error pages, redirects, and machine-readable resources are excluded. The existing `/docs/sitemap.xml` endpoint remains available and matches the documentation subset of the root sitemap.
- `.github/workflows/site.yml` builds both applications into one site, with the documentation export under `/docs/`, uploads pull-request artifacts, and deploys `main` to Cloudflare Pages through Wrangler.

Site configuration and generated output do not live in `docs/`, which holds only pages and navigation JSON.

The main site owns Service guides and the Service HTTP API reference. The Service overview points readers to the independent SDK and CLI repositories; the site does not generate or vendor language-specific SDK API references.

## Specification Discipline

A specification states the design that implementations and reviews must follow. It uses present-tense, testable language and identifies ownership and system boundaries explicitly.

Do not add the following to `spec/`:

- RFCs or proposal drafts;
- unresolved alternatives or open-question logs;
- implementation checklists, roadmaps, or status matrices;
- review transcripts, meeting notes, or issue summaries;
- temporary migration planning that is not part of the accepted design.

Keep those materials in GitHub Issues. When discussion changes the accepted design, update `spec/` through a pull request and make the resulting document internally consistent without requiring readers to reconstruct issue history.

## Development Standards

`DEVELOPMENT.md` owns [code quality and design principles](../DEVELOPMENT.md#code-quality-and-design) for libraries, services, SDKs, CLIs, frontends, and tooling across repository languages. It also owns engineering conventions within their stated component scope, including service async I/O, database session and transaction lifetimes, migration generation and locking, streaming endpoint resource safety, logging, process roles, and container construction.

The development guide does not establish product semantics or subsystem ownership; those remain in `spec/`. It also does not replace package-local setup and command documentation or the contributor workflow in `CONTRIBUTING.md`. `AGENTS.md` may summarize high-risk rules and link to the guide, but must not become a second complete copy.

## Release Automation

### Dependency Compatibility Lines

Root `release-dependencies.toml` is the single source of truth for cross-release-group Python requirements, keyed by consuming package (`[a13n-harness]`, `[a13n-harness-ui]`, `[a13n-service]`). Harness UI and Service pin Harness and Stream Protocol with identical `==VERSION` requirements; other cross-group dependencies use bounded `>=MIN,<MAX` requirements. Release preparation injects these requirements into publishable manifests without changing unversioned source workspace dependencies or committing release versions. Dependencies within a release group remain pinned to the exact shared release version.

The cross-group requirement policy is:

| Consumer                     | Dependency               | Policy                             |
| ---------------------------- | ------------------------ | ---------------------------------- |
| Harness UI                   | Harness, Stream Protocol | Exact `==VERSION`, identical pin   |
| Service                      | Harness, Stream Protocol | Exact `==VERSION`, identical pin   |
| Harness UI, Harness, Service | `a13n-logging`           | Bounded `>=MIN,<MAX` compatibility |
| Harness, Harness UI, Service | `a13n-envd-client`       | Bounded `>=MIN,<MAX` compatibility |

Current concrete specifiers live in `release-dependencies.toml` rather than being duplicated here.

Harness UI and Service validate their selected Harness-group release before publication. For independently versioned libraries, each consumer's declared range defines compatibility, including within `1.x`. A patch within that range does not by itself require a consumer release. Raise the minimum when the consumer needs newer APIs or behavior. Crossing a compatibility boundary requires an explicit consumer update. Python prerelease resolution follows standard package-manager rules.

Each package's `pyproject.toml` sets its direct third-party runtime requirements:

- Applications (`a13n-service`, `a13n-harness-ui`) normally set an exclusive upper bound at the next minor version after the one tested in `uv.lock`. For example, testing SQLAlchemy 2.1 gives an upper bound of `<2.2`. Coupled packages such as `pydantic` and `pydantic-core` allow compatible versions across the major line. Calendar-versioned `tzdata` uses a minimum version.
- Embeddable libraries (`a13n-harness`, `a13n-stream-protocol`, `a13n-logging`, `a13n-envd-client`) allow wider major-line ranges for stable libraries shared with the Host. They use narrower bounds or exact pins for tightly coupled or fast-changing runtime, protocol and provider dependencies.

Harness constrains Pydantic AI to one reviewed minor line, currently `==2.84.*`, paired with `pydantic-ai-harness==1.0.*`. Direct Pydantic AI dependencies in its consumers and examples use the same line, while lock files select the tested patch release. A new minor line requires an explicit compatibility update and validation across consumers.

### Release Identity

Every release channel accepts a canonical stable `X.Y.Z` or RC `X.Y.Z-rc.N` (`N >= 1`, no leading zeroes) identity. Canonical identities appear in release tags, GitHub Release titles, Rust metadata, binary archives, and exact container tags; Python metadata, locks, and artifact names use PEP 440 `X.Y.ZrcN`.

- **Container images:**
  - *Envd (`a13n-sandbox`)* publishes standard, slim, and desktop tooling for `linux/amd64` and `linux/arm64`, each with an opt-in VM flavor. The stable aliases are `latest`, `slim`, `desktop`, `vm`, `slim-vm`, and `desktop-vm`. The standard image supports native Docker Files & Shell and Envd Sessions under the [execution backend boundary](a13n-harness/08b-environment-providers.md#execution-backend-boundary). See the [reference sandbox image](a13n-envd/01-daemon-lifecycle-and-configuration.md#reference-sandbox-image) for exact and development tag suffixes.
  - *Service* publishes `a13n-service` and companion `a13n-browser` (owned Chromium runtime, [Browsers](a13n-service/14-browsers.md)) at the same exact Service version for both Linux architectures. Both Service architectures install the wheel published to PyPI, including the Console and Skill assets. Release images install published dependencies with third-party versions constrained by the release revision's `uv.lock` to match the tested dependency set. Development Service images build from the source workspace and its lock. Service pins a reviewed `a13n-sandbox` release under [Service environment providers](a13n-service/08-providers.md#environment-providers). Service owns `a13n-service:latest`; the independent Browser image workflow owns `a13n-browser:latest`. Harness UI publishes Python distributions only.
- **Stable image promotion:** The Service and Envd workflows publish exact image tags first. They verify both platform identities against the same digest they promote, after all required artifacts are published: Service's Python package, both exact images, Helm chart, and GitHub Release; Envd's GitHub Release, crate, Python client, and all six exact sandbox images. The channel serializes promotion and compares semantic versions against the highest version already in its alias set. It leaves the set untouched for older releases. Same-version retries preserve already correct aliases and complete missing updates; a same-version digest conflict fails. Envd publishes its [stable pointer](a13n-envd/08-protocol-source-client-and-generation.md#compatibility-and-release) after the full image set is promoted. Development image workflows own their `dev` selectors independently.
- **RC vs. stable selectors:** RCs publish immutable artifacts and a GitHub prerelease without advancing stable image aliases or the `release-metadata` stable pointer.
- **Release notes:** First-parent Git changes qualify through product source, shipped assets, or user documentation. Non-breaking entries that match only shared paths have a separate section. A dependency section reports net changes in the channel's declared requirements between the selected tags.
- **Release note classification and titles:** Breaking labels and markers take precedence over ordinary category and skip labels. PR labels and Conventional Commit types determine categories. Rendered titles omit recognized types and matching channel scopes, retaining distinguishing scopes. [Release Notes](../.github/release-notes/README.md) defines the path filters, dependency baselines, and classification rules.
- **Release note attribution:** Notes credit the tag-push actor, PR authors, GitHub-linked commit authors/coauthors, and submitted reviewers in a deduplicated Contributors section. Metadata failures fail generation, existing Releases stay unchanged on retries, and the Full Changelog link compares repository-wide history. PR labels are inferred on opening/readiness; draft PRs skip code CI.
- **Comparison bases:** Canonical ancestor tags in the same component channel—stable releases compare against the prior stable tag (skipping RCs), RCs compare against an earlier RC for the same target version or the prior stable tag, and initial releases emit initial-release notes. Service uses only comparison tags with a published GitHub Release.

## Repository Automation

The root `Makefile` is the stable local entry point. `pre-commit` provides fast file hygiene and formatting across repository languages and applications. Local contributors and CI use the same commands:

- `make install` prepares the locked Python environment and Git hooks;
- `make format` applies repository formatting hooks;
- `make lint` runs non-mutating file, Markdown, Ruff, and configuration checks;
- `make typecheck` runs `ty check` over Python packages, local Service and E2E tooling, and selected scripts;
- `make test` runs the Python workspace test suite;
- `make examples-check` validates independent example locks, style, and types;
- `make examples-check-all` additionally runs example tests, offline smoke paths, and builds;
- `make service-contract-check` verifies Service exports and Console generated types without requiring SDK checkouts;
- `make build` builds every workspace package and private browser application, preparing generated package assets before Python distribution builds;
- `make check` applies the repository formatting hooks, then verifies lint, static analysis, and types without running tests;
- installed pre-commit hooks apply the same supported formatters to changed files before accepting a commit;
- `make check-all` runs the complete EIP, example, browser application, Python, Rust, and Service contract gates, including tests and builds.

As implementation packages are added, their focused lint, type-check, test, and build commands must be added behind these stable Make targets rather than requiring contributors to discover unrelated tool-specific commands.
