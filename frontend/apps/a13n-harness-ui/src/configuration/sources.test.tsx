// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { parse } from "yaml";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { TransportContext } from "../transport/context";
import type { Transport } from "../transport/client";
import { SourceDocument, SourcesPage } from "./sources";
import { i18n } from "../i18n";
import { DraftContext, type SourceDraft } from "./drafts";

vi.mock("./editor", () => ({ SourceEditor: () => null }));
vi.mock(import("./fields"), async (importOriginal) => {
  const { useEffect } = await import("react");
  const { ResourceFields } = await importOriginal();
  return {
    ResourceFields: ({ onReady, ...props }) => {
      useEffect(() => onReady?.(true), [onReady]);
      return props.group === "agents" ? <ResourceFields {...props} /> : <></>;
    },
  };
});
afterEach(cleanup);

it("retains unsaved configuration on cancel and navigates only after confirmed discard", async () => {
  const path = "models/new.yaml";
  const draft: SourceDraft = {
    content: "name: My unsaved model\n",
    base: null,
    digest: null,
    replacement: false,
  };
  const drafts = new Map([[path, draft]]);
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={queries}>
      <TransportContext value={{ client: {} } as Transport}>
        <DraftContext value={drafts}>
          <MemoryRouter initialEntries={["/settings/source"]}>
            <Routes>
              <Route
                path="/settings/source"
                element={<SourceDocument path={path} isNew />}
              />
              <Route path="/settings/resources" element={<h1>Resources</h1>} />
            </Routes>
          </MemoryRouter>
        </DraftContext>
      </TransportContext>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  let dialog = await screen.findByRole("dialog", {
    name: "Discard draft?",
  });
  expect(dialog.textContent).toContain(path);
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(drafts.get(path)).toBe(draft);
  expect(screen.queryByRole("heading", { name: "Resources" })).toBeNull();
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  dialog = await screen.findByRole("dialog", {
    name: "Discard draft?",
  });
  await user.click(
    within(dialog).getByRole("button", { name: "Discard draft" }),
  );
  await screen.findByRole("heading", { name: "Resources" });
  expect(drafts.has(path)).toBe(false);
});

function mountEditor(
  kind: string,
  isNew = true,
  upgrade?: {
    content: string;
    capabilities: {
      capability: string;
      configuration: Record<string, unknown>;
    }[];
  },
) {
  const path = kind === "root" ? "config.yaml" : `${kind}s/${kind}-one.yaml`;
  const content =
    upgrade?.content ??
    (kind === "root"
      ? 'schema_version: "1"\n'
      : `kind: ${kind}\nid: ${kind}-one\nname: Example\ncustom: keep\n`);
  const drafts = new Map<string, SourceDraft>([
    [
      path,
      {
        content,
        base: isNew ? null : content,
        digest: isNew ? null : "original",
        replacement: isNew,
      },
    ],
  ]);
  if (upgrade) drafts.clear();
  const client = {
    GET: vi.fn(async (requestPath) => ({
      data:
        requestPath === "/api/configuration/sources"
          ? { sources: [] }
          : requestPath === "/api/selectors"
            ? { agents: [], models: [], environments: [] }
            : requestPath === "/api/catalog"
              ? []
              : {
                  content,
                  writable: true,
                  content_available: true,
                  source_digest: "original",
                  resource_kind: kind,
                  upgraded_capabilities: upgrade?.capabilities,
                },
    })),
    POST: vi.fn(async () => ({ data: {} })),
    PUT: vi.fn(
      async (_path: string, _request: { body: { content: string } }) => ({
        data: { source_digest: "saved" },
      }),
    ),
  };
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <TransportContext value={{ client } as unknown as Transport}>
        <DraftContext value={drafts}>
          <MemoryRouter>
            <SourceDocument
              path={path}
              isNew={isNew}
              group={kind === "root" ? "agents" : undefined}
            />
          </MemoryRouter>
        </DraftContext>
      </TransportContext>
    </QueryClientProvider>,
  );
  return { client, drafts, path, content, user: userEvent.setup() };
}

it("creates a model directly without requiring a separate validation step", async () => {
  const { client, drafts, path, content, user } = mountEditor("model");
  expect(screen.getByRole("heading", { name: "Add model" })).toBeTruthy();
  expect(
    screen.getByText("Advanced configuration").closest("details")?.open,
  ).toBe(false);
  await user.click(screen.getByRole("button", { name: "Create" }));
  await waitFor(() => expect(drafts.get(path)?.base).toBe(content));
  expect(client.PUT).toHaveBeenCalledWith(
    "/api/configuration/sources/{relative_path}",
    {
      params: { path: { relative_path: path } },
      body: { content },
    },
  );
  expect(client.POST).not.toHaveBeenCalled();
  expect(drafts.get(path)?.digest).toBe("saved");
  expect(screen.getByRole("status").textContent).toBe("Saved");
});

it("blocks saving the last valid YAML while a duration draft is invalid", async () => {
  const { client, user } = mountEditor("root", false);
  const wait = await screen.findByRole<HTMLInputElement>("spinbutton", {
    name: "Foreground wait",
  });
  fireEvent.input(wait, { target: { value: "6" } });
  fireEvent.input(wait, { target: { value: "-1" } });
  const invalid = vi.fn();
  wait.addEventListener("invalid", invalid);
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(invalid).toHaveBeenCalled();
  expect(wait.value).toBe("-1");
  expect(client.PUT).not.toHaveBeenCalled();

  fireEvent.paste(wait, { clipboardData: { getData: () => "0.5m" } });
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(client.PUT).toHaveBeenCalledTimes(1));
  expect(client.PUT.mock.calls[0][1].body.content).toContain(
    "foreground_wait_seconds: 30",
  );
});

