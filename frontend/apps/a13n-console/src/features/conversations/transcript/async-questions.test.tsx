import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { createClient, type Client } from "../../../service-client";
import { applyThreadState } from "../api";
import { AsyncQuestions } from "./async-questions";
import { fixtureThread } from "./fixture";

let client: Client;
vi.mock("../../../auth/context", () => ({ useClient: () => client }));
vi.mock("../../../layout/workspace", () => ({
  useWorkspace: () => ({ workspace: { id: "workspace" } }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
afterEach(() => {
  cleanup();
  client.close();
});

function request(execution_id: string, question: string) {
  return {
    execution_id,
    external: {
      kind: "ask_user_question",
      awaiting_response: true,
      arguments: {
        questions: [
          {
            header: "Choice",
            question,
            options: [
              { label: "First", description: "Choose the first option" },
              { label: "Second", description: "Choose the second option" },
            ],
          },
        ],
      },
    },
  };
}

it("refreshes from Thread state and answers or dismisses the selected request", async () => {
  const user = userEvent.setup();
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  let open = [request("exec_1", "Which item?")];
  const reads: URL[] = [];
  const actions: Request[] = [];
  client = createClient({
    baseUrl: "https://service.example",
    auth: { type: "session", csrfToken: "csrf-fixture" },
    fetch: async (input, init) => {
      const call = new Request(input, init);
      const url = new URL(call.url);
      if (call.method === "GET") {
        reads.push(url);
        return Response.json({ items: open });
      }
      actions.push(call);
      const id = url.pathname.split("/").at(-2);
      open = open.filter((entry) => entry.execution_id !== id);
      return Response.json({ execution_id: id });
    },
  });
  render(
    <QueryClientProvider client={cache}>
      <AsyncQuestions threadId="thr_1" />
      <textarea aria-label="Composer" />
    </QueryClientProvider>,
  );

  await screen.findByRole("group", { name: /Which item/ });
  expect(reads[0]?.searchParams.get("active")).toBe("true");
  expect(reads[0]?.searchParams.get("kind")).toBe("external");
  expect(
    screen
      .getByRole("button", { name: "Send answer" })
      .hasAttribute("disabled"),
  ).toBe(true);
  const toggle = screen.getByRole("button", { name: /open questions/ });
  await user.click(toggle);
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  expect(screen.queryByRole("group", { name: /Which item/ })).toBeNull();
  await user.type(
    screen.getByRole("textbox", { name: "Composer" }),
    "Still composing",
  );
  await user.click(toggle);

  open = [...open, request("exec_2", "Which route?")];
  act(() =>
    applyThreadState(cache, "workspace", {
      thread: { ...fixtureThread(), version: 2 },
      current_run: null,
      last_run: null,
      entries: [],
    }),
  );
  await user.click(
    await screen.findByRole("button", { name: "Next question" }),
  );
  expect(screen.getByRole("group", { name: /Which route/ })).toBeTruthy();
  await user.click(screen.getByRole("radio", { name: /Second/ }));
  await user.click(screen.getByRole("button", { name: "Send answer" }));
  await waitFor(() => expect(actions).toHaveLength(1));
  expect(actions[0]?.url).toContain(
    "/threads/thr_1/tool-executions/exec_2/respond",
  );
  expect(await actions[0]?.json()).toEqual({
    status: "succeeded",
    value: { answers: { "Which route?": "Second" } },
  });

  await screen.findByRole("group", { name: /Which item/ });
  await user.click(screen.getByRole("button", { name: "Dismiss" }));
  await waitFor(() =>
    expect(screen.queryByRole("button", { name: /open questions/ })).toBeNull(),
  );
  expect(actions[1]?.url).toContain(
    "/threads/thr_1/tool-executions/exec_1/cancel",
  );
  expect(
    (screen.getByRole("textbox", { name: "Composer" }) as HTMLTextAreaElement)
      .value,
  ).toBe("Still composing");
});
