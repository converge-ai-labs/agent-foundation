// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { currentGoal, GoalStatus } from "./goal-status";
import { useRef, useState } from "react";
import { ApiError, type Schema } from "../transport/client";
import {
  GoalDocumentSheet,
  type GoalDocumentTarget,
  type GoalDocumentHead,
} from "./goal-document";

afterEach(cleanup);
it.each([
  ["checking", "Checking"],
  ["blocked", "Blocked"],
] as const)(
  "shows authoritative %s progress and explicit, non-submitting retry",
  async (status, label) => {
    const goal: Schema<"GoalView"> = {
      objective: "Check all requirements",
      iteration: 2,
      max_iterations: 10,
      status,
      input_tokens: 120,
      output_tokens: 30,
      needs_restore_audit: true,
    };
    const retry = vi.fn();
    render(<GoalStatus goal={goal} onUseObjective={retry} />);
    const button = screen.getByRole("button", { name: /Inspect Goal:/ });
    expect(screen.getByRole("status").textContent).toContain(label);
    expect(screen.getByRole("status").textContent?.includes("2")).toBe(
      status === "checking",
    );
    expect(screen.queryByText(goal.objective)).toBeNull();
    fireEvent.click(button);
    expect(await screen.findByText("Check all requirements")).toBeTruthy();
    expect(screen.getByText("120 in · 30 out")).toBeTruthy();
    expect(screen.getByText("2 / 10")).toBeTruthy();
    expect(Boolean(screen.queryByText(/A fresh review is required/))).toBe(
      status === "checking",
    );
    if (status === "blocked") {
      expect(screen.getByRole("heading", { level: 3 }).textContent).toMatch(
        /not verified|before verification|without verification/,
      );
      expect(retry).not.toHaveBeenCalled();
      fireEvent.click(
        screen.getByRole("button", { name: "Use objective in composer" }),
      );
      expect(retry).toHaveBeenCalledTimes(1);
    } else
      expect(
        screen.queryByRole("button", { name: "Use objective in composer" }),
      ).toBeNull();
  },
);

it("uses saved Goal state when idle and only lets the matching live receipt override it", () => {
  const saved = {
    objective: "Saved goal",
    status: "suspended",
  } as Schema<"GoalView">;
  const live = {
    objective: "New goal",
    status: "checking",
  } as Schema<"GoalView">;
  const operation = {
    receipt: { receipt_id: "current" },
    goal: live,
  } as Schema<"RootOperationView">;
  const thread = { goal: saved, root_activity: { state: "inactive" } } as Pick<
    Schema<"ThreadSummary">,
    "goal" | "root_activity"
  >;
  expect(currentGoal(thread, operation)).toBe(saved);
  thread.goal = null;
  expect(currentGoal(thread, operation)).toBeNull();
  thread.root_activity = { state: "running", receipt_id: "current" };
  expect(currentGoal(thread, operation)).toBe(live);
  thread.goal = saved;
  expect(currentGoal(thread, { ...operation, goal: null })).toBeNull();
  expect(
    currentGoal(thread, {
      ...operation,
      receipt: { ...operation.receipt, receipt_id: "old" },
    }),
  ).toBe(saved);
});

it.each([-1])(
  "explains a disabled follow-up budget (%s) without negative counts",
  async (limit) => {
    render(
      <GoalStatus
        goal={{
          objective: "Check the task",
          status: "max_iterations",
          iteration: 0,
          max_iterations: limit,
        }}
      />,
    );
    expect(screen.getByRole("status").textContent).toContain("Not verified");
    fireEvent.click(screen.getByRole("button", { name: /Inspect Goal:/ }));
    expect(
      await screen.findByText("Automatic follow-up checks are disabled."),
    ).toBeTruthy();
    expect(screen.queryByText(/0 of/)).toBeNull();
  },
);

