// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TransportContext } from "../transport/context";
import { ApiError, type Schema, type Transport } from "../transport/client";
import { i18n } from "../i18n";
import { DecisionForm } from "./decisions";

afterEach(cleanup);
const shell: Schema<"ApprovalRequestView"> = {
  kind: "approval",
  request_id: "shell-one",
  tool_name: "renamed_shell",
  arguments: JSON.stringify({
    command: "echo reviewed\nprintf done",
    cwd: "/workspace",
    alias: "workspace",
    environment: { TOKEN: "never-display-this" },
  }),
  metadata: {
    "a13n.harness.tool-approval": {
      tool_id: "environment.shell_exec",
      binding: "private-binding",
    },
    "a13n.harness.tool-review": {
      risk: "high",
      reason: "Writes to the workspace",
    },
    "a13n.harness.invocation-policy": {
      metadata: { token: "internal-policy" },
    },
  },
  override_allowed: false,
};
function setup(
  requests: Schema<"DecisionRequestView">[],
  POST = vi.fn().mockResolvedValue({ data: { receipt_id: "receipt-one" } }),
  timing: Pick<
    Schema<"DecisionBatchView">,
    "expires_at" | "server_time" | "can_extend"
  > = {},
) {
  const reconcile = vi.fn();
  render(
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: {
            queries: { retry: false },
            mutations: { retry: false },
          },
        })
      }
    >
      <TransportContext value={{ client: { POST } } as unknown as Transport}>
        <DecisionForm
          threadId="thread-one"
          batch={{ continuation_id: "C1", requests, ...timing }}
          reconcile={reconcile}
        />
      </TransportContext>
    </QueryClientProvider>,
  );
  return { POST, reconcile };
}

