import { USE_CASES_PATH } from "../blog/identity.ts";

export const managedPath = `${USE_CASES_PATH}self-hosted-managed-agents/`;
export const sandboxPath = `${USE_CASES_PATH}computer-use-sandbox-agents/`;
export const codingPath = `${USE_CASES_PATH}coding-agent-workbench/`;

type Link = readonly [href: string, label: string];

export interface UseCase {
  path: string;
  product: string;
  title: string;
  description: string;
  input: string;
  boundary: string;
  artifact: string;
  steps: readonly string[];
  checks: readonly string[];
  recovery: string;
  links: readonly Link[];
}

// The steps, checks and recovery paragraphs are authored HTML; summary fields are plain text.
export const useCases: readonly UseCase[] = [
  {
    path: managedPath,
    product: "a13n Service",
    title: "Run self-hosted managed agents",
    description:
      "Submit a task from your application, follow it from the inbox to a run, and read the saved result after an approval or worker restart.",
    input:
      "A repository and pull request number, submitted by a backend with a workspace API key.",
    boundary:
      "The application owns the request; the Service workspace owns the agent, connections, approvals, and run history.",
    artifact:
      "An inbox entry linked to its consuming run, plus the completed run’s saved review summary.",
    steps: [
      "Choose a workspace agent with a GitHub connection scoped to the repository. Allow the reads the agent needs, and set any operation that requires a human decision to <code>ask</code>.",
      "Submit the task with <code>POST /api/v1/threads</code> and an <code>Idempotency-Key</code>. Store the returned thread ID, session ID, and inbox entry ID with your application request.",
      "Poll the inbox entry. On <code>consumed</code>, follow its <code>assigned_run_id</code>. Stop polling if the entry reaches <code>failed</code> or <code>withdrawn</code>. For live progress, subscribe to the session stream.",
      "If the run seals as <code>waiting</code>, send <code>approvals</code> and <code>calls</code> covering every pending ID to <code>POST /api/v1/runs/{run_id}/resume</code> with a fresh <code>Idempotency-Key</code>. Record and follow the returned successor run ID. Repeat for any later wait.",
      "Read the completed run’s <code>output</code> for the review summary. Read <code>GET /api/v1/runs/{run_id}/items</code> for the display history and tool evidence.",
    ],
    checks: [
      "The inbox entry’s <code>assigned_run_id</code> still identifies the consuming run after a resume. That run remains sealed as <code>waiting</code>; the successor has its own ID.",
      "From a fresh application process, fetch the final status and saved <code>output</code> using the completed run’s ID. Fetch <code>/items</code> separately for the evidence.",
    ],
    recovery:
      "If a worker stops mid-run, read the recorded run and its attempts before submitting anything again. If the inbox assignment returns to <code>pending</code>, keep following that same entry until it reaches a terminal status. If the submission response itself was lost, retry with the same <code>Idempotency-Key</code> and request body.",
    links: [
      [
        "/docs/a13n-service/connect-application/",
        "Submit work from an application",
      ],
      [
        "/docs/a13n-service/stream-and-read-results/",
        "Stream progress and read saved results",
      ],
      ["/docs/a13n-service/tools/", "Configure tools and approval policies"],
      [
        "/blog/self-hosted-ai-agent-platform/",
        "How the self-hosted platform fits together",
      ],
      [
        "/blog/claude-managed-agents-vs-a13n-service/",
        "Compare managed agent deployment boundaries",
      ],
    ],
  },
  {
    path: sandboxPath,
    product: "a13n Service + Envd",
    title: "Run in a sandbox and verify on a desktop",
    description:
      "Run code in an isolated environment, review the exported artifact, and verify it on a separate desktop with an operator in control.",
    input:
      "A repository fixture and a request to build and review a static report.",
    boundary:
      "A sandbox owns code execution and file access. A dedicated desktop target owns the GUI session and its operator-controlled access.",
    artifact:
      "A reviewed report with its digest, desktop observations, and a read-only record check.",
    steps: [
      "Run the build and tests in an isolated execution target. Set its file and network policy for the build inputs, then inspect the report and export only the reviewed artifact. Record its path and digest.",
      'Open that artifact on a separate desktop target. Envd Computer Use requires <code>sandbox.mode = "disabled"</code> and <code>inherit</code> egress. For desktop isolation and outbound restrictions, enforce both on a dedicated outer VM or container. Keep sandboxed code execution on its own target.',
      "Observe the report in Service Console. Use Console’s desktop takeover to check rendering or handle an interaction, return input control, then take a fresh observation before the agent proceeds. Harness UI Live voice is a separate collaboration mode.",
      "Use a read-only MCP query to verify the report’s source record, such as a known PR number and URL. Compare that result with the values in the exported report.",
    ],
    checks: [
      "The exported digest matches the exact artifact opened on the desktop.",
      "A fresh observation after returning input control shows the expected report; the read-only MCP response confirms its source identifier.",
    ],
    recovery:
      "If the GUI has changed during takeover, discard the old screenshot and target coordinates. Return control and re-observe. If the artifact digest differs, export it again from the reviewed build before continuing.",
    links: [
      [
        "/docs/a13n-service/computer-use/",
        "Observe and take over a Service desktop",
      ],
      ["/docs/a13n-service/environments/", "Configure execution targets"],
      ["/docs/a13n-envd/computer-use/", "Read the Envd desktop requirements"],
      [
        "/blog/ai-agent-sandbox-comparison/",
        "Compare agent sandbox boundaries",
      ],
      ["/blog/live-computer-use/", "Explore Harness UI Live computer use"],
    ],
  },
  {
    path: codingPath,
    product: "a13n Harness UI",
    title: "Build a coding agent workbench",
    description:
      "Inspect a local or remote checkout, load project guidance, and review the diff and test results before handing off a change.",
    input:
      "A repository checkout, its working tree status, and a specific change request.",
    boundary:
      "Harness UI serves a trusted individual or small team in a shared instance. Use separate instances for security boundaries between teams; the shared instance is not multi-tenant isolation.",
    artifact:
      "A reviewable diff and the test commands, exit status, and output from the selected checkout.",
    steps: [
      "Select the project and execution target in Harness UI. Check the repository root, branch, and working tree status before acting; preserve existing changes outside the task.",
      "Read the applicable <code>AGENTS.md</code> guidance and the relevant <code>SKILL.md</code> when the task calls for a skill. Inspect the implementation and the tests that cover it.",
      "Review tool requests against the intended checkout, command, and file scope. For tools that require approval, approve the specific operation before it runs. Read remote PR context through the GitHub connection when needed.",
      "Review the resulting diff and run targeted tests on that same execution target. Record what changed, which checks ran, and their outcome for handoff.",
    ],
    checks: [
      "The diff and test output come from the selected repository and branch.",
      "The diff contains only the intended changes, and the test results distinguish passing, failing, and unrun checks.",
    ],
    recovery:
      "If the execution target disconnects mid-command, reconnect and inspect the working tree and observable test state before rerunning. A partial edit or completed command may already be present. Continue from the inspected state and report any test outcome that could not be recovered.",
    links: [
      ["/docs/a13n-harness-ui/setup/", "Set up Harness UI"],
      ["/docs/a13n-harness-ui/running-webui/", "Run the WebUI"],
      [
        "/docs/a13n-harness-ui/agent-client-protocol/",
        "Connect an ACP editor or agent",
      ],
      [
        "/docs/a13n-harness-ui/extensions-and-mcp/",
        "Configure extensions and MCP",
      ],
      ["/blog/what-is-harness-engineering/", "What harness engineering means"],
      [
        "/blog/just-in-time-skill-injection/",
        "How skills load at the point of use",
      ],
      [
        "/blog/mcp-vs-skills-vs-acp/",
        "Choose between MCP, Agent Skills, and ACP",
      ],
      ["/blog/terminal-bench-4-benchmark/", "Terminal-Bench 4 benchmark"],
    ],
  },
];
