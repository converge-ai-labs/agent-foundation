.DEFAULT_GOAL := help

A13N_SERVICE_IMAGE ?= a13n-service:local
BROWSER_IMAGE ?= a13n-browser:local
SANDBOX_IMAGE ?= a13n-sandbox:local
SANDBOX_SLIM_IMAGE ?= a13n-sandbox:local-slim
SANDBOX_DESKTOP_IMAGE ?= a13n-sandbox:local-desktop
COMPOSE_PULL ?= always
EXAMPLE_DIRS := examples/agent-app examples/environment-provider examples/plugins examples/provider-plugin examples/mcp-apps
PYTHON_TEST_DIRS ?=
PYTHON_TEST_WORKERS ?=
SERVICE_CONFIG ?= var/dev/service.toml
HARNESS_ENV ?= dev/harness/.env
HARNESS_UI_ENV ?= dev/harness-ui/.env
STATE ?=
TRACES ?= auto
SERVICE_DEV = python3 -m dev.service --traces "$(TRACES)"
CHECK_JOBS ?= 4
CHECK_TARGETS := \
	lint \
	typecheck \
	examples-check \
	frontend-check \
	rust-check \
	service-contract-check

.PHONY: install
install: ## Install locked dependencies and Git hooks
	@command -v uv >/dev/null || { echo "uv is required: https://docs.astral.sh/uv/"; exit 1; }
	@command -v node >/dev/null || { echo "Node.js is required: https://nodejs.org/"; exit 1; }
	@command -v pnpm >/dev/null || { echo "pnpm is required: https://pnpm.io/installation"; exit 1; }
	@command -v cargo >/dev/null || { echo "Rust is required: https://rustup.rs/"; exit 1; }
	@echo "Synchronizing the Python workspace"
	@uv sync --locked --all-packages
	@echo "Installing frontend workspace dependencies"
	@pnpm --dir frontend install --frozen-lockfile
	@echo "Installing pre-commit hooks"
	@uv run --locked pre-commit install --install-hooks

ENVD_CARGO_ARGS ?=
ENVD_FEATURES ?=
ENVD_CARGO_PROFILE ?= release
ENVD_PROFILE_DIR = $(if $(filter dev,$(ENVD_CARGO_PROFILE)),debug,$(ENVD_CARGO_PROFILE))

.PHONY: accessibility-linux-test
accessibility-linux-test: ## Test Linux AT-SPI against disposable GTK and native D-Bus providers
	$(if $(ENVD_BINARY),@test -x "$(ENVD_BINARY)",cargo build --profile "$(ENVD_CARGO_PROFILE)" --locked --package a13n-envd --features "$(ENVD_FEATURES)")
	CARGO_HOME="$${CARGO_HOME:-$$HOME/.cargo}" RUSTUP_HOME="$${RUSTUP_HOME:-$$HOME/.rustup}" bash dev/fixtures/linux-desktop/test-accessibility.sh cargo test --profile "$(ENVD_CARGO_PROFILE)" --locked --package a13n-envd --features "$(ENVD_FEATURES)" --lib accessibility::linux -- --include-ignored --test-threads=1
	A13N_ENVD_TEST_BINARY="$(if $(ENVD_BINARY),$(ENVD_BINARY),$(CURDIR)/target/$(ENVD_PROFILE_DIR)/a13n-envd)" bash dev/fixtures/linux-desktop/test-accessibility.sh uv run --locked --package a13n-harness --group test --no-default-groups pytest packages/a13n-harness/tests/test_accessibility_linux_native.py -q

.PHONY: accessibility-chromium-test
accessibility-chromium-test: ## Test real Chromium AT-SPI (A13N_ATSPI_CHROMIUM=/absolute/browser/path)
	@test -x "$(A13N_ATSPI_CHROMIUM)" || { echo 'Set A13N_ATSPI_CHROMIUM to an executable Chromium/Chrome path' >&2; exit 2; }
	cargo build --release --locked --package a13n-envd --features "$(ENVD_FEATURES)"
	A13N_ATSPI_CHROMIUM="$(A13N_ATSPI_CHROMIUM)" A13N_ENVD_TEST_BINARY="$(CURDIR)/target/release/a13n-envd" bash dev/fixtures/linux-desktop/test-accessibility.sh uv run --locked --package a13n-harness --group test --no-default-groups pytest packages/a13n-harness/tests/test_accessibility_chromium_native.py -q

.PHONY: sync sync-hygiene
# Order both syncs when PR hygiene and workspace checks share the environment.
sync: $(if $(LINT_BASE),sync-hygiene) ## Synchronize the locked Python workspace
	@uv sync --quiet --locked --all-packages

sync-hygiene:
	@uv sync --quiet --locked

# Phony per-project targets let Make bound parallelism without sharing virtual environments.
EXAMPLE_STEPS := sync lock-check format-check typecheck test build
.PHONY: $(foreach step,$(EXAMPLE_STEPS),$(addsuffix /$(step),$(EXAMPLE_DIRS)))
.PHONY: examples-sync examples-lock-check examples-format-check examples-typecheck examples-test examples-build

examples-sync: $(addsuffix /sync,$(EXAMPLE_DIRS)) ## Synchronize every independent example project
examples-lock-check: $(addsuffix /lock-check,$(EXAMPLE_DIRS)) ## Verify every independent example lock file
examples-format-check: $(addsuffix /format-check,$(EXAMPLE_DIRS)) ## Check example lint and formatting
examples-typecheck: $(addsuffix /typecheck,$(EXAMPLE_DIRS)) ## Type-check example sources and tests
examples-test: $(addsuffix /test,$(EXAMPLE_DIRS)) ## Run focused example tests
examples-build: $(addsuffix /build,$(EXAMPLE_DIRS)) ## Build every example distribution

examples/mcp-apps/sync: mcp-apps-example-assets
$(addsuffix /sync,$(EXAMPLE_DIRS)): %/sync:
	@uv sync --quiet --project "$*" --locked

