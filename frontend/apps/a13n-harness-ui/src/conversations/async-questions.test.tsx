// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import type { Schema, Transport } from "../transport/client";
import { TransportContext } from "../transport/context";
import { AsyncQuestions } from "./async-questions";

afterEach(cleanup);

function question(
  id: string,
  text: string,
  multiSelect = false,
  header = "Scope",
) {
  return {
    execution_id: id,
    status: "running",
    external_kind: "ask_user_question",
    external: {
      kind: "ask_user_question",
      awaiting_response: true,
      arguments: {
        questions: [
          {
            header,
            question: text,
            multiSelect,
            options: [
              { label: "Browser", description: "Web only" },
              { label: "Terminal", description: "Shell interface" },
            ],
          },
        ],
      },
    },
  } as Schema<"ToolExecutionView">;
}

function multiQuestion(id: string) {
  return {
    execution_id: id,
    status: "running",
    external_kind: "ask_user_question",
    external: {
      kind: "ask_user_question",
      awaiting_response: true,
      arguments: {
        questions: [
          {
            header: "Rollout",
            question: "Which rollout should we plan for?",
            multiSelect: false,
            options: [
              { label: "Small pilot", description: "Three workspaces first" },
              { label: "Staged", description: "Weekly cohorts" },
            ],
          },
          {
            header: "Verification",
            question: "What should we measure?",
            multiSelect: true,
            options: [
              { label: "Activation", description: "First successful export" },
              { label: "Errors", description: "Failed attempts" },
            ],
          },
        ],
      },
    },
  } as Schema<"ToolExecutionView">;
}

function show(initial: Schema<"ToolExecutionView">[]) {
  let records = initial;
  const GET = vi.fn(async () => ({ data: records }));
  const POST = vi.fn(
    async (
      _path: string,
      input: { params: { path: { execution_id: string } } },
    ) => {
      records = records.filter(
        ({ execution_id }) => execution_id !== input.params.path.execution_id,
      );
      return { data: {} };
    },
  );
  const transport = { client: { GET, POST } } as unknown as Transport;
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={queries}>
      <TransportContext.Provider value={transport}>
        <AsyncQuestions threadId="thread" />
        <textarea aria-label="Chat" />
      </TransportContext.Provider>
    </QueryClientProvider>,
  );
  return { GET, POST, user: userEvent.setup() };
}

it("opens beside the composer without taking focus and sends the settled answer", async () => {
  const { GET, POST, user } = show([question("one", "Which surface?")]);
  const composer = screen.getByRole("textbox", { name: "Chat" });
  composer.focus();
  const submit = await screen.findByRole<HTMLButtonElement>("button", {
    name: "Send",
  });
  expect(document.activeElement).toBe(composer);
  expect(submit.disabled).toBe(true);
  expect(GET).toHaveBeenCalledWith(
    "/api/threads/{thread_id}/tool-executions",
    expect.objectContaining({
      params: {
        path: { thread_id: "thread" },
        query: { active: true, kind: "external" },
      },
    }),
  );
  await user.click(screen.getByRole("radio", { name: /Browser/ }));
  await user.click(submit);
  await waitFor(() =>
    expect(screen.queryByRole("region", { name: "Open questions" })).toBeNull(),
  );
  expect(POST).toHaveBeenCalledWith(
    "/api/threads/{thread_id}/tool-executions/{execution_id}/respond",
    {
      params: { path: { thread_id: "thread", execution_id: "one" } },
      body: {
        status: "succeeded",
        value: { answers: { "Which surface?": "Browser" } },
      },
    },
  );
});

it("switches open requests by topic pill, keeps drafts across collapse, and dismisses the active request", async () => {
  const { POST, user } = show([
    question("one", "Which surface?", false, "Surface"),
    question("two", "Which clients?", true, "Clients"),
  ]);
  const clientsTab = await screen.findByRole("tab", { name: "Clients" });
  await user.type(
    screen.getByRole("textbox", { name: "Type another answer…" }),
    "Another surface",
  );
  await user.click(clientsTab);
  await user.click(screen.getByRole("checkbox", { name: /Browser/ }));
  await user.click(screen.getByRole("button", { name: "Minimize questions" }));
  expect(screen.queryByRole("checkbox")).toBeNull();
  const expand = screen.getByRole("button", { name: "Expand questions" });
  expect(expand.textContent).toContain("Which clients?");
  await user.click(screen.getByRole("tab", { name: "Surface" }));
  expect(expand.textContent).toContain("Which surface?");
  await user.click(expand);
  expect(
    screen.getByRole<HTMLInputElement>("textbox", {
      name: "Type another answer…",
    }).value,
  ).toBe("Another surface");
  await user.click(screen.getByRole("tab", { name: "Clients" }));
  expect(
    screen.getByRole<HTMLInputElement>("checkbox", { name: /Browser/ }).checked,
  ).toBe(true);
  await user.click(screen.getByRole("button", { name: "Dismiss" }));
  await screen.findByText("Which surface?");
  expect(POST).toHaveBeenCalledWith(
    "/api/threads/{thread_id}/tool-executions/{execution_id}/cancel",
    {
      params: { path: { thread_id: "thread", execution_id: "two" } },
    },
  );
});

it("steps through multi-question calls with topic tabs and Next before Send", async () => {
  const { POST, user } = show([multiQuestion("batch")]);
  await screen.findByRole("tab", { name: /Rollout/ });
  expect(screen.getByRole("tab", { name: /Verification/ })).toBeTruthy();
  expect(screen.getByText("Which rollout should we plan for?")).toBeTruthy();
  expect(screen.queryByText("What should we measure?")).toBeNull();

  await user.click(screen.getByRole("radio", { name: /Small pilot/ }));
  const next = screen.getByRole("button", { name: "Next" });
  await user.click(next);

  expect(screen.getByText("What should we measure?")).toBeTruthy();
  expect(screen.getByText("Select multiple")).toBeTruthy();
  await user.click(screen.getByRole("checkbox", { name: /Activation/ }));
  await user.click(screen.getByRole("button", { name: "Send" }));

  await waitFor(() =>
    expect(screen.queryByRole("region", { name: "Open questions" })).toBeNull(),
  );
  expect(POST).toHaveBeenCalledWith(
    "/api/threads/{thread_id}/tool-executions/{execution_id}/respond",
    {
      params: { path: { thread_id: "thread", execution_id: "batch" } },
      body: {
        status: "succeeded",
        value: {
          answers: {
            "Which rollout should we plan for?": "Small pilot",
            "What should we measure?": ["Activation"],
          },
        },
      },
    },
  );
});
