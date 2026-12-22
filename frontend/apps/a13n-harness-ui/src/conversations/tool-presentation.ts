import type { ContentPart } from "@ag-ui/core";
import { readContentParts } from "a13n-ui";
import { toolExecutionReceipt, type ToolProgress } from "a13n-ui/display";
import type { Schema } from "../transport/client";
import { ProcessObservations } from "./process-observations";
import { quietCompletionParts } from "./control-markers";

import type { DisplayContentTarget, DisplayPart } from "./display-projection";
import { readCodeAct, type CodeActExecutionView } from "./codeact";

export type AppliedEdit = { file_path: string; before: string; after: string };
export type ToolView = {
  live?: boolean;
  progress?: ToolProgress;
  codeact?: CodeActExecutionView;
  durationMs?: number;
  id: string;
  toolCallId?: string;
  subagentRunId?: string;
  name: string;
  input?: unknown;
  result?: unknown;
  resultParts?: ContentPart[];
  inputComplete?: boolean;
  inputOmitted?: boolean;
  contentTargets?: DisplayContentTarget[];
  resultOmitted?: boolean;
  outcome?: Schema<"TranscriptPart">["outcome"];
  failure?: string;
  failureFromResult?: boolean;
  generatedFailure?: boolean;
  retry?: boolean;
  stopped?: boolean;
  edit?: AppliedEdit;
  images?: Schema<"ToolImageView">[];
  imageUnavailable?: boolean;
  editOmitted?: boolean;
  editPath?: string;
  provider?: string;
  shellCommand?: string;
  acp?: Record<string, unknown>;
};
export function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
export function acpContent(acp?: Record<string, unknown>) {
  return Array.isArray(acp?.content) ? acp.content.filter(record) : [];
}

export function acpDiffs(acp?: Record<string, unknown>) {
  return acpContent(acp).flatMap((diff) =>
    diff.type === "diff" &&
    typeof diff.path === "string" &&
    typeof diff.newText === "string"
      ? [
          {
            file_path: diff.path,
            before: typeof diff.oldText === "string" ? diff.oldText : "",
            after: diff.newText,
            newFile: diff.oldText === null,
          },
        ]
      : [],
  );
}

export function acpEdit(
  acp?: Record<string, unknown>,
  name?: string,
  input?: unknown,
): AppliedEdit | undefined {
  const [diff] = acpDiffs(acp);
  if (diff) return diff;
  if (acp?.status !== "completed") return;
  const args = parsed(input);
  if (!record(args) || typeof args.Path !== "string") return;
  if (
    name === "edit_file" &&
    typeof args.Target === "string" &&
    typeof args.Replacement === "string"
  )
    return {
      file_path: args.Path,
      before: args.Target,
      after: args.Replacement,
    };
  if (name === "write_file" && typeof args.Content === "string")
    return { file_path: args.Path, before: "", after: args.Content };
}

export function acpLocations(acp?: Record<string, unknown>) {
  return Array.isArray(acp?.locations)
    ? acp.locations.flatMap((location) =>
        record(location) && typeof location.path === "string"
          ? [
              {
                path: location.path,
                line:
                  typeof location.line === "number" &&
                  Number.isSafeInteger(location.line) &&
                  location.line > 0
                    ? location.line
                    : undefined,
              },
            ]
          : [],
      )
    : [];
}

export function acpPaths(acp?: Record<string, unknown>): string[] {
  return [...new Set(acpLocations(acp).map(({ path }) => path))];
}

export function parsed(value: unknown): unknown {
  if (typeof value !== "string") return value;
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}
export function sourceText(value: unknown): string {
  return typeof value === "string"
    ? value
    : (JSON.stringify(value, null, 2) ?? "");
}
const text = (value: unknown) => (typeof value === "string" ? value : "");

const executionTools = new Set([
  "tool_execution_info",
  "tool_execution_result",
  "tool_execution_wait",
  "tool_execution_cancel",
]);

/** These are observations at return, never a live execution subscription. */
function executionPhase(
  name: string,
  output: unknown,
  resultOmitted?: boolean,
): string | undefined {
  if (name === "tool_execution_info") {
    const count =
      record(output) && typeof output.executions_listed === "number"
        ? output.executions_listed
        : !resultOmitted && Array.isArray(output)
          ? output.length
          : undefined;
    if (count !== undefined)
      return `${count} execution${count === 1 ? "" : "s"} listed`;
  }
  if (!record(output)) return;
  if (output.status === "unavailable") return "Unavailable";
  if (
    typeof output.execution_id !== "string" ||
    typeof output.tool_name !== "string" ||
    typeof output.run_id !== "string"
  )
    return;
  const status = text(output.status);
  if (
    !["queued", "running", "succeeded", "failed", "cancelled", "lost"].includes(
      status,
    )
  )
    return;
  if (
    name === "tool_execution_cancel" &&
    ["queued", "running"].includes(status)
  )
    return "Cancellation requested";
  return `${status[0].toUpperCase()}${status.slice(1)} at last check`;
}