it("shows shell evidence, hides environment values and authorizes only the exact original request", async () => {
  const { POST } = setup([shell]);
  expect(screen.getByText("Shell command approval")).toBeTruthy();
  expect(screen.getByText("Risk: high")).toBeTruthy();
  expect(screen.getByText("Writes to the workspace")).toBeTruthy();
  expect(screen.getByText("TOKEN (values hidden)")).toBeTruthy();
  expect(document.body.textContent).not.toMatch(
    /never-display-this|private-binding|internal-policy/,
  );
  expect(screen.queryByRole("button", { name: "Edit arguments" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Approve once" }));
  fireEvent.click(screen.getByRole("button", { name: "Approve once" }));
  await waitFor(() => expect(POST).toHaveBeenCalledOnce());
  expect(POST.mock.calls[0][1].body).toEqual({
    expected_continuation_id: "C1",
    responses: [{ kind: "approval", request_id: "shell-one", approved: true }],
  });
  await screen.findByText(/execution has not been confirmed/);
});

it.each([null, undefined])(
  "shows risk without inventing a missing review reason (%s)",
  (reason) => {
    setup([
      {
        ...shell,
        metadata: {
          ...shell.metadata,
          "a13n.harness.tool-review": { risk: "high", reason },
          "a13n.harness.approval-presentation": {
            reason: "Tool reviewer requires approval.",
          },
        },
      },
    ]);
    expect(screen.getByText("Risk: high")).toBeTruthy();
    expect(screen.queryByText("Tool reviewer requires approval.")).toBeNull();
    expect(screen.queryByText("Writes to the workspace")).toBeNull();
    expect(document.body.textContent).not.toMatch(/null|undefined/);
  },
);

it("renders generic review context as text and denies with a reason", async () => {
  const { POST } = setup([
    {
      ...shell,
      tool_name: "publish",
      metadata: {
        "a13n.harness.approval-presentation": {
          target: "release/v1",
          reason: "<img src=x onerror=alert(1)>",
          risk: "medium",
        },
        note: "Ask the operator",
      },
      arguments: { release: "v1" },
    },
  ]);
  expect(screen.getByText("Tool approval")).toBeTruthy();
  expect(screen.getByText("Target: release/v1")).toBeTruthy();
  expect(screen.getByText("Risk: medium")).toBeTruthy();
  expect(screen.getByText("<img src=x onerror=alert(1)>")).toBeTruthy();
  expect(document.querySelector("img")).toBeNull();
  fireEvent.click(screen.getByText("Add a reason for denying"));
  fireEvent.change(screen.getByRole("textbox", { name: "Reason (optional)" }), {
    target: { value: "Use staging first" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Deny" }));
  await waitFor(() => expect(POST).toHaveBeenCalledOnce());
  expect(POST.mock.calls[0][1].body.responses[0]).toEqual({
    kind: "approval",
    request_id: "shell-one",
    approved: false,
    denial_message: "Use staging first",
  });
});

it("blocks omitted arguments but keeps missing assessments answerable", async () => {
  const { POST } = setup([
    {
      ...shell,
      arguments: null,
      arguments_omitted: true,
      override_allowed: true,
    },
  ]);
  expect(
    screen.getByRole("button", { name: "Approve once" }).matches(":disabled"),
  ).toBe(true);
  expect(screen.queryByRole("button", { name: "Edit arguments" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Approve once" }));
  expect(POST).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Deny" }));
  await waitFor(() => expect(POST).toHaveBeenCalledOnce());
  cleanup();
  setup([
    {
      ...shell,
      metadata: {
        "a13n.harness.tool-approval": { tool_id: "environment.shell_exec" },
        reason: "Review could not complete.",
      },
    },
  ]);
  expect(screen.getByText("Risk assessment unavailable")).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Approve once" }).matches(":disabled"),
  ).toBe(false);
});

it("submits question, generic approval and explicit external null together, not an empty result", async () => {
  const { POST } = setup([
    {
      kind: "question",
      request_id: "q",
      tool_name: "ask_user_question",
      questions: [
        {
          header: "Direction",
          question: "Where?",
          options: [{ label: "Left", description: "Go left" }],
          multi_select: false,
        },
      ],
    },
    {
      ...shell,
      request_id: "a",
      tool_name: "publish",
      metadata: {
        "a13n.harness.approval-presentation": { reason: "Operator approval" },
      },
      arguments: { target: "staging" },
    },
    {
      kind: "external",
      request_id: "e",
      tool_name: "external_lookup",
      arguments: { environment: { TOKEN: "external-secret" } },
    },
  ]);
  expect(document.body.textContent).not.toContain("external-secret");
  fireEvent.click(screen.getByRole("radio", { name: "Left Go left" }));
  const user = userEvent.setup();
  await user.click(screen.getByRole("combobox", { name: "Approval" }));
  await user.click(await screen.findByRole("option", { name: "Approve once" }));
  await user.click(screen.getByRole("combobox", { name: "External result" }));
  await user.click(
    await screen.findByRole("option", { name: "Provide a result" }),
  );
  const submit = screen.getByRole("button", { name: "Submit responses" });
  expect(submit.matches(":disabled")).toBe(false);
  const editor = screen.getByRole("textbox", { name: "Result (JSON)" });
  fireEvent.change(editor, { target: { value: "invalid" } });
  expect(submit.matches(":disabled")).toBe(false);
  fireEvent.change(editor, { target: { value: "null" } });
  fireEvent.click(submit);
  await waitFor(() => expect(POST).toHaveBeenCalledOnce());
  expect(POST.mock.calls[0][1].body.responses).toEqual([
    { kind: "question", request_id: "q", answers: { "Where?": "Left" } },
    { kind: "approval", request_id: "a", approved: true },
    { kind: "external", request_id: "e", result: null },
  ]);
});

it.each([
  new TypeError("Connection lost"),
  new ApiError("Already resolved", 409),
])("never replays an uncertain or stale approval (%s)", async (error) => {
  const POST = vi.fn().mockRejectedValue(error);
  const { reconcile } = setup([shell], POST);
  fireEvent.click(screen.getByRole("button", { name: "Approve once" }));
  await waitFor(() => expect(reconcile).toHaveBeenCalledOnce());
  fireEvent.click(screen.getByRole("button", { name: "Approve once" }));
  fireEvent.click(screen.getByRole("button", { name: "Refresh request" }));
  expect(POST).toHaveBeenCalledOnce();
});

it("allows a corrected singleton denial after an explicit validation rejection", async () => {
  const POST = vi
    .fn()
    .mockRejectedValueOnce(new ApiError("Invalid decision response", 422))
    .mockResolvedValueOnce({ data: { receipt_id: "corrected" } });
  const { reconcile } = setup([shell], POST);
  fireEvent.click(screen.getByText("Add a reason for denying"));
  const reason = screen.getByRole("textbox", { name: "Reason (optional)" });
  fireEvent.change(reason, { target: { value: "x".repeat(32769) } });
  fireEvent.click(screen.getByRole("button", { name: "Deny" }));
  await waitFor(() => expect(reconcile).toHaveBeenCalledOnce());
  fireEvent.change(reason, { target: { value: "Use a read-only command." } });
  fireEvent.click(screen.getByRole("button", { name: "Deny" }));
  await waitFor(() => expect(POST).toHaveBeenCalledTimes(2));
  expect(POST.mock.calls[1][1].body.responses[0]).toMatchObject({
    approved: false,
    denial_message: "Use a read-only command.",
  });
});

it.each(["broken json", [1, 2], false, 0])(
  "retains generic non-object arguments: %s",
  (argumentsValue) => {
    setup([
      {
        kind: "approval",
        request_id: "a",
        tool_name: "custom",
        arguments: argumentsValue,
        override_allowed: false,
        metadata: { "a13n.harness.approval-presentation": "invalid" },
      },
    ]);
    expect(document.querySelector("pre")?.textContent).toBe(
      typeof argumentsValue === "string"
        ? argumentsValue
        : JSON.stringify(argumentsValue, null, 2),
    );
    expect(
      screen.getByRole("button", { name: "Approve once" }).matches(":disabled"),
    ).toBe(false);
  },
);

it.each([false, true])(
  "submits only supplied responses and leaves omissions to default denial (%s)",
  async (answer) => {
    const { POST } = setup([
      shell,
      {
        kind: "external",
        request_id: "external-one",
        tool_name: "lookup",
        arguments: {},
      },
    ]);
    if (answer) {
      const user = userEvent.setup();
      await user.click(screen.getByRole("combobox", { name: "Approval" }));
      await user.click(
        await screen.findByRole("option", { name: "Approve once" }),
      );
    }
    fireEvent.click(screen.getByRole("button", { name: "Submit responses" }));
    await waitFor(() => expect(POST).toHaveBeenCalledOnce());
    expect(POST.mock.calls[0][1].body.responses).toEqual(
      answer
        ? [{ kind: "approval", request_id: "shell-one", approved: true }]
        : [],
    );
  },
);

it("switches language without losing a denial draft or replaying a pending decision", async () => {
  await i18n.changeLanguage("en");
  let resolve!: (value: { data: { receipt_id: string } }) => void;
  const POST = vi.fn().mockImplementation(
    () =>
      new Promise((done) => {
        resolve = done;
      }),
  );
  setup([shell], POST);
  fireEvent.click(screen.getByText("Add a reason for denying"));
  fireEvent.change(screen.getByRole("textbox", { name: "Reason (optional)" }), {
    target: { value: "Keep this draft" },
  });
  await act(() => i18n.changeLanguage("zh-CN"));
  expect(screen.getByText("Shell 命令审批")).toBeTruthy();
  expect(screen.getByText("风险：高")).toBeTruthy();
  expect(screen.getByText("Writes to the workspace")).toBeTruthy();
  expect(
    (
      screen.getByRole("textbox", {
        name: "理由（可选）",
      }) as HTMLTextAreaElement
    ).value,
  ).toBe("Keep this draft");
  fireEvent.click(screen.getByRole("button", { name: "拒绝" }));
  await waitFor(() => expect(POST).toHaveBeenCalledOnce());
  await act(() => i18n.changeLanguage("en"));
  expect(POST).toHaveBeenCalledOnce();
  await act(async () => resolve({ data: { receipt_id: "receipt-one" } }));
  expect(
    await screen.findByText(/execution has not been confirmed/),
  ).toBeTruthy();
  expect(POST).toHaveBeenCalledOnce();
});

it("preserves an extension received while hidden and resumes its updated countdown", async () => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "performance"] });
  const visibility = vi
    .spyOn(document, "visibilityState", "get")
    .mockReturnValue("visible");
  const interval = vi.spyOn(window, "setInterval");
  let finishExtension!: (value: {
    data: Schema<"DecisionDeadlineView">;
  }) => void;
  const POST = vi.fn(
    () => new Promise((resolve) => (finishExtension = resolve)),
  );
  try {
    const { reconcile } = setup([shell], POST, {
      server_time: "2026-03-01T00:00:00Z",
      expires_at: "2026-03-01T00:00:03Z",
      can_extend: true,
    });
    fireEvent.click(screen.getByRole("button", { name: "Extend time" }));
    expect(POST).toHaveBeenCalledExactlyOnceWith(
      "/api/threads/{thread_id}/decisions/extend",
      {
        params: { path: { thread_id: "thread-one" } },
        body: { continuation_id: "C1" },
      },
    );
    visibility.mockReturnValue("hidden");
    fireEvent(document, new Event("visibilitychange"));
    await act(async () => {
      finishExtension({
        data: {
          continuation_id: "C1",
          server_time: "2026-03-01T00:00:00Z",
          expires_at: "2026-03-01T00:00:09Z",
          can_extend: false,
        },
      });
    });
    act(() => vi.advanceTimersByTime(4000));
    expect(screen.getByText("3 seconds left")).toBeTruthy();
    expect(reconcile).not.toHaveBeenCalled();
    expect(
      interval.mock.calls.filter(([, delay]) => delay === 1000),
    ).toHaveLength(1);

    visibility.mockReturnValue("visible");
    fireEvent(window, new Event("pageshow"));
    expect(screen.getByText("5 seconds left")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Extend time" })).toBeNull();
    expect(
      screen.getByRole("button", { name: "Approve once" }).matches(":disabled"),
    ).toBe(false);
    expect(POST).toHaveBeenCalledOnce();
  } finally {
    cleanup();
    visibility.mockRestore();
    interval.mockRestore();
    vi.useRealTimers();
  }
});

it("recomputes an expired countdown on return instead of running a hidden interval", () => {
  vi.useFakeTimers();
  const visibility = vi
    .spyOn(document, "visibilityState", "get")
    .mockReturnValue("visible");
  const interval = vi.spyOn(window, "setInterval");
  try {
    const server = new Date("2026-03-01T00:00:00Z");
    const { reconcile } = setup([shell], undefined, {
      server_time: server.toISOString(),
      expires_at: new Date(+server + 3000).toISOString(),
    });
    expect(
      interval.mock.calls.filter(([, delay]) => delay === 1000),
    ).toHaveLength(1);
    visibility.mockReturnValue("hidden");
    fireEvent(document, new Event("visibilitychange"));
    act(() => vi.advanceTimersByTime(4000));
    expect(reconcile).not.toHaveBeenCalled();
    visibility.mockReturnValue("visible");
    fireEvent(window, new Event("pageshow"));
    expect(reconcile).toHaveBeenCalledOnce();
    act(() => vi.advanceTimersByTime(6000));
    expect(reconcile).toHaveBeenCalledOnce();
    expect(
      interval.mock.calls.filter(([, delay]) => delay === 1000),
    ).toHaveLength(1);
  } finally {
    cleanup();
    visibility.mockRestore();
    interval.mockRestore();
    vi.useRealTimers();
  }
});
