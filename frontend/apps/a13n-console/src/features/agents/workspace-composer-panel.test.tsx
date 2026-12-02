import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "./workspace-composer-panel";
import "../../i18n";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { ToastProvider } from "a13n-ui";
import { WorkspaceComposer, ComposerShortcut } from "./workspace-composer";

const api = vi.hoisted(() => ({ POST: vi.fn(), GET: vi.fn() }));
vi.mock("../../auth/context", () => ({
  useClient: () => ({ workspace: () => api }),
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "ws_test" },
    basePath: "/workspace/ws_test",
    can: () => true,
  }),
}));
vi.mock("../conversations/session-stream", () => ({
  SessionStreamProvider: () => null,
}));
afterEach(cleanup);

function Location() {
  return <output>{useLocation().pathname}</output>;
}

it("keeps drafts and retries the first submission in place, then continues and expands the same thread", async () => {
  const user = userEvent.setup();
  const thread = {
    id: "thread_1",
    session_id: "sess_1",
    last_run_id: "run_1",
    current_run_id: null,
  };
  const run = {
    id: "run_1",
    thread_id: thread.id,
    session_id: thread.session_id,
    status: "completed",
  };
  api.GET.mockImplementation(async (path: string) => ({
    data:
      path.includes("model-providers") || path.endsWith("/providers")
        ? { items: [{ id: "mp", enabled: true }] }
        : path.endsWith("/models")
          ? { items: [{ provider_id: "mp", enabled: true }] }
          : path.includes("/runs/")
            ? run
            : thread,
  }));
  let first = true;
  api.POST.mockImplementation(async (path: string) => {
    if (path.endsWith("agent-composer")) return { data: { id: "ap_composer" } };
    if (first) {
      first = false;
      throw new Error("Connection lost");
    }
    return { data: { thread, run } };
  });
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <ToastProvider closeLabel="Dismiss">
        <MemoryRouter initialEntries={["/workspace/ws_test/agents"]}>
          <WorkspaceComposer>
            <ComposerShortcut />
            <Location />
          </WorkspaceComposer>
        </MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>,
  );
  const open = screen.getByRole("button", { name: "Ask Composer" });
  await user.click(open);
  const panel = within(
    await screen.findByRole("complementary", { name: "Agent Composer" }),
  );
  const input = await panel.findByRole("textbox", { name: "Message" });
  expect(
    api.POST.mock.calls.filter(([path]) => path.endsWith("/threads")),
  ).toHaveLength(0);
  const chip = panel.getByRole("button", { name: "Preview Agents" });
  await user.click(chip);
  const preview = await screen.findByRole("dialog", {
    name: "Reference sent with your message",
  });
  const reference = JSON.parse(preview.querySelector("pre")!.textContent!);
  expect(reference.value).toEqual({
    page: "/workspace/ws_test/agents",
    workspace_id: "ws_test",
  });
  await user.keyboard("{Escape}");
  await user.type(input, "Which agents are available?");
  await user.click(panel.getByRole("button", { name: "Close" }));
  await user.click(open);
  expect((input as HTMLTextAreaElement).value).toBe(
    "Which agents are available?",
  );
  const send = panel.getByRole("button", { name: "Send" });
  await user.click(send);
  await panel.findByText("Connection lost", { exact: false });
  await user.click(send);
  await waitFor(() => expect((input as HTMLTextAreaElement).value).toBe(""));
  const starts = api.POST.mock.calls.filter(([path]) =>
    path.endsWith("/threads"),
  );
  expect(starts).toHaveLength(2);
  expect(starts[0]).toEqual(starts[1]);
  expect(starts[0]![1].body.input.content[0].text).toContain(
    "Console reference: " + JSON.stringify(reference),
  );
  await user.click(panel.getByRole("button", { name: "Remove reference" }));
  await user.type(input, "Continue");
  await user.click(send);
  await waitFor(() =>
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/threads/{thread_id}/inbox",
      expect.objectContaining({
        params: expect.objectContaining({ path: { thread_id: thread.id } }),
        body: {
          agent_id: "ap_composer",
          input: { content: [{ type: "text", text: "Continue" }] },
        },
      }),
    ),
  );
  await user.click(panel.getByRole("button", { name: "Open conversation" }));
  expect(screen.getByRole("status").textContent).toContain(
    "/sessions/sess_1/threads/thread_1/runs/run_1",
  );
});