// Translate only labels produced by the presentation layer, never tool names or payloads.
export function toolLabel(
  info: ReturnType<typeof describeTool>,
  t: (key: string, options?: Record<string, unknown>) => string,
) {
  return info.generatedLabel ? t(info.label) : info.label;
}

export function toolSummary(
  info: ReturnType<typeof describeTool>,
  t: (key: string) => string,
) {
  return info.generatedSummary ? t(info.summary) : info.summary;
}

function commandPreview(source: string) {
  const command = source.trim();
  const end = command.search(/[\r\n]/);
  return end < 0 ? command : `${command.slice(0, end).trimEnd()} …`;
}

export function describeTool(tool: ToolView) {
  const input = parsed(tool.input);
  const args = record(input) ? input : {};
  const output = parsed(tool.result);
  const result = record(output) ? output : {};
  const executionReceipt = toolExecutionReceipt(output);
  const path =
    tool.edit?.file_path ||
    tool.editPath ||
    text(result.file_path) ||
    text(args.file_path) ||
    (tool.acp
      ? acpPaths(tool.acp)[0] ||
        text(args.Path) ||
        text(args.filePath) ||
        text(args.path)
      : tool.name === "view"
        ? text(args.path)
        : "");
  const shell =
    (tool.acp && ["run_command", "manage_task"].includes(tool.name)) ||
    tool.acp?.kind === "execute" ||
    tool.name.startsWith("shell_") ||
    (!!tool.shellCommand &&
      ["tool_execution_result", "tool_execution_wait"].includes(tool.name));
  const command = shell
    ? text(args.CommandLine) || text(args.command) || tool.shellCommand || ""
    : "";
  const status = record(result.status) ? result.status : {};
  const exitCode =
    typeof status.exit_code === "number"
      ? status.exit_code
      : typeof result.exit_code === "number"
        ? result.exit_code
        : undefined;
  const error = record(result.error) ? result.error : {};
  const failed =
    tool.acp?.status === "failed" ||
    tool.outcome === "failed" ||
    tool.outcome === "denied" ||
    !!tool.failure ||
    result.ok === false ||
    // OpenAI native search returns its own status with the default success outcome.
    (tool.provider === "openai" &&
      tool.name === "web_search" &&
      result.status === "failed") ||
    (shell &&
      ((exitCode !== undefined && exitCode !== 0) ||
        ["failed", "signaled", "timed_out", "cancelled"].includes(
          text(status.phase),
        )));
  const hasResult =
    tool.result !== undefined ||
    tool.resultParts !== undefined ||
    tool.resultOmitted;
  let phase =
    tool.outcome === "skipped"
      ? "Skipped"
      : tool.retry || tool.outcome === "retried"
        ? "Retry requested"
        : tool.outcome === "interrupted"
          ? "Interrupted"
          : failed
            ? tool.outcome === "denied"
              ? "Denied"
              : "Failed"
            : hasResult
              ? "Result received"
              : tool.stopped
                ? "No result recorded"
                : tool.inputComplete
                  ? "Awaiting result"
                  : "Receiving input";
  const pending = phase === "Receiving input" || phase === "Awaiting result";
  let label = tool.name || "Tool";
  let generatedLabel = true;
  let summary = path;
  let generatedSummary = false;
  let kind:
    "file" | "edit" | "shell" | "search" | "web" | "thread" | "code" | "tool" =
    "tool";
  switch (tool.name) {
    case "computer_observe":
      label = "Observe desktop";
      summary = text(result.target_id) || text(args.alias);
      break;
    case "computer_zoom":
      label = "Inspect desktop region";
      summary = text(args.observation_id);
      break;
    case "computer_describe":
      label = "Inspect desktop";
      summary = text(args.alias);
      break;
    case "computer_click":
    case "computer_move":
    case "computer_drag":
    case "computer_scroll":
    case "computer_type_text":
    case "computer_press_keys":
      label = `Desktop - ${tool.name.slice(9).replaceAll("_", " ")}`;
      summary = text(args.observation_id) || text(args.alias);
      break;
    case "view":
      label = "Read";
      kind = "file";
      break;
    case "write":
      label = args.mode === "a" ? "Append" : "Write";
      kind = "edit";
      break;
    case "edit":
    case "multi_edit":
      label = "Edit";
      kind = "edit";
      break;
    case "ls":
      label = "List";
      kind = "search";
      summary = text(args.path) || ".";
      break;
    case "glob":
      label = "Find files";
      kind = "search";
      summary = text(args.pattern);
      break;
    case "grep":
      label = "Search";
      kind = "search";
      summary = text(args.pattern);
      break;
    case "tool_execution_info":
      label = text(args.execution_id)
        ? "Inspect tool execution"
        : "List tool executions";
      summary = text(args.execution_id);
      break;
    case "tool_execution_result":
      label = "Retrieve tool result";
      summary = text(args.execution_id);
      break;
    case "tool_execution_wait":
      label = "Wait for tool execution";
      summary = text(args.execution_id);
      break;
    case "tool_execution_cancel":
      label = "Cancel tool execution";
      summary = text(args.execution_id);
      break;
    case "shell_exec":
      label = "Run";
      kind = "shell";
      summary = text(args.command);
      break;
    case "shell_wait":
      label = "Read process output";
      kind = "shell";
      summary = text(args.process_id);
      break;
    case "shell_info":
      label =
        record(input) && !text(args.process_id)
          ? "List processes"
          : "Inspect process";
      kind = "shell";
      summary = text(args.process_id) || text(args.alias);
      break;
    case "shell_input":
      label = "Send process input";
      kind = "shell";
      summary = text(args.process_id);
      break;
    case "shell_signal":
      label = "Signal process";
      kind = "shell";
      summary = [text(args.signal), text(args.process_id)]
        .filter(Boolean)
        .join(" - ");
      break;
    case "web_search":
    case "websearch":
    case "search":
    case "search_query":
      label =
        args.type === "open_page"
          ? "Read webpage"
          : args.type === "find_in_page"
            ? "Find on webpage"
            : "Search the web";
      kind = "web";
      summary =
        text(args.query) || text(args.q) || text(args.prompt) || text(args.url);
      break;
    case "fetch":
    case "scrape":
    case "crawl":
      label = "Read webpage";
      kind = "web";
      summary = text(args.url);
      break;
    case "download":
      label = "Download";
      kind = "web";
      summary = Array.isArray(args.urls)
        ? args.urls
            .filter((url): url is string => typeof url === "string")
            .join(", ")
        : text(args.url);
      break;
    case "list_threads":
      label = "Find chats";
      kind = "thread";
      summary = text(args.query) || text(args.project_id) || "All projects";
      generatedSummary = !text(args.query) && !text(args.project_id);
      break;
    case "get_thread":
      label = "Inspect chat";
      kind = "thread";
      summary = text(args.thread_id) || "Current chat";
      generatedSummary = !text(args.thread_id);
      break;
    case "list_projects":
    case "list_agents":
    case "list_models":
      label = `Find ${tool.name.slice(5)}`;
      kind = "search";
      summary = text(args.query) || "Configured resources";
      generatedSummary = !text(args.query);
      break;
    case "get_project":
      label = "Inspect project";
      kind = "search";
      summary = text(args.project_id);
      break;
    case "create_worker":
    case "create_thread":
      label = tool.name === "create_worker" ? "Start worker" : "Start chat";
      kind = "thread";
      summary = text(args.title) || text(args.prompt);
      break;
    case "run_thread":
      label = "Continue chat";
      kind = "thread";
      summary = text(args.prompt);
      break;
    case "steer_thread":
      label = "Send instruction";
      kind = "thread";
      summary = text(args.message);
      break;
    case "send_thread_message":
      label = "Message chat";
      kind = "thread";
      summary = text(args.message);
      break;
    case "run_program":
      label = "Run program";
      kind = "code";
      summary = text(args.path);
      break;
    case "run_code":
      label = "Run code";
      kind = "code";
      break;
    case "task_create":
      label = "Create task";
      summary = text(args.subject);
      break;
    case "task_update":
      label = "Update task";
      summary = [text(args.task_id), text(args.status).replaceAll("_", " ")]
        .filter(Boolean)
        .join(" - ");
      break;
    case "task_get":
    case "task_list":
      label = tool.name === "task_get" ? "Inspect task" : "List tasks";
      summary = text(args.task_id);
      break;
    case "note_write":
    case "note_delete":
    case "note_get":
      label =
        tool.name === "note_write"
          ? "Update note"
          : tool.name === "note_delete"
            ? "Delete note"
            : "Read notes";
      summary = text(args.key);
      break;
    case "spawn_subagent":
      label = "Start subagent";
      summary = text(args.name);
      break;
    case "delegate":
      label = "Delegate";
      summary = text(args.subagent_name);
      break;
    case "subagent_info":
    case "wait_subagent":
    case "steer_subagent":
    case "cancel_subagent":
    case "resume_subagent":
      label = {
        subagent_info: "Inspect subagent",
        wait_subagent: "Wait for subagents",
        steer_subagent: "Guide subagent",
        cancel_subagent: "Stop subagent",
        resume_subagent: "Resume subagent",
      }[tool.name];
      summary = text(args.execution_id);
      break;
    case "call":
      generatedLabel = false;
      if (
        typeof args.group === "string" &&
        typeof args.tool === "string" &&
        record(args.arguments)
      ) {
        summary = `${args.group} / ${args.tool}`;
      }
      break;
    default:
      generatedLabel = !tool.name;
      if (tool.name.startsWith("browser_")) {
        label = tool.name.slice("browser_".length).replaceAll("_", " ");
        label = `Browser · ${label}`;
        summary = text(args.url) || text(args.text) || text(args.name);
        kind = "web";
      }
  }

  if (tool.acp) {
    switch (tool.name) {
      case "read_file": {
        generatedLabel = true;
        label = "Read";
        kind = "file";
        const start = args.StartLine;
        const end = args.EndLine;
        if (path && typeof start === "number" && start > 0)
          summary = `${path}:${start}${typeof end === "number" && end > start ? `–${end}` : ""}`;
        break;
      }
      case "edit_file":
      case "write_file":
        generatedLabel = true;
        label = tool.name === "edit_file" ? "Edit" : "Write";
        kind = "edit";
        break;
      case "run_command":
        generatedLabel = true;
        label = command ? "Run" : "Run command";
        kind = "shell";
        break;
      case "manage_task": {
        generatedLabel = true;
        const action = text(args.Action).toLowerCase();
        label =
          action === "list"
            ? "List tasks"
            : action === "kill"
              ? "Stop task"
              : action === "send_input"
                ? "Send task input"
                : "Task status";
        summary = text(args.TaskId);
        kind = "shell";
        break;
      }
      case "search_web":
        generatedLabel = true;
        label = "Search the web";
        kind = "web";
        summary = [text(args.query), text(args.domain)]
          .filter(Boolean)
          .join(" · ");
        break;
      case "update_steps":
      case "update_focus": {
        generatedLabel = true;
        label = tool.name === "update_steps" ? "Update steps" : "Update focus";
        const steps = args.Steps ?? args.steps;
        const focus = args.Focus ?? args.focus;
        summary =
          text(focus) ||
          text(steps) ||
          (Array.isArray(steps)
            ? steps
                .map((item) =>
                  record(item)
                    ? text(
                        item.title ??
                          item.Step ??
                          item.Description ??
                          item.description ??
                          item.content,
                      )
                    : text(item),
                )
                .filter(Boolean)
                .join(" · ")
            : "");
        break;
      }
      case "invoke_subagent":
      case "define_subagent":
      case "manage_subagents":
      case "send_message":
        generatedLabel = true;
        label = {
          invoke_subagent: "Start subagent",
          define_subagent: "Define subagent",
          manage_subagents: "Manage subagents",
          send_message: "Message subagent",
        }[tool.name];
        summary = [text(args.Role), text(args.TypeName), text(args.Recipient)]
          .filter(Boolean)
          .join(" · ");
        break;
    }
  }

  if (command) {
    const preview = commandPreview(command);
    summary =
      tool.name === "shell_signal" && text(args.signal)
        ? `${text(args.signal)} · ${preview}`
        : preview;
  }
  // An unfinished or omitted argument object cannot establish default targets.
  if (!record(input) && !hasResult && !tool.edit && !tool.editOmitted)
    summary = "";
  if (tool.edit || tool.editOmitted) {
    label = "Edit";
    generatedLabel = true;
    kind = "edit";
  }
  if (tool.acp) {
    if (kind === "tool" && !generatedLabel)
      switch (tool.acp.kind) {
        case "read":
          kind = "file";
          break;
        case "edit":
        case "delete":
        case "move":
          kind = "edit";
          break;
        case "search":
          kind = "search";
          break;
        case "execute":
          kind = "shell";
          break;
        case "fetch":
          kind = "web";
          break;
        case "think":
          kind = "code";
          break;
      }
    const title = text(tool.acp.title);
    if (
      !generatedLabel &&
      title &&
      !/^Run (?:mcp__harness-host__|mcp_harness-host_|harness-host[/.])/.test(
        title,
      )
    ) {
      label = title;
      generatedLabel = false;
    }
    summary = summary || text(args.toolSummary) || path;
    if (
      kind === "shell" &&
      command &&
      !generatedLabel &&
      (label.trim() === command.trim() ||
        label.trim() === summary ||
        /[\r\n]/.test(label))
    ) {
      label = "Run";
      generatedLabel = true;
    }
    if (!command && label === summary) summary = "";
  }
  if (
    hasResult &&
    !tool.retry &&
    !tool.failure &&
    !["failed", "denied", "interrupted", "retried", "skipped"].includes(
      tool.outcome ?? "",
    )
  ) {
    if (executionReceipt) phase = "Moved to background";
    else if (result.accepted === false) phase = "Not accepted";
    else if (
      !failed &&
      record(result.receipt) &&
      ["create_thread", "create_worker", "run_thread"].includes(tool.name)
    )
      phase = "Run accepted";
    else if (
      !failed &&
      result.ok === true &&
      ["run", "steer"].includes(text(result.mode)) &&
      tool.name === "send_thread_message"
    )
      phase =
        result.mode === "run"
          ? "Message accepted - new turn"
          : "Message accepted - instruction";
    else if (
      !failed &&
      tool.name === "steer_thread" &&
      result.accepted === true
    )
      phase = "Instruction accepted";
  }
  if (executionTools.has(tool.name)) {
    if (phase === "Awaiting result" && tool.name === "tool_execution_wait")
      phase = "Waiting";
    else if (phase === "Result received")
      phase = executionPhase(tool.name, output, tool.resultOmitted) ?? phase;
  }
  if (
    shell &&
    phase === "Result received" &&
    typeof status.phase === "string" &&
    status.phase &&
    (status.phase === "running" ||
      !["shell_exec", "shell_start"].includes(tool.name))
  )
    phase = `${status.phase[0].toUpperCase()}${status.phase.slice(1).replaceAll("_", " ")} at last check`;
  if (
    !summary &&
    tool.name === "run_code" &&
    tool.codeact?.status === "running"
  )
    summary =
      tool.codeact.calls.findLast((call) => call.outcome === "running")?.tool ??
      "";
  const detail = record(result.thread) ? result.thread : {};
  const thread = record(detail.thread) ? detail.thread : detail;
  const receipt = record(result.receipt) ? result.receipt : {};
  const threadId =
    kind === "thread" && tool.name !== "list_threads"
      ? text(result.thread_id) ||
        text(thread.thread_id) ||
        text(receipt.thread_id) ||
        text(args.thread_id)
      : "";
  const threadTitle =
    text(thread.title) ||
    (["create_thread", "create_worker"].includes(tool.name)
      ? text(args.title)
      : "");
  const errorText = tool.failure || text(error.message) || text(error.code);
  const stdout = record(result.stdout) ? result.stdout : {};
  const stderr = record(result.stderr) ? result.stderr : {};
  const outputIncomplete = [stdout, stderr].some(
    (stream) =>
      stream.content_complete === false ||
      stream.coverage === "partial" ||
      (typeof stream.omitted_before_bytes === "number" &&
        stream.omitted_before_bytes > 0),
  );
  return {
    args,
    result,
    path,
    label,
    generatedLabel,
    showPhase: !pending && phase !== "Result received",
    running: !!tool.live && pending,
    generatedSummary,
    summary,
    kind,
    phase,
    failed,
    errorText,
    outputIncomplete,
    threadId,
    threadTitle,
    executionReceipt,
    shell,
    command,
    exitCode,
  };
}