$(addsuffix /lock-check,$(EXAMPLE_DIRS)): %/lock-check:
	@(cd "$*" && uv lock --check)

$(addsuffix /format-check,$(EXAMPLE_DIRS)): %/format-check: %/sync
	@(cd "$*" && uv run --no-sync ruff check --no-fix . && uv run --no-sync ruff format --check .)

$(addsuffix /typecheck,$(EXAMPLE_DIRS)): %/typecheck: %/sync
	@(cd "$*" && uv run --no-sync ty check)

$(addsuffix /test,$(EXAMPLE_DIRS)): %/test: %/sync
	@(cd "$*" && uv run --no-sync pytest)

$(addsuffix /build,$(EXAMPLE_DIRS)): %/build: %/sync
	@(cd "$*" && rm -rf dist && uv build)

.PHONY: examples-smoke examples/plugins/smoke examples/environment-provider/smoke examples/agent-app/smoke
examples-smoke: examples/plugins/smoke examples/environment-provider/smoke examples/agent-app/smoke ## Run every offline example path

examples/plugins/smoke: examples/plugins/sync
	@(cd examples/plugins && uv run --no-sync python -m a13n_plugin_examples.smoke)

examples/environment-provider/smoke: examples/environment-provider/sync
	@workspace_dir=$$(mktemp -d); trap 'rm -rf "$$workspace_dir"' EXIT; \
		(cd examples/environment-provider && uv run --no-sync environment-provider-example direct_local --workspace "$$workspace_dir")

examples/agent-app/smoke: examples/agent-app/sync
	@state_dir=$$(mktemp -d); trap 'rm -rf "$$state_dir"' EXIT; \
		(cd examples/agent-app && uv run --no-sync agent-app-example --state "$$state_dir/state.json" "first turn" "second turn") && \
		(cd examples/agent-app && uv run --no-sync agent-app-example --state "$$state_dir/state.json" "turn after restart")

.PHONY: examples-check
examples-check: examples-lock-check examples-format-check examples-typecheck ## Run example lint and type checks

.PHONY: examples-check-all
examples-check-all: examples-check examples-test examples-smoke examples-build ## Run the complete examples gate

.PHONY: setup
setup: ## Prepare this checkout's stores, schema and local administrator without starting applications
	@$(SERVICE_DEV) setup

.PHONY: dev-kubernetes
dev-kubernetes: ## Configure, list or explicitly clean up Kubernetes environments (ARGS="...")
	@uv run --locked python -m dev.service.kubernetes $(ARGS)

.PHONY: k8s-up k8s-check k8s-smoke
k8s-up: ## Build and start local kind Kubernetes, preserving credentials and creating the first administrator
	@python3 scripts/k8s_local.py up

k8s-check: ## Test the chart and local Kubernetes launcher without building images or changing a cluster
	@uv run --locked python -m pytest scripts/tests/test_k8s_local.py
	@helm lint deploy/kubernetes/helm/a13n-service --strict
	@helm lint deploy/kubernetes/helm/a13n-service -f deploy/kubernetes/helm/values-local.yaml --strict
	@helm lint deploy/kubernetes/helm/a13n-service -f deploy/kubernetes/helm/values-local.yaml -f deploy/kubernetes/helm/values-environments-smoke.yaml --strict
	@helm lint deploy/kubernetes/helm/a13n-service -f deploy/kubernetes/helm/values-local.yaml -f deploy/kubernetes/helm/values-browsers-smoke.yaml --kube-version 1.34.0 --strict

k8s-smoke: ## Check the running local kind deployment: Console, administrator sign-in and credential storage
	@python3 scripts/deploy_smoke.py kind

.PHONY: compose-up
compose-up: ## Pull images, start the single-host Compose stack and print the Console URL
	@docker compose -f deploy/docker/compose/a13n-service.yaml up -d --wait --pull "$(COMPOSE_PULL)"
	@address=$$(docker compose -f deploy/docker/compose/a13n-service.yaml port service 8000) && printf 'Console: http://%s\n' "$$address"

.PHONY: compose-smoke
compose-smoke: ## Exercise single-host and quickstart Compose startup and persistence, then remove their disposable stacks
	@A13N_SERVICE_IMAGE="$(A13N_SERVICE_IMAGE)" python3 scripts/deploy_smoke.py compose
	@A13N_SERVICE_IMAGE="$(A13N_SERVICE_IMAGE)" python3 scripts/deploy_smoke.py quickstart

.PHONY: dev
dev: ## Prepare and start this checkout's scripted model, Service and Console in the background (TRACES=auto|langfuse|none)
	@$(SERVICE_DEV) dev

.PHONY: dev-foreground dev-stop
dev-foreground: ## Prepare and run the scripted model, Service and Console attached to this terminal
	@$(SERVICE_DEV) dev --foreground

dev-stop: ## Stop this checkout's running applications
	@$(SERVICE_DEV) stop

# Initialize only missing files; templates changing must never replace private settings.
# Resolve the template beside the selected file, including explicit path overrides.
define ensure-env
	@env_file="$(1)"; template="$(1).example"; \
	if [ -f "$$env_file" ]; then exit 0; fi; \
	if [ ! -f "$$template" ]; then \
		printf 'Missing environment file: %s\nCreate it or provide a sibling template: %s\n' "$$env_file" "$$template" >&2; \
		exit 2; \
	fi; \
	cp -n "$$template" "$$env_file" || exit $$?; \
	printf 'Initialized %s from %s (existing files are never overwritten).\n' "$$env_file" "$$template"; \
	printf 'Local tracing uses make langfuse-up; review this file before using a remote backend.\n'
endef

.PHONY: env-init harness-env harness-ui-env
env-init: harness-env harness-ui-env ## Initialize missing Harness and Harness UI .env files without overwriting settings

harness-env:
	$(call ensure-env,$(HARNESS_ENV))

harness-ui-env:
	$(call ensure-env,$(HARNESS_UI_ENV))