it("omits running boilerplate and shows honest token states before usage arrives", async () => {
  const view = render(
    <GoalStatus
      goal={{
        objective: "Run verification",
        status: "working",
        iteration: 0,
        max_iterations: 10,
        input_tokens: 0,
        output_tokens: 0,
      }}
      activity={{ state: "running" }}
      open
    />,
  );
  expect(screen.queryByRole("heading", { level: 3 })).toBeNull();
  expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  expect(screen.getByText("Pending")).toBeTruthy();
  expect(screen.queryByText(/0 in/)).toBeNull();

  view.rerender(
    <GoalStatus
      goal={{
        objective: "Run verification",
        status: "working",
        iteration: 0,
        max_iterations: 10,
        input_tokens: 0,
        output_tokens: 0,
      }}
      activity={{ state: "running" }}
      external
      open
    />,
  );
  const afterTurn = screen.getByText("After turn");
  expect(afterTurn.getAttribute("title")).toContain("ACP");

  view.rerender(
    <GoalStatus
      goal={{
        objective: "Run verification",
        status: "suspended",
        iteration: 0,
        max_iterations: 10,
        input_tokens: 0,
        output_tokens: 0,
      }}
      external
      open
    />,
  );
  expect(screen.getByText("After turn").getAttribute("title")).toContain("ACP");

  view.rerender(
    <GoalStatus
      goal={{
        objective: "Run verification",
        status: "verified",
        iteration: 1,
        max_iterations: 10,
        input_tokens: 0,
        output_tokens: 0,
      }}
      open
    />,
  );
  expect(screen.getByRole("heading", { level: 3 }).textContent).toBe(
    "Verified by the Agent",
  );
  expect(screen.getByText("Not reported")).toBeTruthy();

  view.rerender(
    <GoalStatus
      goal={{
        objective: "Run verification",
        status: "verified",
        iteration: 1,
        max_iterations: 10,
        input_tokens: 12420,
        output_tokens: 1835,
      }}
      open
    />,
  );
  const compact = screen.getByText("12.4k in · 1.8k out");
  expect(compact.getAttribute("title")).toBe("12,420 in · 1,835 out");
});

it("opens the full clamped objective in read-only Preview", async () => {
  const scrollHeight = Object.getOwnPropertyDescriptor(
    HTMLElement.prototype,
    "scrollHeight",
  );
  const clientHeight = Object.getOwnPropertyDescriptor(
    HTMLElement.prototype,
    "clientHeight",
  );
  Object.defineProperty(HTMLElement.prototype, "scrollHeight", {
    configurable: true,
    get() {
      return this.tagName === "P" ? 120 : 0;
    },
  });
  Object.defineProperty(HTMLElement.prototype, "clientHeight", {
    configurable: true,
    get() {
      return this.tagName === "P" ? 60 : 0;
    },
  });
  try {
    render(
      <GoalFixture
        goal={{ ...waiting, objective: "A very long objective ".repeat(20) }}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Inspect Goal/ }));
    fireEvent.click(
      await screen.findByRole("button", { name: "Read full objective" }),
    );
    const sheet = await screen.findByRole("dialog", { name: "Goal" });
    expect(
      within(sheet)
        .getByRole("button", { name: "Preview" })
        .getAttribute("aria-pressed"),
    ).toBe("true");
    expect(within(sheet).queryByRole("button", { name: "Edit" })).toBeNull();
    expect(within(sheet).getByText(/A very long objective/)).toBeTruthy();
  } finally {
    if (scrollHeight) {
      Object.defineProperty(
        HTMLElement.prototype,
        "scrollHeight",
        scrollHeight,
      );
    }
    if (clientHeight) {
      Object.defineProperty(
        HTMLElement.prototype,
        "clientHeight",
        clientHeight,
      );
    }
  }
});