export function questionReceipt(tool: ToolView) {
  if (tool.name !== "ask_user_question" || tool.resultOmitted) return;
  const info = describeTool(tool);
  if (info.phase !== "Result received") return;
  const { answers, response } = info.result;
  if (!record(answers)) return;
  const questions = Array.isArray(info.args.questions)
    ? info.args.questions.filter(record)
    : [];
  const items: {
    title: string;
    question: string;
    generatedTitle?: boolean;
    values: { label: string; description?: string }[];
  }[] = [];
  for (const [question, answer] of Object.entries(answers)) {
    const values = typeof answer === "string" ? [answer] : answer;
    if (
      !Array.isArray(values) ||
      !values.length ||
      !values.every(
        (value): value is string => typeof value === "string" && !!value.trim(),
      )
    )
      return;
    const original = questions.find((item) => item.question === question);
    const options = Array.isArray(original?.options)
      ? original.options.filter(record)
      : [];
    items.push({
      title: text(original?.header) || question,
      question,
      values: values.map((label) => ({
        label,
        description: text(
          options.find((option) => option.label === label)?.description,
        ),
      })),
    });
  }
  const order = (question: string) => {
    const index = questions.findIndex((item) => item.question === question);
    return index < 0 ? questions.length : index;
  };
  items.sort((left, right) => order(left.question) - order(right.question));
  if (typeof response === "string" && response.trim())
    items.push({
      title: "Response",
      generatedTitle: true,
      question: "",
      values: [{ label: response }],
    });
  if (!items.length) return;
  return { items, questions };
}