.PHONY: cli webui harness-dev harness-ui-smoke
cli: harness-ui-env ## Run Harness UI with workspace-local config/data (CLI_ARGS forwards options)
	@uv run --locked --env-file "$(HARNESS_UI_ENV)" python -m dev.harness-ui.cli $(CLI_ARGS)

webui: harness-ui-env a13n-harness-ui-assets ## Build and start WebUI with a generated login link (WEBUI_ARGS forwards options)
	@uv run --locked --env-file "$(HARNESS_UI_ENV)" python -m dev.harness-ui.cli $(CLI_ARGS) webui $(WEBUI_ARGS)

.PHONY: mcp-apps-example-assets mcp-apps-demo
mcp-apps-example-assets: ## Bundle the standalone MCP App example without CDN dependencies
	@npm --prefix examples/mcp-apps ci --no-audit --no-fund
	@npm --prefix examples/mcp-apps run build

mcp-apps-demo: a13n-harness-ui-assets mcp-apps-example-assets ## Run a disposable real MCP Apps demo (WEBUI_ARGS forwards options)
	@uv run --locked python -m dev.harness-ui.mcp_apps $(WEBUI_ARGS)

.PHONY: cli-landing webui-landing
cli-landing: ## Try CLI first-run setup with disposable home/config/data; clean up on exit
	@uv run --locked python -m dev.harness-ui.landing cli

webui-landing: a13n-harness-ui-assets ## Try WebUI first-run setup with disposable state (WEBUI_ARGS forwards options); Ctrl+C cleans up
	@uv run --locked python -m dev.harness-ui.landing webui $(WEBUI_ARGS)

harness-dev: harness-env ## Run SDK observation scenarios; initialize .env if missing (HARNESS_ARGS selects a scenario)
	@uv run --locked --env-file "$(HARNESS_ENV)" opentelemetry-instrument python dev/observation-demo/agent.py $(HARNESS_ARGS)

harness-ui-smoke: harness-ui-env ## Exercise HarnessUiApp with a scripted model; initialize .env if missing
	@uv run --locked --env-file "$(HARNESS_UI_ENV)" python -m dev.harness-ui.smoke

DEV_ENV_PRUNE_ARGS ?= --dry-run

.PHONY: dev-down dev-status dev-env-list dev-env-prune
dev-down: ## Stop this checkout's PostgreSQL and Redis, preserving their data
	@$(SERVICE_DEV) down

dev-status: ## Print this checkout's instance, URLs and listeners as JSON without changing anything
	@$(SERVICE_DEV) status

dev-env-list: ## List this machine's checkouts and their local instances
	@python3 -m dev.service.envs list

dev-env-prune: ## Preview stale local dev instances (DEV_ENV_PRUNE_ARGS=--yes deletes them)
	@python3 -m dev.service.envs prune $(DEV_ENV_PRUNE_ARGS)

.PHONY: service-e2e
service-e2e: sync ## Run Service E2E scenarios: Control and two Workers over HTTPS with disposable stores (Docker)
	@uv run --locked python -m e2e.service $(SERVICE_E2E_ARGS)

.PHONY: langfuse-up langfuse-down langfuse-reset
langfuse-up: ## Start and authenticate machine-shared local Langfuse
	@uv run --locked python -m dev.observability.langfuse up

langfuse-down: ## Stop machine-shared local Langfuse while preserving its data
	@uv run --locked python -m dev.observability.langfuse down

langfuse-reset: ## Stop shared local Langfuse and remove all shared local trace data
	@uv run --locked python -m dev.observability.langfuse reset

.PHONY: a13n-harness-ui-skills
a13n-harness-ui-skills: sync ## Generate the bundled configuration Skill and documentation navigation
	@uv run --locked python packages/a13n-harness-ui/build_skills.py

.PHONY: a13n-harness-ui
a13n-harness-ui: a13n-harness-ui-skills ## Run Harness UI without dev .env or update checks (CLI_ARGS forwards options)
	@uv run --locked a13n-harness-ui --no-update-check $(CLI_ARGS)

.PHONY: a13n-harness-ui-db-migrate
a13n-harness-ui-db-migrate: sync ## Generate a Harness UI SQLite migration against a disposable database
	@test -n "$(msg)" || { echo 'msg is required: make a13n-harness-ui-db-migrate msg="description"'; exit 2; }
	@uv run --locked python -m a13n_harness_ui.storage.migrations.generate "$(msg)"

# Git's index can include paths already deleted from the working tree.
EXISTING_FILES = python3 -c 'import os,sys; sys.stdout.buffer.write(b"\0".join(p for p in sys.stdin.buffer.read().split(b"\0") if p and os.path.isfile(p)))'

.PHONY: format
format: sync frontend-sync ## Format repository sources
	@tmp=$$(mktemp -d) || exit $$?; trap 'rm -rf "$$tmp"' EXIT; \
	git ls-files --cached --others --exclude-standard -z > "$$tmp/paths" || exit $$?; \
	$(EXISTING_FILES) < "$$tmp/paths" > "$$tmp/files" || exit $$?; \
	run_formatters() { \
		formatter_status=0; \
		for hook in end-of-file-fixer trailing-whitespace mdformat ruff-format; do \
			xargs -0 uv run --no-sync pre-commit run "$$hook" --files < "$$tmp/files" || formatter_status=$$?; \
		done; \
		return "$$formatter_status"; \
	}; \
	if [ -s "$$tmp/files" ]; then run_formatters || run_formatters; fi
	@cargo fmt --all
	@pnpm --dir frontend run format

.PHONY: deps-check
deps-check: sync ## Check Python package dependency declarations
	@pids=''; status=0; \
	for package in a13n-envd-client a13n-harness a13n-stream-protocol a13n-harness-ui a13n-logging a13n-service; do \
		(cd "packages/$$package" && uv run --no-sync deptry "$$(printf '%s' "$$package" | tr '-' '_')") & pids="$$pids $$!"; \
	done; \
	for pid in $$pids; do wait "$$pid" || status=1; done; exit $$status

