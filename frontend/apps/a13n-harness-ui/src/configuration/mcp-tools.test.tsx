// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { SavedMcpConnection } from "./mcp-connection";
import { McpTools } from "./mcp-tools";
import { DraftContext } from "./drafts";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn(), PUT: vi.fn() }));
vi.mock("../transport/context", () => ({
  useTransport: () => ({ client: api }),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});
const tools = [
  { name: "search", description: "Search the web", input_schema: {} },
  { name: "fetch_content", description: "Read a web page", input_schema: {} },
  { name: "transfer", description: "Transfer funds", input_schema: {} },
];
function setup(drafts = new Map(), selected: string[] | null = ["search"]) {
  api.GET.mockResolvedValue({
    data: {
      server_id: "mcp-one",
      name: "One",
      resource_digest: "a".repeat(64),
      tools: selected,
      default_tool_prefix: "one",
    },
  });
  api.POST.mockResolvedValue({ data: tools });
  api.PUT.mockResolvedValue({ data: {} });
  return render(
    <DraftContext.Provider value={drafts}>
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <McpTools serverId="mcp-one" />
      </QueryClientProvider>
    </DraftContext.Provider>,
  );
}
it("loads tools explicitly and saves selected names while preserving filtered-out selections", async () => {
  setup();
  fireEvent.click(await screen.findByRole("button", { name: "Load tools" }));
  fireEvent.click(
    await screen.findByRole("checkbox", { name: "Enable fetch_content" }),
  );
  fireEvent.change(screen.getByRole("textbox", { name: "Search tools" }), {
    target: { value: "fetch" },
  });
  expect(screen.queryByRole("checkbox", { name: "Enable search" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(api.PUT).toHaveBeenCalledWith(
      "/api/mcp/{server_id}/tools",
      expect.objectContaining({
        body: {
          resource_digest: "a".repeat(64),
          tools: ["search", "fetch_content"],
        },
      }),
    ),
  );
});
it("keeps write-only headers when changing authority and prefix without discovery", async () => {
  const user = userEvent.setup();
  const view = {
    name: "One",
    source_digest: "a".repeat(64),
    writable: true,
    name_editable: true,
    transport: {
      kind: "http",
      url: "https://example.org",
      headers: {
        Authorization: { kind: "saved" },
        Region: { kind: "env", env: "REGION" },
      },
    },
  };
  api.GET.mockResolvedValue({ data: view });
  api.PUT.mockResolvedValue({ data: {} });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SavedMcpConnection serverId="mcp-one" />
    </QueryClientProvider>,
  );
  const summary = await screen.findByText("Advanced");
  expect(summary.closest("details")?.open).toBe(false);
  expect(screen.getByRole("button", { name: "Replace" })).toBeTruthy();
  await user.click(summary);
  await user.click(
    screen.getByRole("combobox", { name: "Server instructions" }),
  );
  await user.click(
    await screen.findByRole("option", { name: "Reference data" }),
  );
  await user.click(screen.getByRole("combobox", { name: "Tool prefix" }));
  await user.click(
    await screen.findByRole("option", { name: "None (raw names)" }),
  );
  await user.click(screen.getByRole("button", { name: "Save connection" }));
  await waitFor(() =>
    expect(api.PUT).toHaveBeenCalledWith("/api/mcp/{server_id}/connection", {
      params: { path: { server_id: "mcp-one" } },
      body: {
        name: "One",
        expected_source_digest: view.source_digest,
        authority: "none",
        tool_prefix: false,
        transport: {
          ...view.transport,
          headers: {
            Authorization: { kind: "keep_saved" },
            Region: view.transport.headers.Region,
          },
        },
      },
    }),
  );
  expect(api.POST).not.toHaveBeenCalled();
});
it("retains the list and unsaved selection when refresh fails", async () => {
  setup();
  fireEvent.click(await screen.findByRole("button", { name: "Load tools" }));
  fireEvent.click(
    await screen.findByRole("checkbox", { name: "Enable fetch_content" }),
  );
  api.POST.mockRejectedValueOnce(new Error("Could not load tools"));
  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  await screen.findByText("Could not load tools");
  expect(
    screen
      .getByRole("checkbox", { name: "Enable fetch_content" })
      .getAttribute("aria-checked"),
  ).toBe("true");
  expect(
    screen.getByRole("checkbox", { name: "Enable transfer" }),
  ).toBeTruthy();
});

it("discovers before switching from all tools to a restricted selection", async () => {
  setup(new Map(), null);
  let finish!: (value: { data: typeof tools }) => void;
  api.POST.mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve;
    }),
  );
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("combobox", { name: "Available tools" }),
  );
  await user.click(
    await screen.findByRole("option", { name: "Selected tools" }),
  );
  await waitFor(() => expect(api.POST).toHaveBeenCalledTimes(1));
  expect(screen.getByRole("button", { name: "Save" })).toHaveProperty(
    "disabled",
    true,
  );
  expect(api.PUT).not.toHaveBeenCalled();
  finish({ data: tools });
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Save" })).toHaveProperty(
      "disabled",
      false,
    ),
  );
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(api.PUT).toHaveBeenCalledWith(
      "/api/mcp/{server_id}/tools",
      expect.objectContaining({
        body: {
          resource_digest: "a".repeat(64),
          tools: tools.map((tool) => tool.name),
        },
      }),
    ),
  );
});

it("keeps all tools enabled when discovery for selected mode fails", async () => {
  setup(new Map(), null);
  api.POST.mockRejectedValueOnce(new Error("Could not load tools"));
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("combobox", { name: "Available tools" }),
  );
  await user.click(
    await screen.findByRole("option", { name: "Selected tools" }),
  );
  await screen.findByText("Could not load tools");
  expect(
    screen.getByRole("combobox", { name: "Available tools" }).textContent,
  ).toContain("All tools");
  expect(screen.getByRole("button", { name: "Save" })).toHaveProperty(
    "disabled",
    true,
  );
  expect(api.PUT).not.toHaveBeenCalled();
});