it("keeps a waiting Goal active and distinguishes closing the popover from ending the Goal", async () => {
  const goal: Schema<"GoalView"> = {
    objective: "Review the worker's findings",
    iteration: 0,
    max_iterations: 5,
    status: "waiting",
  };
  const end = vi.fn();
  const view = render(<GoalStatus goal={goal} onCancelGoal={end} />);
  const open = () =>
    fireEvent.click(
      screen.getByRole("button", { name: "Inspect Goal: Waiting for workers" }),
    );
  open();
  expect(await screen.findByText("Goal stays active")).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: "Use objective in composer" }),
  ).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Close Goal" }));
  expect(end).not.toHaveBeenCalled();
  open();
  fireEvent.click(screen.getByRole("button", { name: "End Goal" }));
  expect(end).toHaveBeenCalledOnce();
  view.rerender(<GoalStatus goal={goal} onCancelGoal={end} cancellingGoal />);
  expect(
    (screen.getByRole("button", { name: "End Goal" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
});

const waiting: Schema<"GoalView"> = {
  objective: "# Previous objective",
  goal_id: "goal-one",
  revision: 3,
  delivered_revision: 1,
  status: "waiting",
};

function GoalFixture({
  goal = waiting,
  continuationId = "selected-head",
  onSave = vi.fn(),
  onReadLatest = vi.fn(),
  writable = true,
}: {
  goal?: Schema<"GoalView">;
  continuationId?: string;
  onSave?: (
    threadId: string,
    change: import("./goal-status").GoalEdit,
  ) => Promise<unknown>;
  onReadLatest?: () => Promise<void>;
  writable?: boolean;
}) {
  const [target, setTarget] = useState<GoalDocumentTarget>();
  const trigger = useRef<HTMLButtonElement>(null);
  const live: GoalDocumentHead = { goal, continuationId };
  return (
    <>
      <GoalStatus
        goal={goal}
        canEdit={writable}
        triggerRef={trigger}
        onOpenDocument={(mode) =>
          setTarget({ threadId: "thread-one", goal, continuationId, mode })
        }
      />
      {target && (
        <GoalDocumentSheet
          target={target}
          live={live}
          activity={{ state: "inactive" }}
          writable={writable}
          onSave={onSave}
          onReadLatest={onReadLatest}
          onClosed={() => setTarget(undefined)}
          returnFocus={trigger}
        />
      )}
    </>
  );
}

async function openEditor() {
  fireEvent.click(screen.getByRole("button", { name: /Inspect Goal/ }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Edit objective" }),
  );
  const sheet = await screen.findByRole("dialog", { name: "Goal" });
  return within(sheet);
}

it.each(["Save only", "Save & notify"] as const)(
  "saves a waiting objective using %s",
  async (button) => {
    const save = vi.fn().mockResolvedValue(undefined);
    render(<GoalFixture onSave={save} />);
    const sheet = await openEditor();
    expect(
      sheet.getByText("Revision 3 · Agent received revision 1"),
    ).toBeTruthy();
    const input = sheet.getByRole<HTMLTextAreaElement>("textbox", {
      name: "Goal objective",
    });
    const action = sheet.getByRole<HTMLButtonElement>("button", {
      name: button,
    });
    expect(action.disabled).toBe(true);
    fireEvent.change(input, { target: { value: "  " } });
    expect(action.disabled).toBe(true);
    fireEvent.change(input, { target: { value: "Verify retry behavior" } });
    fireEvent.click(action);
    expect(save).toHaveBeenCalledExactlyOnceWith("thread-one", {
      objective: "Verify retry behavior",
      expected_revision: 3,
      expected_goal_id: "goal-one",
      expected_continuation_id: "selected-head",
      notify: button === "Save & notify",
    });
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Goal" })).toBeNull(),
    );
    expect(screen.queryByRole("button", { name: "Edit objective" })).toBeNull();
  },
);

it.each(["waiting", "working", "checking", "auditing", "suspended"] as const)(
  "keeps the %s draft across Preview and a disconnect, then Mod+S uses the primary action",
  async (status) => {
    const save = vi.fn().mockResolvedValue(undefined);
    const goal = { ...waiting, status };
    const view = render(<GoalFixture goal={goal} onSave={save} />);
    const sheet = await openEditor();
    const input = sheet.getByRole<HTMLTextAreaElement>("textbox");
    fireEvent.change(input, { target: { value: "# Edited draft" } });
    fireEvent.click(sheet.getByRole("button", { name: "Preview" }));
    expect(sheet.getByRole("heading", { name: "Edited draft" })).toBeTruthy();
    view.rerender(<GoalFixture goal={goal} onSave={save} writable={false} />);
    expect(
      sheet.getByRole<HTMLButtonElement>("button", {
        name: status === "waiting" ? "Save & notify" : "Save",
      }).disabled,
    ).toBe(true);
    fireEvent.click(sheet.getByRole("button", { name: "Edit" }));
    expect(sheet.getByRole("textbox")).toBe(input);
    expect(input.value).toBe("# Edited draft");
    view.rerender(<GoalFixture goal={goal} onSave={save} />);
    fireEvent.click(sheet.getByRole("button", { name: "Preview" }));
    const preview = sheet.getByRole("button", { name: "Preview" });
    fireEvent.keyDown(preview, { key: "s", ctrlKey: true, isComposing: true });
    fireEvent.keyDown(preview, { key: "s", ctrlKey: true, repeat: true });
    expect(save).not.toHaveBeenCalled();
    fireEvent.keyDown(preview, { key: "s", metaKey: true });
    expect(save).toHaveBeenCalledExactlyOnceWith(
      "thread-one",
      expect.objectContaining({ notify: status === "waiting" }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Goal" })).toBeNull(),
    );
  },
);

it("guards dirty close and allows an explicit discard", async () => {
  render(<GoalFixture />);
  const sheet = await openEditor();
  const input = sheet.getByRole<HTMLTextAreaElement>("textbox");
  fireEvent.change(input, { target: { value: "Local changes" } });
  expect(
    window.dispatchEvent(new Event("beforeunload", { cancelable: true })),
  ).toBe(false);
  fireEvent.click(sheet.getByRole("button", { name: "Close Goal" }));
  const dialog = await screen.findByRole("dialog", {
    name: "Discard objective changes?",
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "Keep editing" }));
  expect(input.value).toBe("Local changes");
  fireEvent.click(sheet.getByRole("button", { name: "Cancel" }));
  fireEvent.click(await screen.findByRole("button", { name: "Discard" }));
  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Goal" })).toBeNull(),
  );
  expect(
    window.dispatchEvent(new Event("beforeunload", { cancelable: true })),
  ).toBe(true);
});

it("compares the draft and latest revision after a conflict, then saves against the adopted head", async () => {
  const save = vi
    .fn()
    .mockRejectedValueOnce(
      new ApiError("Stale revision", 409, "goal_edit_conflict"),
    )
    .mockResolvedValueOnce(undefined);
  const refresh = vi.fn().mockResolvedValue(undefined);
  const view = render(<GoalFixture onSave={save} onReadLatest={refresh} />);
  const sheet = await openEditor();
  fireEvent.change(sheet.getByRole("textbox"), {
    target: { value: "# My authored change" },
  });
  fireEvent.click(sheet.getByRole("button", { name: "Save only" }));
  await waitFor(() => expect(refresh).toHaveBeenCalledOnce());
  await act(async () =>
    view.rerender(
      <GoalFixture
        goal={{ ...waiting, revision: 4, objective: "# Server revision" }}
        continuationId="latest-head"
        onSave={save}
        onReadLatest={refresh}
      />,
    ),
  );
  expect(
    sheet.getByText("Revision 4 is available. Your draft is kept."),
  ).toBeTruthy();
  expect(
    sheet.getByRole<HTMLButtonElement>("button", { name: "Save only" })
      .disabled,
  ).toBe(true);
  expect(
    sheet.getByRole("heading", { name: "My authored change" }),
  ).toBeTruthy();
  fireEvent.click(sheet.getByRole("button", { name: "Review latest" }));
  expect(sheet.getByRole("heading", { name: "Server revision" })).toBeTruthy();
  fireEvent.click(sheet.getByRole("button", { name: "My draft" }));
  expect(
    sheet.getByRole("heading", { name: "My authored change" }),
  ).toBeTruthy();
  fireEvent.click(sheet.getByRole("button", { name: "Edit latest" }));
  expect(sheet.getByRole<HTMLTextAreaElement>("textbox").value).toBe(
    "# Server revision",
  );
  expect(
    sheet.getByRole("button", { name: "Copy previous draft" }),
  ).toBeTruthy();
  fireEvent.change(sheet.getByRole("textbox"), {
    target: { value: "# Manually merged" },
  });
  fireEvent.click(sheet.getByRole("button", { name: "Save only" }));
  expect(save).toHaveBeenLastCalledWith(
    "thread-one",
    expect.objectContaining({
      expected_revision: 4,
      expected_continuation_id: "latest-head",
    }),
  );
  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Goal" })).toBeNull(),
  );
});

it("pauses saves when the live revision changes and keeps the draft if the Goal ends", async () => {
  const view = render(<GoalFixture />);
  const sheet = await openEditor();
  fireEvent.change(sheet.getByRole("textbox"), {
    target: { value: "# Unsubmitted revision" },
  });
  view.rerender(<GoalFixture goal={{ ...waiting, revision: 4 }} />);
  expect(
    sheet.getByText("Revision 4 is available. Your draft is kept."),
  ).toBeTruthy();
  view.rerender(
    <GoalFixture goal={{ ...waiting, revision: 4, status: "verified" }} />,
  );
  expect(sheet.getByRole("button", { name: "Copy draft" })).toBeTruthy();
  expect(
    sheet.getByRole("heading", { name: "Unsubmitted revision" }),
  ).toBeTruthy();
  expect(sheet.queryByRole("button", { name: "Save only" })).toBeNull();
});
