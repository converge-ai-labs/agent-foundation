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
import { Link, MemoryRouter, Route, Routes } from "react-router";
import { DraftContext, DraftStore, hasAnyDirtyDrafts } from "./drafts";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn(), PUT: vi.fn() }));
vi.mock("../transport/context", () => ({
  useTransport: () => ({ client: api }),
}));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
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
const connection = {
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

function setupConnection() {
  const drafts = new DraftStore();
  const client = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity } },
  });
  api.GET.mockResolvedValue({ data: connection });
  api.PUT.mockResolvedValue({ data: {} });
  render(
    <DraftContext.Provider value={drafts}>
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <Link to="/chat">Chat</Link>
          <Link to="/">Settings</Link>
          <Routes>
            <Route
              path="/"
              element={<SavedMcpConnection serverId="mcp-one" />}
            />
            <Route path="/chat" element={<p>Conversation</p>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </DraftContext.Provider>,
  );
  return drafts;
}

it.each(["Save connection", "Discard"])(
  "keeps URL and replacement headers in tab memory across navigation until %s",
  async (action) => {
    const storage = vi.spyOn(Storage.prototype, "setItem");
    const user = userEvent.setup();
    const drafts = setupConnection();
    const url = "https://edited.example.org";
    const value = "replacement-for-test";
    fireEvent.change(await screen.findByLabelText("Server URL"), {
      target: { value: url },
    });
    await user.click(screen.getByRole("button", { name: "Replace" }));
    fireEvent.change(screen.getByLabelText("Authorization"), {
      target: { value },
    });
    await user.click(screen.getByText("Chat"));
    expect(screen.queryByLabelText("Server URL")).toBeNull();
    expect(hasAnyDirtyDrafts(drafts)).toBe(true);
    await user.click(screen.getByText("Settings"));
    expect(screen.getByLabelText("Server URL")).toHaveProperty("value", url);
    expect(screen.getByLabelText("Authorization")).toHaveProperty(
      "value",
      value,
    );
    await user.click(screen.getByRole("button", { name: action }));
    await waitFor(() => expect(hasAnyDirtyDrafts(drafts)).toBe(false));
    if (action === "Save connection") {
      expect(api.PUT.mock.calls[0][1].body).toMatchObject({
        expected_source_digest: connection.source_digest,
        transport: {
          url,
          headers: { Authorization: { kind: "value", value } },
        },
      });
    } else expect(api.PUT).not.toHaveBeenCalled();
    await user.click(screen.getByText("Chat"));
    await user.click(screen.getByText("Settings"));
    expect(await screen.findByRole("button", { name: "Replace" })).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Save connection" }),
    ).toBeNull();
    expect(storage).not.toHaveBeenCalled();
  },
);

it("preserves a stale connection without silently rebasing it when returning", async () => {
  const user = userEvent.setup();
  const drafts = setupConnection();
  const url = "https://edited.example.org";
  fireEvent.change(await screen.findByLabelText("Server URL"), {
    target: { value: url },
  });
  await user.click(screen.getByText("Chat"));
  api.GET.mockResolvedValue({
    data: {
      ...connection,
      source_digest: "b".repeat(64),
      transport: { ...connection.transport, url: "https://new.example.org" },
    },
  });
  await user.click(screen.getByText("Settings"));
  await screen.findByText(/Saved settings changed/);
  expect(screen.getByLabelText("Server URL")).toHaveProperty("value", url);
  expect(
    screen.getByRole("button", { name: "Save connection" }),
  ).toHaveProperty("disabled", true);
  fireEvent.keyDown(screen.getByLabelText("Server URL"), {
    key: "s",
    ctrlKey: true,
  });
  expect(api.PUT).not.toHaveBeenCalled();
  await user.click(
    screen.getByRole("button", { name: "Reload saved settings" }),
  );
  expect(screen.getByLabelText("Server URL")).toHaveProperty(
    "value",
    "https://new.example.org",
  );
  expect(hasAnyDirtyDrafts(drafts)).toBe(false);
});

it("keeps write-only headers when changing authority and prefix without discovery", async () => {
  const user = userEvent.setup();
  setupConnection();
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
        expected_source_digest: connection.source_digest,
        authority: "none",
        tool_prefix: false,
        transport: {
          ...connection.transport,
          headers: {
            Authorization: { kind: "keep_saved" },
            Region: connection.transport.headers.Region,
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