.PHONY: lint lint-hygiene
lint: deps-check lint-hygiene ## Run non-mutating repository lint checks

# A validated PR merge base limits file hygiene to its delta; local lint scans all files.
lint-hygiene: $(if $(LINT_BASE),sync-hygiene,sync) ## Check repository file hygiene and formatting
	@$(if $(LINT_BASE),:,uv lock --check)
	@tmp=$$(mktemp -d) || exit $$?; trap 'rm -rf "$$tmp"' EXIT; \
	if [ -n "$$LINT_BASE" ]; then \
		git diff --name-only -z --no-renames --diff-filter=ACMRT "$$LINT_BASE" HEAD > "$$tmp/paths" || exit $$?; \
	else \
		git ls-files --cached --others --exclude-standard -z > "$$tmp/paths" || exit $$?; \
	fi; \
	$(EXISTING_FILES) < "$$tmp/paths" > "$$tmp/files" || exit $$?; \
	hooks='check-added-large-files check-case-conflict check-merge-conflict check-json check-toml check-yaml'; \
	pids=''; status=0; \
	for hook in $$hooks; do \
		( if [ -s "$$tmp/files" ]; then \
			xargs -0 uv run --no-sync pre-commit run "$$hook" --files < "$$tmp/files"; \
		fi ) > "$$tmp/$$hook" 2>&1 & pids="$$pids $$!"; \
	done; \
	for pid in $$pids; do wait "$$pid" || status=1; done; \
	for hook in $$hooks; do cat "$$tmp/$$hook"; done; \
	[ "$$status" -eq 0 ] || exit "$$status"; \
	python3 -c 'import sys; sys.stdout.buffer.write(b"\0".join(p for p in sys.stdin.buffer.read().split(b"\0") if p.endswith(b".md")))' < "$$tmp/files" > "$$tmp/markdown" || exit $$?; \
	if [ -s "$$tmp/markdown" ]; then \
		xargs -0 -n 32 -P $(CHECK_JOBS) uv run --no-sync mdformat --check --number < "$$tmp/markdown"; \
	fi
	@uv run --no-sync ruff check --no-fix packages scripts
	@uv run --no-sync ruff format --check packages scripts

.PHONY: typecheck
typecheck: sync service-boundaries ## Type-check Python sources and development tooling
	@uv run --locked ty check

.PHONY: docs-serve
docs-serve: frontend-sync ## Serve the documentation site locally with live reload
	@pnpm --dir frontend --filter a13n-docs run dev

.PHONY: docs-build
docs-build: frontend-sync ## Test localization, build the documentation site, and check its links
	@pnpm --dir frontend --filter a13n-docs run test
	@pnpm --dir frontend --filter a13n-docs run build

.PHONY: site-serve
site-serve: frontend-sync ## Serve the landing page locally with live reload
	@pnpm --dir frontend --filter a13n-site run dev

.PHONY: site-build
site-build: docs-build ## Build the public site: the landing page, with the documentation under /docs
	@pnpm --dir frontend --filter a13n-site run build
	@cp -R frontend/apps/a13n-docs/out frontend/apps/a13n-site/dist/docs
	@cp frontend/apps/a13n-site/dist/docs/llms.txt frontend/apps/a13n-site/dist/llms.txt
	@pnpm --dir frontend --filter a13n-site run build:sitemap
	@pnpm --dir frontend --filter a13n-site run check:redirects
	@pnpm --dir frontend --filter a13n-site run check:links

.PHONY: verify
verify: ## Run only the checks and tests that local changes can affect (VERIFY_ARGS=--full for every gate)
	@uv run --locked python -m scripts.verify $(VERIFY_ARGS)

.PHONY: impact-record
impact-record: ## Record test impact maps for make verify (IMPACT_PACKAGES="a13n-service" limits the packages)
	@uv run --locked python -m scripts.impact record $(IMPACT_PACKAGES)

.PHONY: impact-status
impact-status: ## Show which recorded impact map each package would use
	@uv run --locked python -m scripts.impact status

.PHONY: test
test: a13n-harness-ui-skills ## Run Python workspace tests
	@uv run --locked python -m scripts.run_python_tests $(if $(PYTHON_TEST_WORKERS),--workers $(PYTHON_TEST_WORKERS)) $(PYTHON_TEST_DIRS)

.PHONY: eip-generate
eip-generate: sync ## Generate checked EIP descriptor, Python surface, and inspection artifacts
	@uv run --locked python -m scripts.eip_codegen generate

EIP_BINARY ?= $(CURDIR)/target/debug/a13n-envd
EIP_CLIENT_TESTS := packages/a13n-envd-client/tests/eip
EIP_HARNESS_TESTS := packages/a13n-harness/tests/providers_environment
EIP_GENERATOR_TESTS := scripts/tests/test_eip_codegen.py

.PHONY: eip-verify
eip-verify: ## Verify checked EIP artifacts without modifying the repository
	@uv run --locked --package a13n-workspace python -m scripts.eip_codegen verify
	@uv run --locked --package a13n-workspace python -m pytest $(EIP_GENERATOR_TESTS)

