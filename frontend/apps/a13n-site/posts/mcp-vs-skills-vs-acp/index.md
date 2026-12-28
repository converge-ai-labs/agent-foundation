---
title: 'MCP, Agent Skills, and ACP: choosing the right boundary'
description: Use MCP to connect external tools and data, Agent Skills to deliver procedures on demand, and ACP to let a separate agent runtime own the loop.
date: '2026-12-28'
authors: [a13n team]
---

MCP defines how an agent reaches external tools and data. Agent Skills define the procedure the model should follow. ACP defines how a client works with a separate agent runtime that owns the model and tool loop. A single pull request review can use all three boundaries.

## Choose the boundary

| Boundary                     | What it defines                                                                                                                | Use it when                                                                                                        |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------ |
| Model Context Protocol (MCP) | An interface to external tools and resources. A remote connection can use OAuth or another credential supported by the server. | The agent needs to read or act in a system such as GitHub.                                                         |
| Agent Skills (`SKILL.md`)    | A portable procedure with a name and description and a body the agent can read when it needs the details.                      | A recurring task needs a runbook. Load its details on demand to keep unrelated procedures out of the prompt.       |
| Agent Client Protocol (ACP)  | A client-to-agent session interface. The runtime on the agent side drives model calls and tool choices.                        | An editor or workbench needs to work with an existing runtime such as Codex or Claude Code through an ACP adapter. |

A project’s `AGENTS.md` carries standing repository guidance: which contracts to read, where changes belong, and what counts as verification. Harness UI discovers the project file from the active workspace root. A review `SKILL.md` can hold the procedure for inspecting a pull request and come into context when that procedure is needed. See [Harness UI instructions and guidance](/docs/a13n-harness-ui/agents-and-subagents/#instructions-and-guidance) and [Harness Skills](/docs/a13n-harness/skills/).

## Compose a read-only pull request review

1. **Set the repository rules.** Use `AGENTS.md` to identify the governing contracts and required checks. Put the review sequence in a `SKILL.md`: confirm the repository and PR number, inspect the diff against the base, and report findings with file references.
2. **Limit GitHub access.** Connect the [GitHub remote MCP server](/integrations/github/) with a fine-grained personal access token. Limit private repository access to the selected repository and grant `Pull requests: Read-only`; the token includes `Metadata: Read-only` and retains read-only access to all public repositories. Discover the pull request lookup and verify it against a known PR by checking its title and URL. In a13n Service, a [Connection](/docs/a13n-service/tools/) can filter the tool catalog and the Agent binding can set per-tool permissions. The credential and tool policy enforce access independently of the review procedure.
3. **Decide who runs the loop.** With a native Harness UI Agent, Harness runs the loop and can pause a matching tool call until the model has read the review Skill. With an [external ACP Agent](/docs/a13n-harness-ui/agents-and-subagents/#add-an-external-acp-agent), the external runtime runs the review; configure guidance, Skills, and GitHub access for that runtime. Harness trigger rules apply to Harness runs. An editor can also connect in the other direction: [`a13n-harness-ui acp`](/docs/a13n-harness-ui/agent-client-protocol/) exposes Harness UI as the agent side of an ACP session.

## Follow the implementation

[Just-in-time skill injection](/blog/just-in-time-skill-injection/) traces a call that pauses for a Skill review. [MCP and ACP for production agents](/blog/mcp-and-acp-for-production-agents/) traces tool discovery and remote connections, then follows an external agent session. The [Harness MCP documentation](/docs/a13n-harness/mcp/) covers connection setup for embedded Harness agents.

The [integration catalog](/integrations/) lists remote connections, and the [coding agent workbench](/use-cases/coding-agent-workbench/) shows how repository context, approvals, and evidence fit into the same workflow.
