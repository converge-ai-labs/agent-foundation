# Service end-to-end tests

`make service-e2e` runs the Service as operators deploy it and drives it as clients use it. It needs Docker.

Ordinary journeys share one Control and two Worker processes per pytest session, started with the installed `a13n-service run` entry point over HTTPS using parent-bound listeners, with a 3-second lease and sub-second scans. Each journey creates a fresh Workspace with its own providers and models, scripted model process, HTTP clients and temporary directory. Each Service stack logs in once; clients copy its cookies and CSRF token without sharing an async client across event loops, and name the journey's workspace in `X-Workspace-ID`, as a login session does for business routes. An API key's client names none: the key acts in its own workspace.

The SIGKILL and SIGTERM journeys share a dedicated `@pytest.mark.worker_fault` stack. Only its first Worker starts initially; each journey waits for it to claim the Run, then starts the successor before injecting the fault. Teardown restores the starting Worker layout for the next journey. Tests that need a different layout use `@pytest.mark.isolated_service(...)`: contention holds one Run on each one-slot Worker before submitting the queued inputs, and Kubernetes recovery owns its Control and Workers. Every stack clones a database from the session template migrated and bootstrapped once through the installed CLI. PostgreSQL and Redis are session-owned; journeys only inspect their own data.

Before reusing the shared Service, teardown waits for the journey's active runs, attempts, pending inbox entries and outbox work to settle. If they do not settle within the normal wait budget, the suite stops with a failure rather than running subsequent journeys against leftover work. Test data is discarded with the owned databases at session end, without a table-by-table reset.

The scripted model (`dev/fixtures/scripted_model.py`) answers each OpenAI-compatible request with the turn the journey scripted for it, can hold a request or pause the stream after its first text delta until a gate opens, and records each request.

Journeys use only the public HTTP API as the bootstrapped administrator or an API key. They signal processes and delete Redis keys to inject faults. Where the API does not show an invariant, such as which worker held an attempt or when its heartbeat ran, they read the database; they never write it. Package tests in `packages/a13n-service/tests` own business rules in-process; these journeys cover what only separate processes show.

| File                   | Journeys                                                                                                                                                         |
| ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `test_execution.py`    | Login, provider/model/agent setup, idempotent submission and continuation; SSE replay after deleting the Run's Redis stream mid-response                         |
| `test_recovery.py`     | Real heartbeats protecting one attempt after its original lease expires; SIGTERM drain and handoff                                                               |
| `test_control.py`      | Interrupt, authority revocation and approval resume across Control and Worker                                                                                    |
| `test_subagents.py`    | An async child's Run on a separate Thread and result delivery to the parent                                                                                      |
| `test_contention.py`   | Two occupied Workers, FIFO consumption and exactly-once handling on a contended Thread                                                                           |
| `test_memory.py`       | Cross-Worker file edits with stale-version detection; recovery from committed memory cursors after SIGKILL                                                       |
| `test_environments.py` | Shell execution, stop, restart with files intact, unmount and delete for local, Docker, Kubernetes and opted-in hosted providers; E2B renewal beyond its timeout |
| `test_egress.py`       | Controlled HTTPS allow/deny, one live credential rotation, Session reuse and revocation over each of HTTP and reverse WebSocket                                  |

```sh
make service-e2e                                # default journeys (excludes hosted and Kubernetes)
make service-e2e SERVICE_E2E_ARGS="-k recovery"   # a selection; any pytest arguments
make service-e2e SERVICE_E2E_ARGS="--lane memory-recovery --require-all"
make service-e2e-docker                          # build the native Docker image and run its lane
make service-e2e-check                          # code, fixture, configuration and selection checks without Docker
```

## Slow reverse-link file import

`test_client_transfer_backpressure.py` runs a native reverse-WebSocket Envd with one isolated Control/Worker stack and real PostgreSQL/Redis. A transparent TCP relay limits actual TLS carrier bytes to 20,000 bytes/s upstream and 200,000 bytes/s downstream. A Run imports a random 1 MiB file with `asset_ref` while three sibling Runs read a control file on independent Sessions over the same connection. The relay releases its rate limit after all three control tool results arrive and before the upload drains. The journey then verifies that all four Runs complete, the object has the expected size, SHA-256, and stored bytes, and the carrier never reconnects.

Build this checkout's daemon before selecting the journey:

```sh
cargo build --locked --package a13n-envd --no-default-features
A13N_ENVD_TEST_BINARY="$PWD/target/debug/a13n-envd" \
  make service-e2e SERVICE_E2E_ARGS="--require-all -k client_transfer_backpressure"
```

The ordinary CI `other` shard builds and supplies this binary. Without it, local collection still works and execution skips; `--require-all` fails instead. The journey owns its daemon, relay, workspace and credentials, and the shared fixture owns its disposable stores and Service processes. Its 240-second whole-test timeout includes cold Docker/Service startup. The test keeps product heartbeat, Session cleanup, transfer and lease budgets unchanged. The WebSocket data-delivery fence trades one Ping/Pong round trip per bounded data batch for a bounded bulk backlog; this test establishes liveness at the stated rates, not at arbitrary slower links.

The environment journey also reads recipe defaults and Agent/Thread/Run overrides inside Agent commands and their child processes, verifies that clearing the Thread map restores Agent defaults, exercises explicit and empty command overrides without leaking them to later commands, and checks that editing a template does not change a retained instance after stop/resume. The same assertions run for every selected provider.

The `docker` environment journey needs the native execution image (`make image-sandbox`, or `SANDBOX_IMAGE`) and uses the Engine the Docker CLI uses. A hosted journey needs its vendor account in the environment and creates billable sandboxes, which it deletes, after a failure too. Hosted journeys are marked `hosted` with their type and run only when asked for: with `--hosted`, a `-m` expression naming `hosted`, or a `-k` expression naming their type, such as `-k e2b`; any other selection, `-k environments` say, leaves them out.