# Both targets run Python integrations with the same test executable.
define EIP_PYTHON_INTEGRATION_TESTS
	@test -x "$(EIP_BINARY)"
	@uv sync --locked --package a13n-service --package a13n-workspace
	@A13N_ENVD_TEST_BINARY="$(EIP_BINARY)" A13N_ENVD_EXECUTABLE="$(EIP_BINARY)" uv run --locked --no-sync python -m pytest $(if $(EIP_TEST_REPORT_DIR),--junitxml=$(EIP_TEST_REPORT_DIR)/eip.xml) $(EIP_CLIENT_TESTS)/test_generated_protocol.py $(EIP_CLIENT_TESTS)/test_device_sessions.py $(EIP_CLIENT_TESTS)/test_http_e2e.py $(EIP_CLIENT_TESTS)/test_reverse_websocket_e2e.py $(EIP_CLIENT_TESTS)/test_stdio_e2e.py $(EIP_HARNESS_TESTS)/test_local_envd_e2e.py $(EIP_HARNESS_TESTS)/test_remote_envd_e2e.py
	@A13N_ENVD_TEST_BINARY="$(EIP_BINARY)" uv run --project examples/environment-provider --locked python -m pytest $(if $(EIP_TEST_REPORT_DIR),--junitxml=$(EIP_TEST_REPORT_DIR)/eip-example.xml) examples/environment-provider/tests
	@A13N_ENVD_TEST_BINARY="$(EIP_BINARY)" uv run --locked --no-sync python -m pytest $(if $(EIP_TEST_REPORT_DIR),--junitxml=$(EIP_TEST_REPORT_DIR)/eip-service.xml) packages/a13n-service/tests/test_environments_envd.py
endef

.PHONY: eip-test-prepare
eip-test-prepare:
	$(if $(filter file,$(origin EIP_BINARY)),cargo test --locked --package a13n-envd $(ENVD_CARGO_ARGS) --lib --test device_startup --no-run)

.PHONY: eip-integration-test
eip-integration-test: eip-test-prepare ## Run EIP native wire, adapter, example and Service external-target integration tests
	@cargo test --locked --package a13n-envd $(ENVD_CARGO_ARGS) --lib eip::tests::
	$(EIP_PYTHON_INTEGRATION_TESTS)

.PHONY: eip-test
eip-test: eip-test-prepare ## Run complete EIP integration and daemon tests
	@cargo test --locked --package a13n-envd $(ENVD_CARGO_ARGS)
	$(EIP_PYTHON_INTEGRATION_TESTS)
	@uv run --locked --no-sync python -m pytest $(EIP_CLIENT_TESTS) $(EIP_HARNESS_TESTS)/test_local_envd.py $(EIP_HARNESS_TESTS)/test_remote_envd.py --ignore=$(EIP_CLIENT_TESTS)/test_generated_protocol.py --ignore=$(EIP_CLIENT_TESTS)/test_device_sessions.py --ignore=$(EIP_CLIENT_TESTS)/test_http_e2e.py --ignore=$(EIP_CLIENT_TESTS)/test_reverse_websocket_e2e.py --ignore=$(EIP_CLIENT_TESTS)/test_stdio_e2e.py

.PHONY: envd-app-install envd-app-test
envd-app-install: ## Install the macOS Envd app around ENVD_BINARY; pass ENVD_APP_ARGS=--replace to upgrade
	@sh scripts/install-a13n-envd-launcher.sh $(ENVD_APP_ARGS) "$(if $(ENVD_BINARY),$(ENVD_BINARY),$(CURDIR)/target/debug/a13n-envd)"

envd-app-test: ## Test the macOS Envd app process ownership and event framing
	@uv run --locked pytest -q scripts/tests/test_envd_app.py

.PHONY: local-envd-test
local-envd-test: sync ## Build a13n-envd and run Local Envd provider tests
	@cargo build --locked --package a13n-envd
	@set -a; \
	if [ -f "$(CURDIR)/.env" ]; then . "$(CURDIR)/.env"; fi; \
	set +a; \
	A13N_ENVD_EXECUTABLE="$${A13N_ENVD_EXECUTABLE:-$(CURDIR)/target/debug/a13n-envd}"; \
	export A13N_ENVD_EXECUTABLE; \
	A13N_ENVD_TEST_BINARY="$$A13N_ENVD_EXECUTABLE" uv run --locked python -m pytest packages/a13n-harness/tests/providers_environment/test_local_envd.py packages/a13n-harness/tests/providers_environment/test_local_envd_e2e.py

.PHONY: e2b-provider-test
e2b-provider-test: sync ## Run native E2B unit and opt-in live integration tests
	@uv run --locked pytest -q packages/a13n-harness/tests/providers_environment/test_e2b*.py packages/a13n-service/tests/environment_providers/test_e2b*.py

.PHONY: docker-provider-test
docker-provider-test: sync ## Run Docker Provider tests
	@uv run --locked python -m pytest packages/a13n-service/tests/environment_providers/test_docker.py

.PHONY: eip-check
eip-check: eip-verify eip-test ## Run the complete EIP protocol gate

.PHONY: python-build
python-build: sync a13n-harness-ui-assets a13n-service-assets ## Build all Python workspace distributions
	@rm -rf dist
	@uv build --all-packages

.PHONY: a13n-harness-python-build
a13n-harness-python-build: ## Build the prepared Harness release-group distributions
	@rm -rf dist
	@for package in a13n-harness a13n-stream-protocol; do \
		uv build --package "$$package" --out-dir dist || exit $$?; \
	done

.PHONY: a13n-harness-dist-check
a13n-harness-dist-check: ## Verify isolated same-version Harness wheels
	@uv run --no-project python scripts/check-a13n-distributions.py dist

.PHONY: a13n-harness-release-build
a13n-harness-release-build: a13n-harness-python-build ## Build the prepared Harness release group

.PHONY: a13n-harness-ui-build
a13n-harness-ui-build: sync a13n-harness-ui-assets ## Build Harness UI for repository development
	@rm -rf dist
	@uv build --package a13n-harness-ui --out-dir dist
	@uv run --locked python scripts/check-a13n-harness-ui-distribution.py dist --rebuild-wheel

.PHONY: a13n-harness-ui-release-build
a13n-harness-ui-release-build: ## Build Harness UI from prepared assets and release metadata
	@rm -rf dist
	@uv build --package a13n-harness-ui --out-dir dist

.PHONY: a13n-logging-python-build
a13n-logging-python-build: ## Build only the logging Python distributions
	@rm -rf dist
	@uv build --package a13n-logging --out-dir dist

.PHONY: a13n-service-python-build
a13n-service-python-build: sync a13n-service-assets ## Build only the Service Python distributions
	@$(MAKE) a13n-service-release-build

