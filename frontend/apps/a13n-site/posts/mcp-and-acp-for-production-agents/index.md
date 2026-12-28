---
title: MCP and ACP for production agents
description: Connect a Python MCP server over stdio or Streamable HTTP, trace tool names and OAuth credentials, and host a coding agent with the Agent Client Protocol.
date: '2026-12-18'
authors: [a13n team]
---

A developer asks a coding agent to explain a failed build. The agent needs the build log, the source tree and a way to run a test. You want to change coding agents next month without reissuing the build system’s credentials to every CLI. Where should the integration live?

Put the build lookup behind a **Model Context Protocol (MCP)** server. Let the host connect to the coding agent over the **Agent Client Protocol (ACP)**. The distinction is who decides what to do next. An MCP tool answers a specific request. An ACP agent takes a prompt, chooses its next steps and reports progress to its client. The same process can be an ACP agent and an MCP client.

## Start with one observable tool call

An MCP server can expose tools for operations and resources for data a client can read by URI. A test report at a known URI fits the resource model. Finding the report for a particular commit takes an argument and makes a useful tool. Check which interfaces your client exposes to the model: a host that bridges function tools needs a callable lookup.

Here is a small Python MCP server. The fixture has two builds so you can check that the client sent the right commit, even if both builds are visible to the same user.

```python title="builds.py"
from fastmcp import FastMCP

server = FastMCP("builds")
reports = {"c17": "build 81: passed", "c18": "build 82: test_export failed"}


@server.tool
def search(commit: str) -> str:
    """Find the build report for an exact commit identifier."""
    return reports.get(commit, "No matching build")


if __name__ == "__main__":
    server.run(transport="stdio", show_banner=False)
```

With FastMCP installed, configure the [Harness UI MCP client](/docs/a13n-harness-ui/mcp/) to launch the script. Use absolute paths to the interpreter in that environment and the saved file. The host starts the subprocess and exchanges protocol messages over standard input and output.

```yaml title="mcp/builds.yaml"
schema_version: "2"
kind: mcp_server
id: mcp-builds
name: Build reports
transport:
  command: /absolute/path/to/python
  arguments: [/absolute/path/to/builds.py]
expose_roots: false
tools: [search]
```

Select `mcp-builds` in the conversation settings. Ask for the build for `c18`, then inspect the tool call and its result. The useful test is that `c18` went in and `build 82: test_export failed` came back. Ask for an unknown commit as well. A model that substitutes the latest build for a missing one can give a plausible diagnosis of the wrong code.

## Follow the name from discovery to dispatch

Now connect an issue tracker. Both servers publish `search`. At discovery time the client can list each server’s tools with `tools/list`. The host has to turn two identical names into unambiguous choices and route `tools/call` back to the right server.

For the example above, Harness UI uses these names at different points:

| Where you configure the tool  | Name                    | What it selects                           |
| ----------------------------- | ----------------------- | ----------------------------------------- |
| Server `tools`                | `search`                | The original name on the build server     |
| Agent `tools`, default prefix | `builds_search`         | The name presented to the model           |
| Tool permission rule          | `mcp/mcp-builds/search` | The server and operation being authorized |

A custom `tool_prefix` changes the model-facing name. A Tool Search group named `builds` replaces the automatic prefix; the Agent allowlist then uses `builds__search`. When a tool disappears after regrouping, compare the server list, the Agent allowlist and the permission rule in that order. A prefix resolves ambiguity. Permissions decide whether a call may proceed.

## Move the connection to Streamable HTTP

When several hosts need the same build index, run the lookup behind a remote Streamable HTTP MCP endpoint. The server operator now owns the process and its access to build data. The host owns the client connection. In an application embedding [Harness](/docs/a13n-harness/), the following Python declaration selects `search` on an existing endpoint:

```python
from a13n_harness import AgentSpec

spec = AgentSpec.from_dict({
    "capabilities": [{
        "MCP": {
            "id": "builds",
            "url": "https://builds.example.com/mcp",
            "local": True,
            "native": False,
            "allowed_tools": ["search"],
        }
    }]
})
```

Here `local` describes **who makes the call**. Harness runs the client locally and sends the request to a remote server. If identity varies by run, [ContextualMCP](/docs/a13n-harness/mcp/) can derive headers from the active context. Reuse an open client only across runs with the same identity and headers. Test two accounts against a build that only one can read, in both request orders. That catches a client cache keyed solely by URL.

### Keep the two directions of Service MCP separate

For an agent running in [Service](/docs/a13n-service/), register the build server as an [outbound connection](/docs/a13n-service/tools/). Choose an OAuth authorization code flow for browser consent or client credentials for machine access, as supported by the server. Service encrypts connection credentials and tokens. Use `mcp_headers` for non-secret metadata attached to the thread. Attach the connection through `connection_tools`, set permissions, and enable `tool_search` if the agent should load schemas on demand.

In the opposite direction, an operator’s MCP client can query [Service itself](/docs/a13n-service/mcp/) at `/api/v1/mcp/` with a workspace API key. That key authorizes operations on Service. The OAuth grant on the build connection authorizes access to the build system. Rotating the workspace key won’t fix an expired build grant.

## Let the coding agent own the investigation

In [Harness UI](/docs/a13n-harness-ui/), add an [external ACP Agent](/docs/a13n-harness-ui/agents-and-subagents/). Harness UI acts as the client: it opens a session, sends the prompt and displays updates. The external runtime can decide to compare `c17` with `c18`, inspect the diff and narrow the test command. If an editor launches `a13n-harness-ui acp`, [the roles reverse](/docs/a13n-harness-ui/agent-client-protocol/): the editor is the client and Harness UI serves the agent.

The two protocols meet at the `harness-host` MCP bridge. During session setup the external agent can discover the tools the host has prepared. A call through the bridge needs an active prompt. The host checks the tool against the current run and handles any required approval before execution. A catalog cached during setup can therefore contain a name that the next run cannot call.

There is a second path to account for. A locally launched ACP executable runs on the Full Control host and inherits its environment apart from the private bridge variables. A CLI with its own shell or credentials can act outside the bridge. Run trusted executables there, keep build secrets out of the inherited environment, and review [where commands actually run](/blog/where-agents-run-their-commands/) before granting access.

## Test the boundary by changing one side

Keep the build server fixed and switch coding agents. Ask both to diagnose `c18`. Compare the commit argument, caller identity and returned build ID; the agents may choose different test sequences. Then keep the agent fixed and withdraw access to the build. Verify that the next lookup fails under that identity and that the agent reports the missing evidence. Those two tests tell you which parts of the investigation you can change independently.

[Choosing between MCP, Agent Skills, and ACP](/blog/mcp-vs-skills-vs-acp/) puts those two protocol boundaries alongside the runbook in `SKILL.md`.
