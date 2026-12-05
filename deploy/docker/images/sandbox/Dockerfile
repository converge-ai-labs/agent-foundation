# syntax=docker/dockerfile:1

# Local builds compile this checkout; CI publications select same-run artifacts.
ARG ENVD_BINARY_SOURCE=source
ARG SANDBOX_VARIANT=standard
ARG ENVD_VARIANT=auto

FROM rust:1.96-trixie AS builder
ARG TARGETARCH
ARG SANDBOX_VARIANT
ARG ENVD_VARIANT
# Use the SDK's versioned prebuilt runtime, embedded in the shipped daemon.
ENV BOXLITE_DEPS_STUB=2 BOXLITE_EMBED_RUNTIME=1
RUN if [ "$ENVD_VARIANT" = vm ]; then \
      apt-get update \
      && apt-get install -y --no-install-recommends protobuf-compiler \
      && rm -rf /var/lib/apt/lists/*; \
    fi

WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY crates/a13n-envd/Cargo.toml crates/a13n-envd/README.md crates/a13n-envd/LICENSE crates/a13n-envd/build.rs ./crates/a13n-envd/
COPY crates/a13n-envd/build_support/ crates/a13n-envd/build_support/
COPY crates/a13n-envd/src/ crates/a13n-envd/src/
COPY crates/a13n-envd/protocol/ crates/a13n-envd/protocol/
# Keep compiler intermediates out of exported image/cache layers. Only the daemon
# is consumed by the runtime; cache mounts still accelerate repeated local builds.
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/usr/local/cargo/git \
    --mount=type=cache,id=a13n-envd-target-${TARGETARCH},target=/src/target,sharing=locked \
    variant="$ENVD_VARIANT" \
    && if [ "$variant" = auto ]; then \
         if [ "$SANDBOX_VARIANT" = desktop ]; then variant=default; else variant=slim; fi; \
       fi \
    && case "$variant" in default) features=desktop ;; slim) features="" ;; vm) features=vm ;; *) exit 1 ;; esac \
    && if [ "$variant" = vm ]; then \
         cargo build --release --locked --package a13n-envd --no-default-features --features "" \
         && cp target/release/a13n-envd target/release/a13n-envd-guest-worker \
         && export A13N_ENVD_GUEST_WORKER_BINARY="$PWD/target/release/a13n-envd-guest-worker"; \
       fi \
    && cargo build --release --locked --package a13n-envd --no-default-features --features "$features" \
    && install -D target/release/a13n-envd /out/a13n-envd

FROM scratch AS envd-source
COPY --from=builder /out/a13n-envd /a13n-envd

FROM scratch AS envd-prebuilt
ARG TARGETARCH
COPY --chmod=0755 tmp/sandbox-binaries/${TARGETARCH}/a13n-envd /a13n-envd

# BuildKit skips the Rust builder entirely when prebuilt is selected.
FROM envd-${ENVD_BINARY_SOURCE} AS envd

FROM node:24-trixie-slim AS node
FROM ghcr.io/astral-sh/uv:0.7.4 AS uv
FROM debian:trixie-slim AS slim-runtime
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libgcc-s1 tini util-linux \
    && rm -rf /var/lib/apt/lists/*
COPY --chmod=0755 deploy/docker/images/sandbox/entrypoint.sh /usr/local/bin/a13n-sandbox-entrypoint
ENTRYPOINT ["tini", "--", "a13n-sandbox-entrypoint"]

FROM python:3.13.12-slim-trixie AS standard-runtime

COPY --from=node /usr/local/ /usr/local/
COPY --from=uv /uv /uvx /usr/local/bin/

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bash build-essential ca-certificates chromium curl fonts-noto-cjk fonts-noto-color-emoji \
        git iproute2 jq libc-bin nftables openssh-client patch pkg-config procps ripgrep sudo \
        tini unzip util-linux zip \
    && rm -rf /var/lib/apt/lists/* \
    && npm install --global pnpm@10.11.1 agent-browser@0.39.0 \
    && npm cache clean --force \
    && install -d /usr/local/share/a13n/skills \
    && cp -R /usr/local/lib/node_modules/agent-browser/skills/agent-browser /usr/local/share/a13n/skills/ \
    && printf 'sandbox ALL=(ALL:ALL) NOPASSWD: ALL\n' > /etc/sudoers.d/sandbox \
    && chmod 0440 /etc/sudoers.d/sandbox \
    && visudo -cf /etc/sudoers

# System Chromium is available on both published architectures; startup is offline.
ENV AGENT_BROWSER_EXECUTABLE_PATH=/usr/bin/chromium
COPY --chmod=0755 deploy/docker/images/sandbox/init-skills.sh /usr/local/bin/a13n-sandbox-init
COPY --chmod=0755 deploy/docker/images/sandbox/entrypoint.sh /usr/local/bin/a13n-sandbox-entrypoint
ENTRYPOINT ["tini", "--", "a13n-sandbox-entrypoint"]

FROM standard-runtime AS desktop-runtime
RUN apt-get update \
    && apt-get install -y --no-install-recommends xvfb openbox xauth x11-utils x11-xkb-utils x11vnc websockify \
    && rm -rf /var/lib/apt/lists/*
COPY --chmod=0755 deploy/docker/images/sandbox/desktop.py /usr/local/bin/a13n-sandbox-desktop
COPY --chmod=0755 packages/a13n-service/a13n_service/providers/environment/desktop_guest.py /opt/a13n-desktop-access.py
ENTRYPOINT ["tini", "--", "a13n-sandbox-entrypoint", "a13n-sandbox-desktop"]

# Standard/slim tooling uses the core daemon; desktop tooling requires desktop support.
FROM ${SANDBOX_VARIANT}-runtime AS runtime
RUN groupadd --gid 1000 sandbox \
    && useradd --uid 1000 --gid sandbox --create-home --shell /bin/bash sandbox \
    && install -d -o sandbox -g sandbox /workspace /tmp/a13n \
    && install -d -m 0700 /var/lib/a13n-envd /run/a13n-envd-state

COPY --from=envd /a13n-envd /usr/local/bin/a13n-envd
COPY LICENSE /usr/share/licenses/a13n-envd/LICENSE

# Source identity must not invalidate the stable toolchain installation layer.
ARG BUILD_VERSION=dev
ARG BUILD_REVISION=unknown
ARG SANDBOX_VARIANT
ARG ENVD_VARIANT
LABEL ai.a13n.environment.user="sandbox" \
      ai.a13n.sandbox.variant="${SANDBOX_VARIANT}" \
      ai.a13n.envd.variant="${ENVD_VARIANT}" \
      org.opencontainers.image.title="a13n-sandbox" \
      org.opencontainers.image.description="Agent Foundation ${SANDBOX_VARIANT} execution image" \
      org.opencontainers.image.source="https://github.com/converge-ai-labs/agent-foundation" \
      org.opencontainers.image.revision="${BUILD_REVISION}" \
      org.opencontainers.image.version="${BUILD_VERSION}" \
      org.opencontainers.image.licenses="Apache-2.0"

# Verify the copied artifact, including prebuilt/source flavor selection.
RUN variant="$ENVD_VARIANT" \
    && if [ "$variant" = auto ]; then \
         if [ "$SANDBOX_VARIANT" = desktop ]; then variant=default; else variant=slim; fi; \
       fi \
    && test "$(a13n-envd --build-variant)" = "$variant" \
    && { [ "$SANDBOX_VARIANT" != desktop ] || [ "$variant" != slim ]; }

# A release label must agree with the version compiled into the daemon.
RUN test "$BUILD_VERSION" = dev || test "$(a13n-envd --version)" = "a13n-envd $BUILD_VERSION"

# The daemon retains root; Session file operations and commands switch accounts.
# The standard variant also supplies passwordless sudo for development tasks.
USER root
WORKDIR /workspace
ENV A13N_ENVD_EXECUTION_UID=1000 \
    A13N_ENVD_EXECUTION_GID=1000 \
    A13N_ENVD_FULL_CONTROL=true \
    A13N_ENVD_STATE_DIR=/var/lib/a13n-envd \
    A13N_ENVD_RUNTIME_DIR=/run/a13n-envd-state
# Egress remains opt-in: the outer runtime must also grant namespace permissions.
CMD ["a13n-envd"]