.PHONY: a13n-service-release-build
a13n-service-release-build: ## Build Service from prepared assets and release metadata
	@rm -rf dist
	@uv build --package a13n-service --out-dir dist

.PHONY: a13n-envd-client-build
a13n-envd-client-build: sync ## Build the a13n-envd client Python distributions
	@rm -rf dist
	@uv build --package a13n-envd-client --out-dir dist

.PHONY: rust-format-check
rust-format-check: ## Check Rust formatting
	@cargo fmt --all -- --check

.PHONY: rust-lint
rust-lint: ## Run Clippy on the default Rust workspace features with warnings denied
	@cargo clippy --workspace --all-targets --locked -- -D warnings

.PHONY: rust-test
rust-test: ## Run Rust workspace tests with default features
	@cargo test --workspace --locked

.PHONY: rust-build
rust-build: ## Build the Rust workspace without optional VM backends
	@cargo build --workspace --locked

VM_FEATURES ?= vm
vm_comma := ,
.PHONY: rust-vm-lint rust-vm-build rust-vm-test rust-vm-preflight
rust-vm-lint rust-vm-build rust-vm-test: rust-vm-preflight
# BoxLite mode 2 acquires real versioned runtime assets; mode 1 is check-only.
rust-vm-lint rust-vm-build rust-vm-test: export BOXLITE_DEPS_STUB = 2
rust-vm-lint rust-vm-build rust-vm-test: export BOXLITE_EMBED_RUNTIME = 1

rust-vm-lint: ## Run Clippy on a13n-envd with the selected VM_FEATURES
	@cargo clippy --locked --package a13n-envd --all-targets --features "$(VM_FEATURES)" -- -D warnings

rust-vm-build: ## Build a13n-envd with VM_FEATURES=vm, vm-boxlite or vm-microsandbox
	@cargo build --locked --package a13n-envd --features "$(VM_FEATURES)"

rust-vm-test: ## Run a13n-envd VM unit tests with the selected VM_FEATURES
	@cargo test --locked --package a13n-envd --features "$(VM_FEATURES)" --lib vm

rust-vm-preflight:
ifneq ($(filter vm vm-boxlite,$(subst $(vm_comma), ,$(VM_FEATURES))),)
	@protoc --version 2>/dev/null | awk '/^libprotoc [0-9]+\.[0-9]+/ { split($$2, v, "."); ok = v[1] > 3 || (v[1] == 3 && v[2] >= 12) } END { exit !ok }' || { \
		echo 'BoxLite requires protoc >= 3.12 on PATH. Install protobuf-compiler (Debian/Ubuntu) or protobuf (Homebrew).' >&2; exit 1; }
endif

.PHONY: rust-package
rust-package: ## Verify the a13n-envd crates.io package
	@cargo package --locked --allow-dirty --package a13n-envd

.PHONY: rust-check
rust-check: rust-format-check rust-lint ## Run Rust workspace formatting and lint checks

.PHONY: rust-check-all
rust-check-all: rust-check rust-test rust-build rust-package ## Run the complete default-feature Rust workspace gate

.PHONY: service-contract-generate
service-contract-generate: ## Export the Service contract and regenerate Console types
	@if [ ! -f frontend/node_modules/.modules.yaml ] || \
		[ frontend/node_modules/.modules.yaml -ot frontend/pnpm-lock.yaml ] || \
		[ ! -e frontend/apps/a13n-console/node_modules/openapi-typescript ] || \
		[ ! -e frontend/apps/a13n-console/node_modules/typescript ] || \
		[ ! -e frontend/node_modules/prettier ]; then \
		pnpm --dir frontend install --frozen-lockfile; \
	fi
	@uv run --locked --package a13n-service python scripts/export-a13n-service-openapi.py --clean-env
	@pnpm --dir frontend --filter a13n-console run generate

.PHONY: service-contract-check
service-contract-check: sync frontend-sync ## Check Service contract and Console type drift without changing files
	@uv run --locked --no-sync python scripts/export-a13n-service-openapi.py --check --clean-env
	@pnpm --dir frontend --filter a13n-console run generate:check

.PHONY: frontend-sync
frontend-sync: ## Install locked frontend workspace dependencies
	@pnpm --dir frontend install --frozen-lockfile

.PHONY: frontend-check
frontend-check: frontend-sync ## Check frontend formatting, types, and API contract
	@pnpm --dir frontend run check

.PHONY: frontend-test
frontend-test: frontend-sync ## Run frontend unit and interaction tests
	@pnpm --dir frontend run test

.PHONY: frontend-build
frontend-build: a13n-ui-build a13n-console-build a13n-harness-ui-webui-build site-build ## Build frontend applications, the UI showcase, and the public site

.PHONY: frontend-check-all
frontend-check-all: frontend-check frontend-test frontend-build ## Run the complete frontend gate

.PHONY: a13n-ui-build
a13n-ui-build: frontend-sync ## Build the shared UI showcase
	@pnpm --dir frontend --filter a13n-ui run build

.PHONY: a13n-console-build
a13n-console-build: frontend-sync ## Build Console production assets
	@pnpm --dir frontend --filter a13n-console run build

.PHONY: a13n-harness-ui-webui-build
a13n-harness-ui-webui-build: frontend-sync ## Build Harness UI WebUI production assets
	@pnpm --dir frontend --filter a13n-harness-ui-webui run build

.PHONY: a13n-service-assets
a13n-service-assets: a13n-console-build ## Prepare bundled Skill schemas and Console production assets
	@uv run --locked --package a13n-service python scripts/export-a13n-service-openapi.py --skills-only --clean-env
	@rm -rf packages/a13n-service/a13n_service/static
	@cp -R frontend/apps/a13n-console/dist packages/a13n-service/a13n_service/static

.PHONY: a13n-harness-ui-assets
a13n-harness-ui-assets: a13n-harness-ui-skills a13n-harness-ui-webui-build ## Prepare generated Harness UI WebUI files for Python packaging
	@uv run --locked python scripts/prepare-a13n-harness-ui-assets.py

