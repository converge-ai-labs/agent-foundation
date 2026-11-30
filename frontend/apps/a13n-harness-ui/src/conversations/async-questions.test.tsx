// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import type { Schema, Transport } from "../transport/client";
import { TransportContext } from "../transport/context";
import { AsyncQuestions } from "./async-questions";

afterEach(cleanup);

function question(id: string, text: string, multiSelect = false) {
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
            header: "Scope",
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
    name: "Send answer",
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

it("keeps drafts across paging and collapse and dismisses only the selected execution", async () => {
  const { POST, user } = show([
    question("one", "Which surface?"),
    question("two", "Which clients?", true),
  ]);
  await screen.findByText("1 / 2");
  await user.type(
    screen.getByRole("textbox", { name: "Or write your own answer" }),
    "Another surface",
  );
  await user.click(screen.getByRole("button", { name: "Next question" }));
  await user.click(screen.getByRole("checkbox", { name: /Browser/ }));
  await user.click(screen.getByRole("button", { name: "Minimize questions" }));
  expect(screen.queryByRole("checkbox")).toBeNull();
  const expand = screen.getByRole("button", { name: "Expand questions" });
  expect(expand.textContent).toContain("Which clients?");
  await user.click(screen.getByRole("button", { name: "Previous question" }));
  expect(expand.textContent).toContain("Which surface?");
  expect(screen.getByText("1 / 2")).toBeTruthy();
  await user.click(expand);
  expect(
    screen.getByRole<HTMLInputElement>("textbox", {
      name: "Or write your own answer",
    }).value,
  ).toBe("Another surface");
  await user.click(screen.getByRole("button", { name: "Next question" }));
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
