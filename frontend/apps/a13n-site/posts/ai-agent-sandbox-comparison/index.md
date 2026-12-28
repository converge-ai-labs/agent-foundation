---
title: 'AI agent sandboxes: isolation and execution compared'
description: Compare OS sandboxes, Docker, gVisor and microVMs, then trace what E2B, Daytona, Modal, OpenSandbox, Docker Sandboxes and a13n preserve across a restart.
date: '2026-12-18'
authors: [a13n team]
---

An AI agent sandbox limits what code running on the agent’s behalf can read, change and contact. Choosing one takes three decisions: which boundary contains the process, who operates the machines and what survives when work stops. An execution API can make two sandboxes look identical until the first restart.

This comparison uses the project and provider documentation available on December 18, 2026. It distinguishes the capabilities a platform offers directly from the subset an integration uses.

## Pick the isolation boundary

A coding agent can run a package installer, which runs a build script, which starts a compiler. Reviewing the installer command covers one decision. The sandbox has to constrain the whole process tree. Start with the code you trust least and the resources it must never reach.

| Boundary                                                                         | Where the workload’s system calls go                                                                                                         | Operational trade-off                                                                                                   |
| -------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| [OS sandbox](/docs/a13n-envd/isolation/)                                         | The host kernel applies restrictions to local processes. Envd can use Linux Landlock for file contents or a restricted view with bubblewrap. | Reuse installed tools. Check file metadata, network access and platform support separately.                             |
| [Standard Linux Docker container](https://docs.docker.com/engine/security/)      | Processes use the Docker host’s kernel, with namespaces for isolation and cgroups for resource control.                                      | Package a reproducible toolchain. Audit writable mounts, capabilities and access to the host daemon.                    |
| [gVisor](https://gvisor.dev/docs/architecture_guide/intro/)                      | The Sentry implements a Linux system call interface in user space and makes its own restricted calls to the host.                            | Reduce the host kernel interface exposed to the workload. Test the build tools that depend on specific kernel features. |
| [Firecracker microVM on KVM](https://github.com/firecracker-microvm/firecracker) | The guest kernel handles the workload’s calls inside a hardware-virtualized machine.                                                         | Give the workload its own kernel. Budget for guest images, boot or restore, networking and host maintenance.            |

A writable checkout remains writable behind any of these boundaries. If the task only needs to inspect a patch, mount a read-only copy. If it needs to compile, give it a separate output directory. If it needs to change the tree, decide how the diff leaves the sandbox before letting the test suite run.

[Kubernetes RuntimeClass](https://kubernetes.io/docs/concepts/containers/runtime-class/) selects a configured runtime for a Pod. “Runs on Kubernetes” tells you who schedules the work. Ask which runtime the Pod actually gets, which volumes it mounts and where outbound policy takes effect. [Where agents run their commands](/blog/where-agents-run-their-commands/) follows those choices from a local account to remote machines.

## Compare execution platforms by what you need to keep

A search for an E2B alternative can mean two very different things: keeping a Python process alive between turns, or bringing the machines and network policy under your own administration. The first requirement concerns memory. The second concerns the control plane.

| Option                                                                     | Deployment or interface                                                                                       | What to check before choosing it                                                                                                                               |
| -------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [E2B](https://docs.e2b.dev/sandbox/persistence)                            | Managed sandbox API with pause and resume                                                                     | Pause preserves files and memory. Useful when a loaded dataset or running interpreter is expensive to reconstruct. Check retention against expected idle time. |
| [Daytona](https://www.daytona.io/docs/en/network-limits/)                  | Managed sandboxes with network controls subject to organization policy                                        | Check whether the account can set per-sandbox domain or CIDR rules. With a13n stop/start, plan to restart processes.                                           |
| [Modal](https://modal.com/docs/guide/sandbox-snapshots)                    | Managed sandboxes with filesystem, directory and memory snapshots                                             | A root filesystem snapshot excludes mounted Volumes. The a13n integration uses a filesystem snapshot and creates a new sandbox on start.                       |
| [OpenSandbox](https://github.com/opensandbox-group/OpenSandbox)            | Self-hosted lifecycle and execution APIs for Docker and Kubernetes, with desktop examples and egress controls | Select the runtime and storage policy. Your team operates the fleet and the service that allocates sandboxes.                                                  |
| [Docker Sandboxes, local](https://docs.docker.com/sandboxes/architecture/) | A microVM on the developer’s machine with its own Docker daemon and a host-side network proxy                 | Inspect which project directories are shared. The agent can build containers without access to the host daemon.                                                |
| [a13n Environments](/docs/environments/)                                   | Python execution interface in `a13n-harness`, usable on its own or through Service                            | Choose the underlying provider. Its lifecycle determines what can be restored; the execution interface determines how the agent works there.                   |

A team can use a13n **with** E2B, Daytona or Modal. The [cloud provider adapters](/docs/environments/cloud-providers/) support Native Files & Shell or Envd on E2B and use Envd on Daytona and Modal. If an application depends on a provider-specific snapshot operation, check the adapter before moving the workload.

## Separate the machine from the execution session

In a13n, the provider creates or locates a target. On the Envd path, [a13n-envd](/docs/a13n-envd/) runs there. The connector opens a Session over EIP with a fixed working directory. The agent can start a command, read its output and check its exit status. [How agents use execution environments](/blog/how-agents-use-execution-environments/) shows the tool calls; [how an execution environment runs a command](/blog/how-an-execution-environment-runs-a-command/) follows the process on the other side.

Two Sessions on the same directory can change the same files. Closing a Session releases its execution resources and leaves the workspace files in place. For mutually untrusted workloads, allocate separate outer environments. For concurrent edits within one team, separate worktrees may be enough to prevent accidental overwrites.

Two [Service deployments](/docs/a13n-service/environments/) illustrate the range:

- **Kubernetes:** each instance runs as a Pod with Envd in a designated container. Configure persistent storage when the checkout needs to outlive the Pod, then test a replacement Pod against that storage.
- **Cloudflare Containers:** a Worker gateway connects Service to a short-lived container. This provider supports renewal and deletion, with no stop/resume or persistent workspace. Export the result while the instance is alive.

## Decide where credentials and desktop access belong

A command that can download private dependencies needs a path to a registry. It may have no reason to see a reusable token. On supported Linux hosts, [Envd controlled egress](/docs/a13n-envd/egress/) gives the command a placeholder. A broker outside the worker checks the destination and injects the credential into an approved HTTPS header. [How agent sandboxes control outbound network access](/blog/how-agent-sandboxes-control-outbound-network-access/) traces the request.

Test both sides of that rule with a disposable credential. Fetch an allowed dependency, confirm an unrelated destination is blocked and inspect the command’s environment for the placeholder. Check the credential’s scope too: a registry that permits downloads and uploads at the same hostname needs an authorization decision beyond the hostname.

Desktop automation changes the boundary. [Envd computer use](/docs/a13n-envd/computer-use/) requires a supported interactive desktop, disabled Envd OS Sandbox and inherited egress. For an untrusted GUI task, put the desktop in a dedicated outer environment and enforce networking there. A browser signed in to an administrator account brings that authority into reach of the agent’s mouse and keyboard.

| Workload                        | Reachable data                                 | Isolation boundary                                                           | Verification                                                                                                        |
| ------------------------------- | ---------------------------------------------- | ---------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| Read-only patch inspection      | Selected checkout and diff                     | Read-only mount; no credentials or network needed                            | Read the diff and confirm a test write inside the checkout is denied.                                               |
| Build with private dependencies | Writable build directory and approved registry | Isolated worker with brokered egress and a read-only registry credential     | Fetch one allowed dependency; confirm an unrelated destination is denied and the process sees only the placeholder. |
| Signed-in desktop               | Everything the desktop account can reach       | Dedicated desktop in an outer sandbox with scoped account and network policy | Confirm the account can open the reviewed artifact, and unrelated privileged pages are inaccessible.                |

[Computer use for sandboxed agents](/use-cases/computer-use-sandbox-agents/) shows how to move a reviewed artifact between the build and desktop. [Live computer use](/blog/live-computer-use/) describes Guide and Control modes and shows how a user interruption cancels queued desktop actions in Control mode.

## Measure cold starts at the first useful command

Measure from task admission to the first successful read of a known file in the intended checkout. Record allocation, image preparation, workspace restore and execution readiness separately. A fast create response can precede a long dependency download. Run cold, warm and resumed cases with the same image, repository and region, and report their latency distributions separately.

If preparation and inference start together, the wait at the first tool call is the preparation time left when the model asks for the tool. [Starting inference before the sandbox wakes](/blog/starting-inference-before-the-sandbox-wakes/) explains when a previously authorized observation can support that first model call. A decision that depends on the current file contents still needs a live read.

Finish the trial by writing a marker file and keeping a second marker only in a process variable. Stop and resume the target through the API you intend to use. Read both markers, check the network rule again and export the artifact. That small test distinguishes a restored process, a restored filesystem and a fresh machine behind the same API.