.PHONY: build
build: frontend-build python-build rust-build ## Build all workspace and application artifacts

.PHONY: db-migrate
db-migrate: sync ## Generate a migration (usage: make db-migrate msg="description")
	@bash dev/service/db-migrate.sh "$(msg)"

.PHONY: db-upgrade
db-upgrade: service-config-check sync ## Upgrade this checkout's a13n-service database to all heads
	@uv run --locked a13n-service --config "$(SERVICE_CONFIG)" migrate

.PHONY: db-check
db-check: service-config-check sync ## Fail unless this checkout's a13n-service database is at all heads
	@uv run --locked a13n-service --config "$(SERVICE_CONFIG)" migrate --check

.PHONY: release-check
release-check: ## Validate a component version (component=a13n-harness|a13n-harness-ui|a13n-logging|a13n-service|a13n-envd version=X.Y.Z or X.Y.Z-rc.N)
	@test -n "$(component)" || { echo "component is required"; exit 2; }
	@test -n "$(version)" || { echo "version is required"; exit 2; }
	@uv run --locked python scripts/check-release-version.py "$(component)" "$(version)"

.PHONY: image-a13n-service
image-a13n-service: ## Build the local a13n-service container image, which serves the Console
	@docker build -f deploy/docker/images/a13n-service/Dockerfile -t "$(A13N_SERVICE_IMAGE)" .

.PHONY: image-browser
image-browser: ## Build the private retained Chromium runtime for Service Browsers
	@docker build -f deploy/docker/images/browser/Dockerfile -t "$(BROWSER_IMAGE)" .

.PHONY: image-sandbox
image-sandbox: ## Build the standard sandbox with a13n-envd and agent-browser
	@docker build -f deploy/docker/images/sandbox/Dockerfile -t "$(SANDBOX_IMAGE)" .

.PHONY: image-sandbox-slim
image-sandbox-slim: ## Build the minimal a13n-envd runtime image
	@docker build -f deploy/docker/images/sandbox/Dockerfile --build-arg SANDBOX_VARIANT=slim -t "$(SANDBOX_SLIM_IMAGE)" .

.PHONY: image-sandbox-desktop
image-sandbox-desktop: ## Build the sandbox with an automatically started X11 desktop
	@docker build -f deploy/docker/images/sandbox/Dockerfile --build-arg SANDBOX_VARIANT=desktop -t "$(SANDBOX_DESKTOP_IMAGE)" .

.PHONY: images
images: image-a13n-service image-browser image-sandbox image-sandbox-slim image-sandbox-desktop ## Build all local container images

.PHONY: image-check-browser
image-check-browser: sync ## Check retained Chromium, real viewer input, files and critical-process supervision
	@test "$$(docker image inspect --format '{{.Config.User}}' "$(BROWSER_IMAGE)")" = "browser"
	@A13N_TEST_BROWSER_DOCKER_IMAGE="$(BROWSER_IMAGE)" uv run --locked pytest -q --junitxml=test-results/browser-docker.xml \
		packages/a13n-service/tests/test_browser_selfhost_live.py::test_docker_profile_input_and_recovery \
		packages/a13n-service/tests/test_browser_selfhost_live.py::test_docker_critical_child_exit_ends_runtime \
		'packages/a13n-service/tests/test_browser_selfhost_live.py::test_selfhost_service_asset_transfer[docker]'
	@uv run --locked python -c "import xml.etree.ElementTree as ET; r = ET.parse('test-results/browser-docker.xml').getroot(); assert r.findall('.//testcase') and not r.findall('.//skipped')"

.PHONY: image-check-a13n-service
image-check-a13n-service: ## Smoke-check the existing a13n-service container image
	@test "$$(docker image inspect --format '{{.Config.User}}' "$(A13N_SERVICE_IMAGE)")" = "app"
	@printf '%s\n' \
		'from pathlib import Path' \
		'from subprocess import run' \
		'from tempfile import TemporaryDirectory' \
		'from a13n_service.runs.cloudflare.remote import tool_environment' \
		'from a13n_service.settings import load_settings' \
		'assert load_settings(Path("/app/service.toml")).provisioning.cloudflare.enabled' \
		'with TemporaryDirectory() as directory:' \
		'    env = tool_environment(Path(directory))' \
		'    run(["/usr/local/bin/wrangler", "--version"], cwd=directory, env=env, check=True)' \
		'    run(["/usr/local/bin/regctl", "version"], cwd=directory, env=env, check=True)' \
		| docker run --rm -i --entrypoint python "$(A13N_SERVICE_IMAGE)" -
	@docker run --rm "$(A13N_SERVICE_IMAGE)" a13n-service --config /app/service.toml run --help >/dev/null
	@docker run --rm --entrypoint python "$(A13N_SERVICE_IMAGE)" -c 'from a13n_service.app import CONSOLE; assert (CONSOLE / "index.html").is_file()'
	@test "$$(docker run --rm --user root "$(A13N_SERVICE_IMAGE)" sh -c 'id -u; grep ^CapEff /proc/self/status')" = "$$(printf '10001\nCapEff:\t0000000000000000')"

.PHONY: image-check-sandbox
image-check-sandbox: ## Smoke-check sandbox defaults, development account, sudo and daemon startup
	@test "$$(docker image inspect --format '{{.Config.User}}' "$(SANDBOX_IMAGE)")" = "root"
	@docker run --rm --user sandbox --entrypoint sh "$(SANDBOX_IMAGE)" -ec '\
		test "$$(id -u):$$(id -g)" = "1000:1000"; \
		test "$$A13N_ENVD_EXECUTION_UID:$$A13N_ENVD_EXECUTION_GID" = "1000:1000"; \
		test "$$A13N_ENVD_FULL_CONTROL" = "true"; \
		test "$${A13N_ENVD_EGRESS_MODE:-inherit}" = "inherit"; \
		test -w /workspace && test -w /home/sandbox && test -w /tmp/a13n; \
		test "$$(sudo -n id -u)" = "0"'
	@docker run --rm --user sandbox --entrypoint sh "$(SANDBOX_IMAGE)" -ec 'python3 --version; python3 -m pip --version; python3 -m venv /tmp/a13n/venv; uv --version; node --version; npm --version; pnpm --version; git --version; cc --version; c++ --version; make --version; pkg-config --version; a13n-envd --version'
	@docker run --rm "$(SANDBOX_IMAGE)"
	@python3 scripts/sandbox_smoke.py --image "$(SANDBOX_IMAGE)" --variant standard

