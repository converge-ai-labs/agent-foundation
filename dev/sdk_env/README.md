# Disposable Service for SDK integration tests

Run an independently installed SDK against a real, fresh Service. The runner starts the stack, provisions it through real Service CLI and HTTP operations, runs one command, then removes the stack and returns that command's exit status.

## Run

Requirements: Linux, Python 3.11+, Git, and a local Docker Engine with Compose v2. The runner and HTTP smoke use only the Python standard library. The Service and model fixture run inside containers; the SDK command runs on the host.

```sh
python3 -m dev.sdk_env run --profile human -- python3 -m dev.sdk_env.smoke
uv run python -m dev.sdk_env run --cwd /path/to/sdk -- ./scripts/accept-installed
```

`--image` defaults to the published Service 0.9.0 multi-platform digest. Supply another Service OCI reference to test a different release. The bundled HTTP smoke uses the 0.9.0 wire protocol; when targeting 0.8.x, run a command built for that release.

`--source-ref <full-commit-sha>` builds from a local commit descended from the 0.8.0 release. Keep that commit, its ancestry, and the full build inputs in Git. Both modes use the same provisioning. Source builds use the repository's Service Dockerfile and take longer, especially on a cold cache.

An SDK CI job can check out this repository at a reviewed commit using sparse paths `dev/sdk_env` and `dev/fixtures`, then run from that checkout using `--cwd` to select its own repository. It does not build Service or install Agent Foundation dependencies in image mode. Install the SDK artifact inside the SDK repository's CI workflow.

## Command environment

| Variable                      | Value                                                                                               |
| ----------------------------- | --------------------------------------------------------------------------------------------------- |
| `A13N_SERVICE_URL`            | HTTPS origin on a Docker-assigned IPv4 loopback port                                                |
| `A13N_API_KEY`                | One-time-issued Bearer credential scoped to the test workspace                                      |
| `A13N_WORKSPACE`              | Test workspace ID                                                                                   |
| `A13N_AGENT`                  | Agent accepting text or structured model output                                                     |
| `A13N_CLIENT_TOOL_AGENT`      | Agent with the blocking `local_review` client tool                                                  |
| `A13N_ASYNC_TOOL_AGENT`       | Agent with the asynchronous `async_review` client tool                                              |
| `A13N_CA_BUNDLE`              | File containing the stack's public TLS certificate; pass it to the SDK's custom trust configuration |
| `A13N_LOGIN_CREDENTIALS_FILE` | `--profile human` only: mode-0600 JSON on `/dev/shm` with `email`, `password`, and `workspace_id`   |

The runner replaces inherited `A13N_*` settings. It keeps other SDK inputs, inherits stdout and stderr, and runs with stdin closed. The default command deadline is 300 seconds; override it with `--timeout`. Use a trusted SDK command: it receives the key and can read the login file when requested. Avoid echoing the credentials in SDK output. The credential and CA files disappear when the runner exits. For example, Node can load the CA at process start with `NODE_EXTRA_CA_CERTS="$A13N_CA_BUNDLE" node …`; do not disable certificate verification.

## Scripted model

Triggers are matched against the latest user input, not against earlier turns or runtime context.

| Prompt                            | Agent                | Behavior                                                                                                                             |
| --------------------------------- | -------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `say hello` or any unmarked input | Any                  | Streams several chunks, completing with `Hello from a13n scripted model.`                                                            |
| `[json]`                          | Ordinary             | Completes with `{"ok": true, "answer": 42}` as an object                                                                             |
| `[tool]`                          | Blocking client tool | Waits for `local_review`; resume with the returned value to complete with `Reviewed: <result>`                                       |
| `[async_tool]`                    | Async client tool    | Creates a retained `async_review` execution; the Run can finish before you respond to the execution                                  |
| `[hold]`                          | Any                  | Waits at the model gate; cancel the Run through Service                                                                              |
| `[fail]`                          | Any                  | Returns an immediate model-provider HTTP 400 and the Run fails; this does not inject a failure into the SDK's Service HTTP transport |

Neither the model nor the stores expose a host port. For a manual gate release, send `POST /fixture/gates/sdk-hold` from inside the `model` container. Releasing the gate unblocks later `[hold]` requests in the same stack as well.

## Isolation and diagnostics

Each command owns a new Compose project, network, PostgreSQL, Redis, model and object storage. It uses no local Service development state, Docker socket mount, or production credentials. The runner drains Service before removing dependent containers and volumes, including when the command fails or receives `SIGINT`/`SIGTERM`.

`--diagnostics <directory>` retains stage outcomes, runner commit, selected Service reference, and the last redacted Service log records, under the printed project name. Only allowlisted log metadata is retained, not free-form messages, request bodies, raw errors, or credentials. SDK command output is separate. If the runner itself is killed with `SIGKILL` or the Docker daemon becomes unavailable, clean up just the printed project after the daemon recovers:

```sh
SDK_ENV_IMAGE=<any-nonempty-reference> docker compose --env-file /dev/null \
  -f dev/sdk_env/compose.yaml -p <printed-project> down --volumes --remove-orphans
```

Use the printed project selector with `docker container ls`, `docker network ls`, and `docker volume ls` (`--filter label=com.docker.compose.project=<project>`) to verify teardown. Never prune shared Docker state to clean up a test run.