/** Pair only loaded, visible calls with their following result; page-edge results remain visible. */
function acpOnlyTarget(part: DisplayPart) {
  return (
    part.contentTargets?.length === 1 && part.contentTargets[0].field === "acp"
  );
}

export function savedTools(entries: Schema<"TranscriptEntry">[]) {
  type Part = DisplayPart;
  const views = new Map<Part, ToolView | null>();
  const pending = new Map<string, Part>();
  const identity = (part: Part) =>
    JSON.stringify([
      part.metadata?.["a13n.acp.scope"] ?? null,
      part.provider ?? "function",
      part.tool_call_id,
    ]);
  for (const entry of entries) {
    const callsInItem = new Map<string, Part>();
    for (const [index, part] of entry.parts.entries()) {
      if (part.metadata?.display === false) continue;
      if (part.kind === "tool_call") {
        views.set(part, {
          id: part.display_id ?? `${entry.position}:${index}`,
          toolCallId: part.tool_call_id ?? undefined,
          name: part.tool_name || "Tool",
          input: part.value ?? part.text ?? undefined,
          provider: part.provider ?? undefined,
          acp: record(part.metadata?.acp) ? part.metadata.acp : undefined,
          inputOmitted: part.value_omitted && !acpOnlyTarget(part),
          contentTargets: (part as DisplayPart).contentTargets,
          codeact:
            (part as DisplayPart).codeact ??
            readCodeAct(part.metadata?.codeact),
          inputComplete: true,
          stopped: true,
        });
        if (part.display_id) callsInItem.set(part.display_id, part);
        if (part.tool_call_id) pending.set(identity(part), part);
      } else if (
        part.kind === "tool_result" ||
        (part.kind === "retry" && part.tool_call_id)
      ) {
        const localCall = part.display_id
          ? callsInItem.get(part.display_id)
          : undefined;
        const call =
          localCall ??
          (part.tool_call_id ? pending.get(identity(part)) : undefined);
        const view = call ? views.get(call) : undefined;
        const retry = part.kind === "retry";
        const retryFailure =
          retry &&
          (part.text || (typeof part.value === "string" ? part.value : ""));
        const completed: ToolView = {
          ...(view || {
            id: part.display_id ?? `${entry.position}:${index}`,
            name: part.tool_name || "Tool",
          }),
          toolCallId: part.tool_call_id ?? undefined,
          result: retry ? retryFailure || undefined : part.value,
          resultParts: part.content_parts?.length
            ? readContentParts(part.content_parts)
            : undefined,
          resultOmitted: part.value_omitted && !acpOnlyTarget(part),
          contentTargets: [
            ...(view?.contentTargets ?? []),
            ...((part as DisplayPart).contentTargets ?? []),
          ],
          outcome: part.outcome ?? undefined,
          durationMs: part.duration_ms ?? undefined,
          codeact:
            (part as DisplayPart).codeact ??
            readCodeAct(part.metadata?.codeact) ??
            view?.codeact,
          provider: part.provider ?? view?.provider,
          acp: record(part.metadata?.acp) ? part.metadata.acp : view?.acp,
          edit:
            part.applied_edit?.before != null &&
            part.applied_edit?.after != null
              ? {
                  file_path: part.applied_edit.file_path,
                  before: part.applied_edit.before,
                  after: part.applied_edit.after,
                }
              : acpEdit(
                  record(part.metadata?.acp) ? part.metadata.acp : view?.acp,
                  view?.name,
                  view?.input,
                ),
          images: part.tool_images,
          imageUnavailable: part.tool_image_unavailable,
          editOmitted: part.applied_edit?.omitted,
          editPath: part.applied_edit?.file_path,
          retry,
          ...(retry
            ? {
                failure: retryFailure || "Tool input validation failed.",
                failureFromResult: !part.text,
                generatedFailure: !retryFailure,
              }
            : {}),
          inputComplete: true,
          stopped: true,
        };
        if (call && view) {
          views.set(call, completed);
          views.set(part, null);
          if (call.display_id) callsInItem.delete(call.display_id);
          if (call.tool_call_id) pending.delete(identity(call));
        } else views.set(part, completed);
      }
    }
  }
  // Saved history has no Run scope for native process handles. Only correlate
  // Host execution IDs backed by a visible receipt, never process-* handles.
  const processes = new ProcessObservations();
  for (const [part, tool] of views) {
    if (!tool || tool.provider) continue;
    const receipt = toolExecutionReceipt(parsed(tool.result));
    if (receipt?.tool_name === "shell_exec")
      processes.result("saved", tool.name, tool.input, tool.result);
    const shellCommand = processes.command("saved", tool.name, tool.input);
    if (shellCommand) views.set(part, { ...tool, shellCommand });
  }
  return views;
}

