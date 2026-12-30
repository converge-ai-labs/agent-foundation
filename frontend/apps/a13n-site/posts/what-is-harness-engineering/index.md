---
title: What is harness engineering?
description: 'Harness engineering for AI agents, not electrical wiring: see how a model loop uses tools, Skills, memory, sandboxes and checkpoints to publish a package.'
date: '2026-12-18'
authors: [a13n team]
---

In AI, **harness engineering** means designing and testing the software that turns a model’s decisions into actions. Here, “harness” refers to software, not an electrical wiring assembly. An **AI agent harness** runs the model in a loop, checks proposed tool calls and feeds results back to the model. It can load procedures from Skills, retrieve facts from memory, run commands in sandboxes and produce checkpoints for the host to save.

Take a package release. The agent reads the release Skill, builds in a sandbox without the publishing token and records the artifact digest in a checkpoint. If the upload times out, the next step is to compare that digest with the version in the registry. A matching digest tells the agent it can stop without uploading twice.

Who runs the loop? Embed [a13n Harness](/docs/a13n-harness/) when your Python app supplies permissions and saves checkpoints. Deploy [a13n Service](/docs/a13n-service/) when you need a shared API, workspace roles and background workers. [From harness to agent app](/blog/from-harness-to-agent-app/) follows the same recovery problem across that boundary.

## Anatomy of an agent harness

On each model call, the harness assembles instructions, relevant history and available tool definitions. The model can return a proposed action. The runtime validates the arguments, applies policy, dispatches the permitted call and feeds its result back into the next decision. The loop can also finish with validated output, suspend for input or stop on a limit or failure.

In a13n Harness, three values change on different schedules:

| Value          | Lifetime                          | In the release agent                                                     |
| -------------- | --------------------------------- | ------------------------------------------------------------------------ |
| `AgentSpec`    | Reusable definition               | Instructions, model selection and usage limits                           |
| `RunBindings`  | Supplied by the host for this Run | The execution environment, selected Skills and live integrations         |
| `HarnessState` | Portable continuation of a Thread | Message history, Capability state and provider-defined Environment state |

The distinction matters when permission changes mid-task. An engineer can approve the build and revoke registry access before the next Run. The agent should remember which artifact it built and still have to obtain current authority to publish it.

Here is the handoff between two successful turns, with a built executable and two sets of host bindings. The JSON round trip marks the place where the host would store and retrieve a checkpoint.

```python
from a13n_harness import HarnessState

first = await executable.run("Inspect the release candidate.", bindings=build_bindings)
first.output_or_raise()
saved = first.state.model_dump_json()

second = await executable.run(
    "Check whether this version is already in the registry.",
    previous_state=HarnessState.model_validate_json(saved),
    bindings=inspection_bindings,
)
assert first.thread_id == second.thread_id
assert first.run_id != second.run_id
```

The [offline quickstart](/docs/a13n-harness/getting-started/) runs the two-turn loop with a deterministic model. For a live interface, [a13n-stream-protocol](/docs/a13n-stream-protocol/) translates observations such as text deltas and tool calls into AG-UI events. A browser can show that an upload started while the host is still waiting for evidence of its outcome.

| Failure observed                                       | Harness layer           | Observable check                                                              |
| ------------------------------------------------------ | ----------------------- | ----------------------------------------------------------------------------- |
| The release targets the wrong registry.                | Prompt and context      | Inspect the prepared request for the release rules and the resolved registry. |
| A build-only Run proposes a publish.                   | Tool authorization      | Check the denial and confirm the registry received no publish request.        |
| The worker stops after the registry accepts a publish. | Checkpoint and recovery | Look up the version and artifact digest in the registry before retrying.      |

## Budget attention at the decision point

Context engineering determines what reaches the model. Two costs matter here: how much of the window the input occupies, and how much unrelated material the model must sort through to make this decision. A cached catalog still takes up context. A concise summary of a failed build can still omit the one line that identifies the wrong target architecture.