The credential journeys are included in the `docker` selection and require the current standard sandbox image. They grant `SYS_ADMIN` and `NET_ADMIN` with unconfined seccomp/AppArmor to their disposable Linux container so Envd can create real controlled namespaces. An HTTPS receiver runs on a public-address alias on that container's loopback interface; no credential request reaches a public service. Its temporary CA is trusted by Envd, while commands use Envd's separate Session CA. The receiver records only header hashes and never echoes authentication. Both Egress carriers and the Docker lifecycle share a dedicated Service stack with HTTPS bound on `0.0.0.0` so the reverse daemon can reach it through the Docker host gateway. A guest TCP relay preserves the Control URL's loopback certificate identity; TLS verification stays enabled. Container and Service processes are removed on success and failure.

| Type      | Variables                                                                                                                                               |
| --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `e2b`     | `E2B_API_KEY`                                                                                                                                           |
| `daytona` | `DAYTONA_API_KEY`, `DAYTONA_ENVD_SNAPSHOT` (a compatible snapshot with Envd); `DAYTONA_ORGANIZATION_ID`, read from the key when unset                   |
| `modal`   | `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET`, `MODAL_ENVD_IMAGE`; optional `MODAL_WORKSPACE`. The journey deploys an empty App for its sandboxes and stops it |
| `vercel`  | `VERCEL_TOKEN`, `VERCEL_TEAM_ID`, `VERCEL_PROJECT_ID`                                                                                                   |
| `sprites` | `SPRITES_TOKEN`, `SPRITES_ORGANIZATION`; the token must permit creation with ownership labels (restricted tokens reject labels)                         |
| `boxd`    | `BOXD_API_KEY`, `BOXD_REGION` (`fra` or `nyc`); optional `BOXD_ORGANIZATION`. The journey uses a 1 vCPU / 4 GiB machine                                 |
| `kosa8`   | `KOSA8_API_KEY`; optional `KOSA8_REGION` (`us` or `us-ash1`) in the recipe. The journey uses a 2 vCPU / 4 GiB sandbox                                   |

For Modal, `hosted_account` passes only `image` and `timeout_seconds` in the recipe. The fixture exposes neither `base_image` nor `startup_command`. With `MODAL_ENVD_IMAGE=auto`, Service prepares a headless Envd image from `debian:trixie-slim` without the `python3` executable that `check_defaults` needs. An explicit image selects preinstalled Envd, so Service rejects the recipe because `startup_command` is missing.

```sh
set -a; . ~/.a13n/.env; set +a; make service-e2e SERVICE_E2E_ARGS="-k e2b"      # the E2B journeys
set -a; . ~/.a13n/.env; set +a; make service-e2e SERVICE_E2E_ARGS="--hosted"   # include hosted journeys
```

A journey whose dependency is missing is skipped with the reason in the report; `--require-all`, which CI passes, turns that skip into a failure, including a selected hosted journey without its account. Process logs of a failed journey are printed with its report.

[Service E2E CI](../../.github/workflows/ci-a13n-service-e2e.yml) runs four `memory-recovery`, nine `other` and three `docker` journeys. A single collection inventory checks that the lanes partition the default suite without overlap. CI requires all selected journeys to pass with `--require-all`. Docker and Kubernetes load the same source-matched Linux amd64 sandbox digest or the same-run build when the published image cannot be verified against the checkout inputs. Package test-only changes stay in their owning gate. The [manual Console review](../../dev/service/console-review.md) runs separately with `make console-review`.

## Kubernetes journeys

Kubernetes is explicitly selected with `-m kubernetes`. Set `E2E_KUBERNETES_PROFILE` to an absolute path to a trusted `ClusterProfile` JSON file with an absolute kubeconfig path, context, namespace allowlist, ownership ID, and `allow_port_forward` / `allow_plaintext_envd` enabled. The namespace and sandbox ServiceAccount must exist. Set `SANDBOX_IMAGE` to a compatible image already loaded into the cluster.

```sh
make service-e2e SERVICE_E2E_ARGS="-m kubernetes --require-all --junitxml=test-results/kubernetes-e2e.xml"
```

[Deployment CI](../../.github/workflows/ci-deploy.yml) uses pinned kind clusters and waits for node readiness before installation and tests. Pull request and main-branch selection includes the Kubernetes providers, images and smoke scripts. Scheduled and manual runs include the full suite.

- Helm smoke reuses source-matched Service and Browser images, or loads artifacts built once for the checkout. It signs in and starts one model fixture, then runs direct Pod-IP Envd and Chromium/VNC journeys. The same images roll forward to revision 2; the migration Job, readiness, existing session, and a model-backed Worker Run prove the upgrade.
- Six Kubernetes pytest journeys run through host-owned Service processes and real Pods over port-forward. The `kubernetes-storage` lane tests real PVC deletion and retained-claim reuse, a missing image and a container startup failure. The `kubernetes-recovery` lane tests the generic lifecycle, an isolated Worker and Control restart against the same Pod, and finalizer-blocked deletion using a UID-scoped Kubernetes watch. Both lanes require three passing cases and retain reports and failure logs.

Package-level fake API tests complement these journeys with deterministic lost responses, conflicts, replacement UIDs and ownership changes. Real kind tests verify container execution and storage behavior that fake API responses cannot establish. The single-node kind gate exercises its default storage class; it does not establish multi-node or production CSI behavior.

These suites run separately from `make test`, which owns in-process package and tooling tests. CI reports `Service E2E support`, two `Service E2E scenarios` shards and `Service E2E Docker`; the aggregate `Service E2E` check requires all of them to succeed.