it("checks without saving and keeps a rejected draft available for repair", async () => {
  const { client, drafts, path, content, user } = mountEditor("model");
  await user.click(screen.getByText("Advanced configuration"));
  await user.click(screen.getByRole("button", { name: "Check settings" }));
  await screen.findByText("Configuration valid - not saved");
  expect(client.POST).toHaveBeenCalledWith("/api/configuration/validate", {
    params: { query: { path } },
    body: { content },
  });
  expect(client.PUT).not.toHaveBeenCalled();
  expect(drafts.get(path)?.base).toBeNull();
  client.PUT.mockRejectedValueOnce(new Error("Invalid configuration"));
  await user.click(screen.getByRole("button", { name: "Create" }));
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Invalid configuration",
  );
  expect(drafts.get(path)?.content).toBe(content);
  expect(drafts.get(path)?.base).toBeNull();
});

it("confirms cancelling an existing edit and restores the saved content without publishing", async () => {
  const { client, drafts, path, content, user } = mountEditor("agent", false);
  await screen.findByRole("heading", { name: "Example" });
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  await user.click(await screen.findByText("Advanced configuration"));
  const id = screen.getByRole("textbox", { name: "ID" });
  await user.clear(id);
  await user.type(id, "agent-edited");
  expect(drafts.get(path)?.content).toContain("custom: keep");
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  let dialog = await screen.findByRole("dialog", {
    name: "Discard this local draft?",
  });
  await user.click(
    within(dialog).getByRole("button", { name: "Keep editing" }),
  );
  expect(drafts.get(path)?.content).toContain("agent-edited");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  dialog = await screen.findByRole("dialog", {
    name: "Discard this local draft?",
  });
  await user.click(
    within(dialog).getByRole("button", { name: "Reload saved" }),
  );
  expect(drafts.get(path)?.content).toBe(content);
  expect(client.PUT).not.toHaveBeenCalled();
  expect(client.POST).not.toHaveBeenCalled();
});

it("localizes known source types while keeping paths and search across language changes", async () => {
  const queries = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity } },
  });
  queries.setQueryData(["sources"], {
    sources: [
      {
        relative_path: "models/custom.yaml",
        resource_kind: "model",
        resource_ids: ["model-custom"],
        writable: true,
        content_available: true,
      },
    ],
  });
  queries.setQueryData(["selectors"], {
    models: [{ model_id: "model-custom", name: "Custom Provider" }],
  });
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={queries}>
      <TransportContext value={{ client: {} } as Transport}>
        <DraftContext value={new Map()}>
          <MemoryRouter>
            <SourcesPage />
          </MemoryRouter>
        </DraftContext>
      </TransportContext>
    </QueryClientProvider>,
  );
  try {
    expect(screen.getByText("model")).toBeTruthy();
    const search = screen.getByRole("searchbox", {
      name: "Search configuration files",
    });
    await user.type(search, "custom");
    await act(async () => {
      await i18n.changeLanguage("zh-CN");
    });
    expect(screen.getByText("模型")).toBeTruthy();
    expect(screen.getByText("models/custom.yaml")).toBeTruthy();
    expect(
      (
        screen.getByRole("searchbox", {
          name: "搜索配置文件",
        }) as HTMLInputElement
      ).value,
    ).toBe("custom");
  } finally {
    await act(async () => {
      await i18n.changeLanguage("en");
    });
    queries.clear();
  }
});

it("opens upgraded legacy Web YAML clean, discards edits, and writes the canonical route on save", async () => {
  const capabilities = [
    {
      capability: "web",
      configuration: {
        search: { backends: ["native", "default"] },
        scrape: { backends: ["default"] },
      },
    },
  ];
  const { client, drafts, path, user } = mountEditor("agent", false, {
    content:
      "kind: agent\nid: agent-one\nname: Example\ncapabilities:\n  - capability: web\n    configuration: {search: {mode: auto}}\n",
    capabilities,
  });
  await screen.findByRole("heading", { name: "Example" });
  expect(screen.queryByText("Unsaved changes")).toBeNull();
  expect(drafts.get(path)?.digest).toBe("original");
  await user.click(screen.getByText("Advanced configuration"));
  await user.type(screen.getByRole("textbox", { name: "ID" }), "-discarded");
  expect(screen.getByText("Unsaved changes")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await user.click(
    within(await screen.findByRole("dialog")).getByRole("button", {
      name: "Reload saved",
    }),
  );
  expect(screen.queryByText("Unsaved changes")).toBeNull();
  expect(client.PUT).not.toHaveBeenCalled();
  await user.type(screen.getByRole("textbox", { name: "ID" }), "-saved");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(drafts.get(path)?.digest).toBe("saved"));
  const request = client.PUT.mock.calls[0] as unknown as [
    string,
    { body: { content: string } },
  ];
  expect(parse(request[1].body.content)).toMatchObject({
    id: "agent-one-saved",
    capabilities,
  });
});