/** Only offer a same-spelling Host lookup; never rebase an Environment path. */
export function hostLookupPath(path: string): string | undefined {
  if (!path || /[\0\r\n]/.test(path) || /^\/environment(?:\/|$)/.test(path))
    return;
  if (
    path.startsWith("/") ||
    /^[A-Za-z]:[\\/]/.test(path) ||
    /^\\\\[^\\]+\\[^\\]+/.test(path)
  )
    return path;
}

export const MAX_ACTIVITY_TOOLS = 16;
export type ActivityKind =
  "explore" | "shell" | "web" | "edit" | "work" | "subagents" | "executions";
function namedActivity(tool: ToolView): ActivityKind | undefined {
  if (executionTools.has(tool.name)) return "executions";
  if (
    [
      "task_create",
      "task_update",
      "task_get",
      "task_list",
      "note_write",
      "note_delete",
      "note_get",
    ].includes(tool.name) ||
    (tool.acp && ["update_steps", "update_focus"].includes(tool.name))
  )
    return "work";
  if (
    [
      "delegate",
      "subagent_info",
      "wait_subagent",
      "steer_subagent",
      "cancel_subagent",
      "resume_subagent",
    ].includes(tool.name) ||
    (tool.acp &&
      [
        "invoke_subagent",
        "define_subagent",
        "manage_subagents",
        "send_message",
      ].includes(tool.name))
  )
    return "subagents";
}

