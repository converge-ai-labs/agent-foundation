# syntax=docker/dockerfile:1.19

ARG SERVICE_INSTALL_SOURCE=workspace

# The Console is static browser code, so it builds once on the build platform for every image platform.
FROM --platform=$BUILDPLATFORM node:24-bookworm-slim AS console
WORKDIR /src/frontend
COPY frontend/package.json ./
RUN --mount=type=cache,id=a13n-console-npm,target=/root/.npm \
    npm install --global --no-audit --no-fund "$(node -p 'require("./package.json").packageManager')"

# Only these workspace packages are needed by Console. Keep source changes out
# of the dependency layer and retain downloaded packages when manifests change.
COPY frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
COPY frontend/patches/ ./patches/
COPY frontend/apps/a13n-console/package.json ./apps/a13n-console/package.json
COPY frontend/packages/a13n-ui/package.json ./packages/a13n-ui/package.json
RUN --mount=type=cache,id=a13n-console-pnpm,target=/pnpm/store \
    pnpm install --frozen-lockfile --store-dir=/pnpm/store --reporter=append-only

COPY frontend/tsconfig.base.json ./
COPY --exclude=**/tests --exclude=**/*.test.* --exclude=**/*.spec.* --exclude=**/test-durations.json frontend/apps/a13n-console/ ./apps/a13n-console/
COPY --exclude=**/tests --exclude=**/*.test.* --exclude=**/*.spec.* --exclude=**/test-durations.json frontend/packages/a13n-ui/ ./packages/a13n-ui/
COPY proto/a13n-service/openapi.json /src/proto/a13n-service/openapi.json
RUN pnpm --filter a13n-console build

# Wrangler's Node runtime and native dependencies must match the target image.
FROM node:24-bookworm-slim AS cloudflare-tools
RUN --mount=type=cache,id=a13n-wrangler-npm,target=/root/.npm \
    npm install --global --no-audit --no-fund wrangler@4.164.0 \
    && find /usr/local/lib/node_modules/wrangler -perm /022 -exec chmod go-w {} +

FROM ghcr.io/regclient/regctl:v0.11.3 AS regctl

FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS python-builder
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy
WORKDIR /app

FROM python-builder AS workspace-lock
COPY pyproject.toml uv.lock ./
COPY packages/a13n-envd-client/pyproject.toml packages/a13n-envd-client/pyproject.toml
COPY packages/a13n-harness/pyproject.toml packages/a13n-harness/pyproject.toml
COPY packages/a13n-stream-protocol/pyproject.toml packages/a13n-stream-protocol/pyproject.toml
COPY packages/a13n-harness-ui/pyproject.toml packages/a13n-harness-ui/pyproject.toml
COPY packages/a13n-logging/pyproject.toml packages/a13n-logging/pyproject.toml
COPY packages/a13n-service/pyproject.toml packages/a13n-service/pyproject.toml

FROM workspace-lock AS workspace
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --package a13n-service --no-install-workspace

COPY --exclude=tests packages/a13n-envd-client packages/a13n-envd-client
COPY --exclude=tests packages/a13n-harness packages/a13n-harness
COPY --exclude=tests packages/a13n-stream-protocol packages/a13n-stream-protocol
COPY --exclude=tests packages/a13n-logging packages/a13n-logging
COPY --exclude=tests packages/a13n-service packages/a13n-service
COPY docs/a13n-service docs/a13n-service
COPY scripts/export-a13n-service-openapi.py scripts/export-a13n-service-openapi.py
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --package a13n-service \
    && uv run --no-sync python scripts/export-a13n-service-openapi.py --skills-only
COPY --from=console --chmod=u=rwX,go=rX /src/frontend/apps/a13n-console/dist /app/packages/a13n-service/a13n_service/static

# Releases supply the Service wheel with its Console and Skill assets. CI also
# supplies matching library wheels to test this path before those libraries ship.
FROM python-builder AS release-wheel
RUN --mount=type=bind,from=service-wheel,target=/dist \
    --mount=type=bind,from=workspace-lock,source=/app,target=/lock \
    --mount=type=cache,target=/root/.cache/uv \
    uv venv --python /usr/local/bin/python3.13 /app/.venv \
    && uv export --directory /lock --locked --no-dev --package a13n-service \
        --no-emit-workspace --no-hashes --output-file /tmp/constraints.txt \
    && uv pip install --no-sources --constraint /tmp/constraints.txt --python /app/.venv/bin/python /dist/*.whl \
    && rm /tmp/constraints.txt \
    && uv pip check --python /app/.venv/bin/python

FROM ${SERVICE_INSTALL_SOURCE} AS service-install
# Normalize before the final COPY: changing permissions in the runtime stage
# copies the entire dependency tree into another image layer.
RUN find /app -perm /022 -exec chmod go-w {} +

FROM python:3.13-slim-bookworm AS runtime

ARG BUILD_VERSION=dev
ARG BUILD_REVISION=unknown
LABEL org.opencontainers.image.title="a13n-service" \
      org.opencontainers.image.description="Hosted agents, control services and Console for Agent Foundation" \
      org.opencontainers.image.source="https://github.com/converge-ai-labs/agent-foundation" \
      org.opencontainers.image.revision="${BUILD_REVISION}" \
      org.opencontainers.image.version="${BUILD_VERSION}" \
      org.opencontainers.image.licenses="Apache-2.0"

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tini \
    && rm -rf /var/lib/apt/lists/* \
    && test -r /etc/ssl/certs/ca-certificates.crt \
    && groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --create-home app

COPY --from=cloudflare-tools --chown=root:root --chmod=755 /usr/local/bin/node /usr/local/bin/node
COPY --from=cloudflare-tools --chown=root:root /usr/local/lib/node_modules/wrangler /usr/local/lib/node_modules/wrangler
COPY --from=regctl --chown=root:root --chmod=755 /regctl /usr/local/bin/regctl
RUN ln -s ../lib/node_modules/wrangler/bin/wrangler.js /usr/local/bin/wrangler

WORKDIR /app
# Keep the same absolute paths for the virtualenv and the development checkout sources.
COPY --from=service-install --chown=root:root /app /app
COPY --chown=root:root --chmod=644 deploy/docker/images/a13n-service/service.toml /app/service.toml
COPY --chown=root:root --chmod=755 deploy/docker/images/a13n-service/entrypoint.sh /usr/local/bin/a13n-entrypoint
RUN mkdir -p /app/var/objects \
    && chown -R app:app /app/var

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONFAULTHANDLER=1 \
    PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2 \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt

# BUILD_VERSION labels the artifact; the package itself owns its runtime version.
RUN python -c 'import importlib.metadata, os; v = importlib.metadata.version("a13n-service"); expected = os.environ["BUILD_VERSION"]; assert expected == "dev" or v == expected.replace("-rc.", "rc"), (v, expected)'

USER app
EXPOSE 8000
# The server answers only after startup, including an `all`/`control` automatic migration.
HEALTHCHECK --interval=30s --timeout=10s --start-period=120s --start-interval=2s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=5)"]
ENTRYPOINT ["a13n-entrypoint"]
CMD ["a13n-service", "--config", "/app/service.toml", "run"]
