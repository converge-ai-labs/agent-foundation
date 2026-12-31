// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { currentGoal, GoalStatus } from "./goal-status";
import type { Schema } from "../transport/client";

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

it("shows the objective expand toggle only when the clamped text overflows", () => {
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
      <GoalStatus
        goal={{
          objective: "A very long objective ".repeat(20),
          status: "working",
          iteration: 0,
          max_iterations: 10,
        }}
        open
      />,
    );
    const toggle = screen.getByRole("button", { name: "Show more" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    const collapse = screen.getByRole("button", { name: "Show less" });
    expect(collapse.getAttribute("aria-expanded")).toBe("true");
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

it.each([false, true])(
  "saves a waiting objective with explicit notify=%s",
  async (notify) => {
    const edit = vi.fn().mockResolvedValue(undefined);
    render(
      <GoalStatus
        goal={{
          objective: "Previous objective",
          goal_id: "goal-one",
          revision: 3,
          delivered_revision: 1,
          status: "waiting",
          needs_restore_audit: true,
        }}
        continuationId="selected-head"
        onEdit={edit}
      />,
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Inspect Goal: Waiting for workers" }),
    );
    expect(await screen.findByText("Revision 3")).toBeTruthy();
    expect(screen.getByText("Update pending")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Edit objective" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Goal objective" }), {
      target: { value: "Verify retry behavior" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: notify ? "Save & notify" : "Save" }),
    );
    expect(edit).toHaveBeenCalledOnce();
    expect(edit).toHaveBeenCalledWith({
      objective: "Verify retry behavior",
      expected_revision: 3,
      expected_goal_id: "goal-one",
      expected_continuation_id: "selected-head",
      notify,
    });
    await screen.findByRole("button", { name: "Edit objective" });
  },
);