// Progress and skipped steps can bypass grouping without changing their identity.
export function stepKind(
  tool: ToolView,
  info: ReturnType<typeof describeTool>,
) {
  if (tool.name === "spawn_subagent") return "subagents";
  const activity = namedActivity(tool);
  if (activity === "executions" && info.shell) return "shell";
  return activity ?? info.kind;
}

export function activityKind(tool: ToolView): ActivityKind | undefined {
  if (tool.outcome === "skipped") return undefined;
  const activity = namedActivity(tool);
  if (activity) return activity;
  const kind = describeTool(tool).kind;
  if (kind === "edit" || kind === "shell" || kind === "web") return kind;
  if (kind === "file" || kind === "search") return "explore";
}

/** Group adjacent operations only; messages and other visible content remain boundaries. */
export function savedToolGroups(entries: Schema<"TranscriptEntry">[]) {
  const views = savedTools(entries);
  const quietParts = quietCompletionParts(entries);
  const groups = new Map<Schema<"TranscriptPart">, ToolView[] | null>();
  let current: ToolView[] | undefined;
  let kind: ActivityKind | undefined;
  for (const entry of entries) {
    for (const part of entry.parts) {
      if (part.metadata?.display === false || quietParts.has(part)) continue;
      const tool = views.get(part);
      if (tool === null) {
        groups.set(part, null);
        continue;
      }
      const nextKind = tool && activityKind(tool);
      if (
        tool &&
        current &&
        current.length < MAX_ACTIVITY_TOOLS &&
        nextKind &&
        nextKind === kind
      ) {
        current.push(tool);
        groups.set(part, null);
      } else {
        current = tool ? [tool] : undefined;
        kind = nextKind;
        if (current) groups.set(part, current);
      }
    }
  }
  return groups;
}