Keep the artifact name, version, digest and failing check close to the current decision. Leave the full build log available for a targeted read. For a large procedure library, separate the Skills bound to the Run from the subset described in the opening instructions.

A release Skill can declare a command trigger in `SKILL.md`. For example, this rule matches the illustrative CLI `site-cli publish`:

```yaml
expose-in-instructions: false
triggers:
  - shell: [site-cli, publish]
```

When the model proposes that command with the Skill unread, Harness pauses the call before dispatch. The model can read the procedure, check the target and change its arguments. [Just-in-time skill injection](/blog/just-in-time-skill-injection/) trades a smaller initial prompt for work at the first match. A broad trigger that pulls in a dozen procedures recreates the attention problem at the tool boundary.

A different problem arises when the author of a patch also reviews it. Compressing the author’s history preserves the assumptions behind the patch. A reviewer can instead start with the contract, the diff and the test evidence. [Partitioning attention in one repository](/blog/partitioning-attention-in-one-repository/) describes how we use independent conversations in [Harness UI](/docs/a13n-harness-ui/) for that split.

## Give the tool only the authority it needs

A release procedure can ask the model to check a registry URL. The tool decides which arguments are valid. The host decides whether the call needs approval. The [execution environment](/docs/environments/) determines which files and network destinations the command can actually reach.

Suppose the build runs package scripts from a pull request. A carefully reviewed publish call offers little protection if those scripts already have the publishing token. Run the build without that credential. Pass the reviewed artifact and digest to a separate publishing step. On supported Linux deployments, [Envd controlled egress](/docs/a13n-envd/egress/) can inject a secret into an approved HTTPS request outside the command process.

The remaining question is what the allowed endpoint accepts. A destination rule can permit access to a registry that hosts many packages. Scope the credential to the intended operation and verify the package identity before sending the request.

## Recover the effect, not just the conversation

A publisher sends an upload. The registry accepts it. The worker dies before the tool result reaches a durable checkpoint. A replacement worker sees the same unanswered call it would see if the request had never left the machine.

> A missing tool result tells you what the agent knows. It cannot tell you what the registry committed.

Harness uses a tool’s `recovery_retryable()` declaration and the resume policy to determine which unanswered calls it may retry under fresh permissions. For an interrupted publication, query the registry by package and version. If the digest matches, record success. If it differs, stop and reconcile the conflict. If the registry cannot give a definitive answer, keep the outcome unresolved.

The host owns [durable checkpointing](/docs/a13n-harness/state-and-resume/). A single-process app can save state after a turn. A multi-worker host must also prevent a stale worker from overwriting newer progress and save pending approvals with the state they refer to.

## Evaluate the whole loop

An evaluation harness gives the agent a starting state, a budget and an independent way to grade the result. For this release task, put the failure between the registry commit and the tool response. Inspect the registry and request log after recovery. A correct final answer paired with a second upload attempt should fail the test.

Vary one condition at a time. Compare eager and triggered Skill delivery on the same tasks and model. Record task success, input tokens, latency to the first useful action and calls stopped for review. Include tasks that never publish: they pay the upfront catalog cost and receive none of its benefit.

Two published evaluations illustrate why the measurement boundary belongs beside the score:

- [Terminal-Bench 4.0](/blog/terminal-bench-4-benchmark/) recorded 36 passes on 62 tasks with GPT-6.1 Sol. The inference-cost estimate used the 61 tasks with complete official usage records and Codex’s per-task cache-hit assumptions.
- [FrontierHarness Eval](/blog/frontierharness-eval-kimi-k3/) recorded 21 passes on 30 selected tasks with Kimi K3. Three local DeepSWE trials ran longer than 3,600 seconds, a cutoff visible in the baseline data. Which phases count toward the clock affects the comparison.

For the release agent, the most useful regression test may be a single interrupted upload. It forces the design to say exactly where authority comes from, what survives a crash and which observation is sufficient to declare success.

The [coding agent workbench](/use-cases/coding-agent-workbench/) applies the same checks to a repository workflow.