.PHONY: image-check-sandbox-desktop
image-check-sandbox-desktop: ## Check desktop startup, restart and required-process supervision
	@python3 scripts/sandbox_smoke.py --image "$(SANDBOX_DESKTOP_IMAGE)" --variant desktop

.PHONY: image-check-sandbox-slim
image-check-sandbox-slim: ## Smoke-check the minimal daemon image without development tools
	@python3 scripts/sandbox_smoke.py --image "$(SANDBOX_SLIM_IMAGE)" --variant slim

.PHONY: image-check
image-check: images ## Build and smoke-check all container images
	@$(MAKE) --no-print-directory image-check-a13n-service image-check-browser image-check-sandbox image-check-sandbox-slim image-check-sandbox-desktop

.PHONY: python-check
python-check: lint typecheck ## Run Python workspace lint and type checks

.PHONY: python-check-all
python-check-all: python-check test python-build ## Run the complete Python gate

.PHONY: check
check: ## Format, then run fast checks in parallel (override with CHECK_JOBS=N)
	@printf '\n==> Format repository sources with pre-commit hooks\n'
	@$(MAKE) --no-print-directory format
	@printf '\n==> Run $(words $(CHECK_TARGETS)) independent checks with $(CHECK_JOBS) workers\n'
	@$(MAKE) --no-print-directory -j$(CHECK_JOBS) --assume-old=sync --assume-old=sync-hygiene --assume-old=frontend-sync $(CHECK_TARGETS)
	@printf '\n==> Formatting and checks completed\n'

.PHONY: check-all
check-all: dev-state-check eip-check examples-check-all frontend-check-all python-check-all rust-check-all service-contract-check ## Run the complete repository gate

.PHONY: clean
clean: ## Remove generated local artifacts
	@rm -rf .pytest_cache .ruff_cache dist examples/plugins/dist site target packages/a13n-harness-ui/a13n_harness_ui/static
	@pnpm --dir frontend run clean

.PHONY: help
help: ## Show available commands
	@printf 'Usage: make <target> [VARIABLE=value]\n\n'
	@printf 'Common workflows:\n'
	@printf '  make cli                           Start Harness UI; create its .env if missing\n'
	@printf '  make webui                         Build and start WebUI; print a generated login link\n'
	@printf '  make webui WEBUI_ARGS="--port 9000" Forward WebUI server options\n'
	@printf '  make cli CLI_ARGS="--help"         Forward options or subcommands to Harness UI\n'
	@printf '  make env-init                      Prepare both development .env files only\n'
	@printf '  make dev                           Start the local Service and Console in the background\n'
	@printf '  make dev-status                    Show the local URLs, ports and listeners\n'
	@printf '  make dev-stop                      Stop the applications; make dev-down also stops the stores\n'
	@printf '  make test PYTHON_TEST_DIRS=scripts/tests PYTHON_TEST_WORKERS=0\n'
	@printf '  make check CHECK_JOBS=4             Format, then run fast checks\n\n'
	@printf 'Environment overrides: HARNESS_UI_ENV=path, HARNESS_ENV=path, SERVICE_CONFIG=path\n'
	@printf 'Existing .env files are preserved; missing files need a sibling .env.example.\n\n'
	@printf 'All targets:\n'
	@awk 'BEGIN {FS = ":.*##"} /^[a-zA-Z0-9_-]+:.*##/ {printf "  %-38s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

.PHONY: service-dev dev-reset dev-state-check
service-dev: ## Prepare and run only this checkout's scripted model and Service in the foreground
	@$(SERVICE_DEV) service-dev

dev-reset: ## Delete this checkout's state and rebuild it (STATE=empty or STATE=seeded)
	@$(SERVICE_DEV) reset "$(STATE)"

dev-state-check: sync ## Check the local development tools, including seeding a disposable Service
	@uv run --locked ruff check --no-fix dev/service
	@uv run --locked ruff format --check dev/service
	@uv run --locked ty check dev/service
	@uv run --locked python -m pytest dev/service/tests -q --tb=short

.PHONY: service-e2e-docker
service-e2e-docker: sync image-sandbox ## Run the environment journey on the native Docker provider
	@SANDBOX_IMAGE="$(SANDBOX_IMAGE)" uv run --locked python -m e2e.service -k docker --require-all

.PHONY: service-boundaries
service-boundaries: sync ## Verify Service import direction
	@uv run --locked lint-imports --config packages/a13n-service/.importlinter

.PHONY: service-e2e-check
service-e2e-check: sync ## Check Service E2E code, fixtures and scenario selection without Docker
	@uv run --locked ruff check --no-fix e2e
	@uv run --locked ruff format --check e2e
	@uv run --locked ty check e2e
	@uv run --locked python -m pytest scripts/tests/test_service_e2e_tooling.py -q

.PHONY: service-config-check
service-config-check:
	@test -f "$(SERVICE_CONFIG)" || { echo "Missing Service settings: $(SERVICE_CONFIG). Run make setup first or set SERVICE_CONFIG to an existing file." >&2; exit 2; }

.PHONY: console-review
console-review: sync frontend-sync ## Launch Console with disposable real Service stores and model fixture
	@uv run --locked python -m dev.service.console_review --directory "$(CONSOLE_REVIEW_DIR)"