/** Summarize the latest observation per handle without rewriting earlier receipts. */
function shellGroupStatus(
  tools: ToolView[],
  infos: ReturnType<typeof describeTool>[],
) {
  const latest = new Map<string, string>();
  tools.forEach((tool, index) => {
    const info = infos[index];
    const status = record(info.result.status) ? info.result.status : {};
    if (!info.executionReceipt && !text(status.phase)) return;
    const reference =
      text(info.result.execution_id) ||
      text(info.args.process_id) ||
      text(info.args.execution_id) ||
      text(info.result.process_id);
    const key = reference
      ? JSON.stringify([tool.subagentRunId ?? "", reference])
      : `unlinked:${index}`;
    latest.set(key, info.phase);
  });
  const phases = [...latest.values()];
  if (phases.includes("Moved to background")) return "Moved to background";
  if (phases.includes("Running at last check")) return "Running at last check";
  return "";
}

export function activitySummary(tools: ToolView[]) {
  const infos = tools.map(describeTool);
  const kind = activityKind(tools[0]);
  const shellStatus = kind === "shell" ? shellGroupStatus(tools, infos) : "";
  const count = (n: number, noun: string) =>
    `${n} ${noun}${n === 1 ? "" : "s"}`;
  const files = new Set(
    tools
      .flatMap((tool, index) => [
        infos[index].path,
        ...acpDiffs(tool.acp).map((diff) => diff.file_path),
      ])
      .filter(Boolean),
  ).size;
  const pending = tools.some(
    (tool) =>
      tool.result === undefined &&
      tool.resultParts === undefined &&
      !tool.resultOmitted &&
      !tool.stopped &&
      !tool.failure &&
      !tool.retry,
  );
  const issues = infos.filter(
    (info) =>
      info.failed ||
      [
        "Interrupted",
        "Retry requested",
        "No result recorded",
        "Not accepted",
        "Unavailable",
        "Failed at last check",
        "Lost at last check",
      ].includes(info.phase),
  );
  let title: string;
  if (kind === "executions")
    title = `Tool calls - ${count(tools.length, "operation")}`;
  else if (kind === "work" || kind === "subagents")
    title = `${kind === "work" ? "Tasks & notes" : "Subagents"} - ${count(tools.length, "operation")}`;
  else if (kind === "edit")
    title = `File changes - ${files ? count(files, "file") : count(tools.length, "operation")}`;
  else if (kind === "shell") {
    const commands = tools.filter(
      (tool) =>
        tool.name === "shell_exec" ||
        (tool.acp &&
          (tool.name === "run_command" ||
            (tool.acp.kind === "execute" && tool.name !== "manage_task"))),
    ).length;
    title = `${pending ? "Running" : "Ran"} ${commands ? count(commands, "command") : count(tools.length, "process operation")}`;
    if (!pending && (issues.length || shellStatus))
      title = `Shell - ${count(tools.length, "operation")}`;
  } else if (kind === "web")
    title = `${pending ? "Browsing" : "Browsed"} the web - ${count(tools.length, "action")}`;
  else {
    const reads = tools.filter(
      (tool) =>
        tool.name === "view" ||
        (tool.acp && (tool.name === "read_file" || tool.acp.kind === "read")),
    ).length;
    const searches = tools.length - reads;
    title = `${pending ? "Exploring" : "Explored"} ${[reads && count(files || reads, "file"), searches && count(searches, "lookup")].filter(Boolean).join(" - ")}`;
  }
  const notices = issues.filter(
    (info) => info.phase !== "Failed" || kind === "executions",
  );
  const cancellations = tools.filter(
    (tool) => tool.name === "tool_execution_cancel",
  ).length;
  const last = infos.at(-1);
  return {
    title,
    // A batch has one disclosure. Hint at the latest command, not a process handle.
    preview:
      tools.length === 1
        ? infos[0]
        : kind === "shell"
          ? infos.findLast((info) => info.command)
          : undefined,
    issue: issues.length > 0,
    running: infos.some((info) => info.running),
    status: [
      !pending && !issues.length ? shellStatus : "",
      kind === "executions" && cancellations
        ? count(cancellations, "cancellation request")
        : "",
      kind === "executions" &&
      !pending &&
      !issues.length &&
      last?.showPhase &&
      last.phase !== "Cancellation requested"
        ? last.phase
        : "",
      notices.length === 1
        ? notices[0].phase
        : notices.length
          ? `${notices.length} need attention`
          : "",
    ]
      .filter(Boolean)
      .join(" - "),
  };
}
