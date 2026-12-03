import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "./workspace-composer-panel";
import "../../i18n";
import { Link, MemoryRouter, useLocation } from "react-router";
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
    if (path.endsWith("/uploads"))
      return { data: { upload_id: "upload_1", filename: "schedule.png" } };
    if (path.endsWith("/assets"))
      return { data: { id: "asset_1", name: "schedule.png" } };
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
        <MemoryRouter initialEntries={["/workspace/ws_test/schedules"]}>
          <WorkspaceComposer>
            <ComposerShortcut />
            <Link to="/workspace/ws_test/schedules/sch_test/">
              View schedule
            </Link>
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
  expect(
    panel.getByRole("button", { name: "Preview Schedules" }),
  ).toBeDefined();
  await user.click(screen.getByRole("link", { name: "View schedule" }));
  await user.click(
    panel.getByRole("button", { name: "Reference current page" }),
  );
  const chip = panel.getByRole("button", {
    name: "Preview Schedules · sch_test",
  });
  await user.click(chip);
  const preview = await screen.findByRole("dialog", {
    name: "Reference sent with your message",
  });
  const reference = JSON.parse(preview.querySelector("pre")!.textContent!);
  expect(reference).toEqual({
    label: "Schedules · sch_test",
    value: {
      page: "/workspace/ws_test/schedules/sch_test/",
      workspace_id: "ws_test",
      schedule_id: "sch_test",
    },
  });
  await user.keyboard("{Escape}");
  await user.type(input, "When did this schedule run?");
  const image = new File(["screenshot"], "schedule.png", { type: "image/png" });
  const nativePaste = fireEvent.paste(input, {
    clipboardData: {
      files: [],
      getData: () => "Accompanying text",
      items: [{ kind: "file", type: image.type, getAsFile: () => image }],
    },
  });
  expect(nativePaste).toBe(true);
  await panel.findByText("schedule.png");
  await user.click(panel.getByRole("button", { name: "Close" }));
  await user.click(open);
  expect((input as HTMLTextAreaElement).value).toBe(
    "When did this schedule run?",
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
  expect(starts[0]![1].body.input.content[0].text).toBe(
    "When did this schedule run?\n\nConsole reference: " +
      JSON.stringify(reference),
  );
  expect(starts[0]![1].body.input.content[1]).toEqual({
    type: "asset",
    asset_id: "asset_1",
  });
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
