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
import { SourceDocument, SourcePage, SourcesPage } from "./sources";
import { i18n } from "../i18n";
import { DraftContext, type SourceDraft } from "./drafts";

vi.mock(import("./editor"), () => ({
  SourceEditor: ({ value, onChange, readOnly }) => (
    <textarea
      aria-label="YAML source"
      value={value}
      readOnly={readOnly}
      onChange={(event) => onChange?.(event.target.value)}
    />
  ),
}));
vi.mock(import("./fields"), async (importOriginal) => {
  const { useEffect } = await import("react");
  const { ResourceFields } = await importOriginal();
  return {
    ResourceFields: ({ onReady, ...props }) => {
      useEffect(() => onReady?.(true), [onReady]);
      return props.group === "agents" ||
        props.source.includes("kind: acp_agent") ||
        props.source.includes("kind: project") ? (
        <ResourceFields {...props} />
      ) : (
        <></>
      );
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
              <Route path="/settings/models" element={<h1>Models</h1>} />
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
  expect(screen.queryByRole("heading", { name: "Models" })).toBeNull();
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  dialog = await screen.findByRole("dialog", {
    name: "Discard draft?",
  });
  await user.click(
    within(dialog).getByRole("button", { name: "Discard draft" }),
  );
  await screen.findByRole("heading", { name: "Models" });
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
      : `kind: ${kind}\nid: ${kind}-one\nname: Example\ncustom: keep\n${kind === "project" ? "roots: [{ path: /work/original }]\n" : ""}`);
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
  let confirmed = {
    content,
    writable: true,
    content_available: true,
    source_digest: "original",
    resource_kind: kind,
    upgraded_capabilities: upgrade?.capabilities,
  };
  const getSource = vi.fn(async () => confirmed);
  const client = {
    GET: vi.fn(async (requestPath: string) => ({
      data:
        requestPath === "/api/configuration/sources"
          ? { sources: [] }
          : requestPath === "/api/selectors"
            ? { agents: [], models: [], environments: [] }
            : requestPath === "/api/catalog"
              ? []
              : requestPath === "/api/configuration/sources/{relative_path}"
                ? await getSource()
                : {},
    })),
    POST: vi.fn(async () => ({ data: {} })),
    PUT: vi.fn(
      async (_path: string, request: { body: { content: string } }) => {
        confirmed = {
          ...confirmed,
          content: request.body.content,
          source_digest: "saved",
          upgraded_capabilities: undefined,
        };
        return { data: { source_digest: "saved" } };
      },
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
  return { client, getSource, drafts, path, content, user: userEvent.setup() };
}

it("creates a model directly without requiring a separate validation step", async () => {
  const { client, drafts, path, content, user } = mountEditor("model");
  expect(screen.getByRole("heading", { name: "Add model" })).toBeTruthy();
  expect(
    screen
      .getByRole("tab", { name: "Connection" })
      .getAttribute("aria-selected"),
  ).toBe("true");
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
  expect(screen.getByText("Saved")).toBeTruthy();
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

it.each(["Mod+S", "Save"])(
  "commits a focused folder edit before %s reads the draft",
  async (action) => {
    const { client, user } = mountEditor("project", false);
    await user.click(
      await screen.findByRole("button", { name: "Edit directory 1" }),
    );
    const folder = screen.getByRole("textbox", { name: "Server directory" });
    await user.clear(folder);
    await user.type(folder, "/work/new");
    expect(document.activeElement).toBe(folder);
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toHaveProperty("disabled", false);
    if (action === "Mod+S")
      fireEvent.keyDown(folder, { key: "s", ctrlKey: true });
    else await user.click(save);
    await waitFor(() => expect(client.PUT).toHaveBeenCalledTimes(1));
    expect(parse(client.PUT.mock.calls[0][1].body.content).roots).toEqual([
      { path: "/work/new" },
    ]);
  },
);

it("reports an invalid quantity on a clean saved draft from the YAML tab", async () => {
  const { client, drafts, path, content, user } = mountEditor("root", false);
  const wait = await screen.findByRole<HTMLInputElement>("spinbutton", {
    name: "Foreground wait",
  });
  fireEvent.input(wait, { target: { value: "-1" } });
  expect(drafts.get(path)?.content).toBe(content);
  expect(screen.getByRole("button", { name: "Save" })).toHaveProperty(
    "disabled",
    false,
  );
  await user.click(screen.getByRole("tab", { name: "YAML" }));
  const report = vi.spyOn(wait, "reportValidity");
  fireEvent.keyDown(screen.getByRole("tab", { name: "YAML", selected: true }), {
    key: "s",
    ctrlKey: true,
  });
  expect(
    screen.getByRole("tab", { name: "Settings", selected: true }),
  ).toBeTruthy();
  expect(report).toHaveBeenCalledTimes(1);
  report.mockRestore();
  expect(client.PUT).not.toHaveBeenCalled();
});

it("uses the confirmed save during a slow and failed source refetch", async () => {
  const { drafts, path, user, getSource } = mountEditor("agent", false);
  await user.click(await screen.findByRole("tab", { name: "YAML" }));
  const id = screen.getByRole("textbox", { name: "ID" });
  await user.type(id, "-saved");
  let rejectRefresh!: (error: Error) => void;
  getSource.mockImplementationOnce(
    () =>
      new Promise((_resolve, reject) => {
        rejectRefresh = reject;
      }),
  );
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(rejectRefresh).toBeTypeOf("function"));
  expect(drafts.get(path)?.digest).toBe("saved");
  expect(screen.queryByText(/This file changed elsewhere/)).toBeNull();
  rejectRefresh(new Error("Source refresh failed"));
  await screen.findByText("Source refresh failed");
  expect(screen.queryByText(/This file changed elsewhere/)).toBeNull();
  await user.type(id, "-discarded");
  await user.click(screen.getByRole("button", { name: "Discard" }));
  await user.click(
    within(await screen.findByRole("dialog")).getByRole("button", {
      name: "Discard",
    }),
  );
  expect(drafts.get(path)?.content).toContain("id: agent-one-saved");
  expect(drafts.get(path)?.content).not.toContain("-discarded");
});

it("returns to the invalid quantity tab and uses the same save command for Mod+S", async () => {
  const { client, user } = mountEditor("root", false);
  const wait = await screen.findByRole<HTMLInputElement>("spinbutton", {
    name: "Foreground wait",
  });
  fireEvent.input(wait, { target: { value: "6" } });
  fireEvent.input(wait, { target: { value: "-1" } });
  const invalid = vi.fn();
  wait.addEventListener("invalid", invalid);
  await user.click(screen.getByRole("tab", { name: "YAML" }));
  const yaml = screen.getByRole("tab", { name: "YAML", selected: true });
  fireEvent.keyDown(yaml, { key: "s", ctrlKey: true });
  expect(
    screen.getByRole("tab", { name: "Settings", selected: true }),
  ).toBeTruthy();
  expect(invalid).toHaveBeenCalled();
  expect(client.PUT).not.toHaveBeenCalled();

  fireEvent.input(wait, { target: { value: "9" } });
  fireEvent.keyDown(wait, { key: "s", ctrlKey: true, repeat: true });
  expect(client.PUT).not.toHaveBeenCalled();
  fireEvent.keyDown(wait, { key: "s", ctrlKey: true });
  await waitFor(() => expect(client.PUT).toHaveBeenCalledTimes(1));
  expect(client.PUT.mock.calls[0][1].body.content).toContain(
    "foreground_wait_seconds: 9",
  );
});

it("keeps the YAML editor active when repairing syntax", async () => {
  mountEditor("agent", false, {
    content: "kind: agent\ncapabilities: [",
    capabilities: [],
  });
  await screen.findByRole("tab", { name: "YAML", selected: true });
  const yaml = screen.getByRole("textbox", { name: "YAML source" });
  fireEvent.change(yaml, {
    target: { value: "kind: agent\ncapabilities: []\n" },
  });
  expect(
    screen.getByRole("tab", { name: "YAML", selected: true }),
  ).toBeTruthy();
  expect(screen.getByRole("textbox", { name: "YAML source" })).toBe(yaml);
});

it("checks without saving and keeps a rejected draft available for repair", async () => {
  const { client, drafts, path, content, user } = mountEditor("model");
  await user.click(screen.getByRole("tab", { name: "YAML" }));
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
  expect(await screen.findByRole("button", { name: "Save" })).toHaveProperty(
    "disabled",
    true,
  );
  await user.click(screen.getByRole("tab", { name: "YAML" }));
  const id = screen.getByRole("textbox", { name: "ID" });
  await user.clear(id);
  await user.type(id, "agent-edited");
  expect(drafts.get(path)?.content).toContain("custom: keep");
  await user.click(screen.getByRole("button", { name: "Discard" }));
  let dialog = await screen.findByRole("dialog", {
    name: "Discard this local draft?",
  });
  await user.click(
    within(dialog).getByRole("button", { name: "Keep editing" }),
  );
  expect(drafts.get(path)?.content).toContain("agent-edited");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await user.click(screen.getByRole("button", { name: "Discard" }));
  dialog = await screen.findByRole("dialog", {
    name: "Discard this local draft?",
  });
  await user.click(within(dialog).getByRole("button", { name: "Discard" }));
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
  await user.click(screen.getByRole("tab", { name: "YAML" }));
  await user.type(screen.getByRole("textbox", { name: "ID" }), "-discarded");
  expect(screen.getByText("Unsaved changes")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Discard" }));
  await user.click(
    within(await screen.findByRole("dialog")).getByRole("button", {
      name: "Discard",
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

function mountSavedAgent({
  kind,
  writable = true,
  contentAvailable = true,
  isNew = false,
}: {
  kind: "agent" | "acp_agent" | "model" | "project";
  writable?: boolean;
  contentAvailable?: boolean;
  isNew?: boolean;
}) {
  const prefix = kind === "acp_agent" ? "acp" : kind;
  const id = `${prefix}-original`;
  const path = `${kind}s/${id}.yaml`;
  const name =
    kind === "acp_agent" ? "1e3" : "|- # keep name comment\n  Example";
  const content = `schema_version: "1"\nkind: ${kind}\nid: ${id} # keep ID comment\nname: ${name}\n# Keep documentation\n${
    kind === "acp_agent"
      ? "preset: antigravity\ncommand: /fixture/agy\nargs: [] # CLI uses no arguments\ndefault_options:\n  model: 1e3\n  mode: false\n"
      : "description: Review changes.\n"
  }`;
  const old = {
    relative_path: path,
    content: contentAvailable ? content : null,
    writable,
    content_available: contentAvailable,
    resource_kind: kind,
    source_digest: "saved",
    resource_ids: [id],
  };
  const draft = { content, base: null, digest: null, replacement: true };
  const drafts = new Map<string, SourceDraft>(isNew ? [[path, draft]] : []);
  const queries = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false } },
  });
  const sources = {
    sources: [
      old,
      {
        ...old,
        relative_path: `${kind}s/noncanonical-filename.yaml`,
        resource_ids: [`${prefix}-aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa`],
      },
    ],
  };
  queries.setQueryData(["sources"], sources);
  if (!isNew) queries.setQueryData(["source", path], old);
  const client = {
    GET: vi.fn(
      async (
        endpoint: string,
        options?: { params: { path: { relative_path: string } } },
      ) => {
        if (endpoint === "/api/configuration/sources") return { data: sources };
        if (endpoint === "/api/configuration/sources/{relative_path}") {
          return {
            data: sources.sources.find(
              (source) =>
                source.relative_path === options?.params.path.relative_path,
            ),
          };
        }
        if (endpoint === "/api/selectors") {
          return {
            data: {
              agents: [],
              models: [],
              environments: [],
              mcp_servers: [],
              harness_plugins: [],
              environment_run_extensions: [],
            },
          };
        }
        return { data: [] };
      },
    ),
    POST: vi.fn(),
    PUT: vi.fn(
      async (
        _endpoint: string,
        options: {
          params: { path: { relative_path: string } };
          body: { content: string };
        },
      ) => {
        const created = {
          ...old,
          relative_path: options.params.path.relative_path,
          content: options.body.content,
          resource_ids: [parse(options.body.content).id],
          source_digest: "created",
        };
        sources.sources.push(created);
        return { data: created };
      },
    ),
  };
  render(
    <QueryClientProvider client={queries}>
      <TransportContext value={{ client } as unknown as Transport}>
        <DraftContext value={drafts}>
          <MemoryRouter
            initialEntries={[
              `/settings/source?path=${encodeURIComponent(path)}${isNew ? "&new=1" : ""}`,
            ]}
          >
            <Routes>
              <Route path="/settings/source" element={<SourcePage />} />
            </Routes>
          </MemoryRouter>
        </DraftContext>
      </TransportContext>
    </QueryClientProvider>,
  );
  return { client, drafts, path, content, prefix, user: userEvent.setup() };
}

it.each(["agent", "acp_agent"] as const)(
  "duplicates a saved %s into an independent draft before publishing",
  async (kind) => {
    const { client, drafts, path, content, prefix, user } = mountSavedAgent({
      kind,
    });
    const dirty = kind === "acp_agent";
    const draftCollision = `${kind}s/${prefix}-bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb.yaml`;
    drafts.set(draftCollision, {
      content: "unrelated draft",
      base: null,
      digest: null,
      replacement: true,
    });
    const ids = vi
      .spyOn(crypto, "randomUUID")
      .mockReturnValueOnce("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
      .mockReturnValueOnce("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
      .mockReturnValueOnce("cccccccc-cccc-4ccc-8ccc-cccccccccccc");
    try {
      if (dirty) {
        await user.click(await screen.findByRole("tab", { name: "YAML" }));
        fireEvent.change(screen.getByRole("textbox", { name: "YAML source" }), {
          target: { value: content.replace("/fixture/agy", "/unsaved/agy") },
        });
      }
      const before = drafts.get(path);
      await user.click(
        screen.getByRole("button", { name: "More configuration actions" }),
      );
      await user.click(
        screen.getByRole("menuitem", {
          name: dirty ? "Duplicate saved version" : "Duplicate",
        }),
      );
      const copyId = `${prefix}-cccccccc-cccc-4ccc-8ccc-cccccccccccc`;
      const copyPath = `${kind}s/${copyId}.yaml`;
      const copied = drafts.get(copyPath)!;
      expect(ids).toHaveBeenCalledTimes(3);
      expect(drafts.get(path)).toBe(before);
      expect(drafts.get(draftCollision)?.content).toBe("unrelated draft");
      expect(copied).toMatchObject({
        base: null,
        digest: null,
        replacement: true,
      });
      expect(copied.content).toContain("# keep ID comment");
      expect(copied.content).toContain("# Keep documentation");
      expect(copied.content).toContain(
        kind === "acp_agent"
          ? "default_options:\n  model: 1e3\n  mode: false\n"
          : 'name: "Example (copy)" # keep name comment\n',
      );
      expect(parse(copied.content)).toEqual({
        ...parse(content),
        id: copyId,
        name: kind === "acp_agent" ? "1e3 (copy)" : "Example (copy)",
      });
      expect(client.PUT).not.toHaveBeenCalled();
      expect(client.POST).not.toHaveBeenCalled();
      expect(client.GET.mock.calls.map(([endpoint]) => endpoint)).not.toContain(
        "/api/acp-agents/{agent_id}/options",
      );
      if (dirty) {
        expect(
          screen.getByText("Save this Agent to discover its session options."),
        ).toBeTruthy();
        expect(drafts.get(path)?.content).toContain("/unsaved/agy");
      }
      await user.click(screen.getByRole("button", { name: "Create" }));
      await waitFor(() =>
        expect(client.PUT).toHaveBeenCalledExactlyOnceWith(
          "/api/configuration/sources/{relative_path}",
          {
            params: { path: { relative_path: copyPath } },
            body: { content: copied.content },
          },
        ),
      );
    } finally {
      ids.mockRestore();
    }
  },
);

it.each(["model", "project"] as const)(
  "omits duplication for a saved %s",
  async (kind) => {
    const { user } = mountSavedAgent({ kind });
    await user.click(
      screen.getByRole("button", { name: "More configuration actions" }),
    );
    expect(screen.queryByRole("menuitem", { name: /Duplicate/ })).toBeNull();
  },
);

it.each([{ writable: false }, { isNew: true }, { contentAvailable: false }])(
  "omits duplication for an ineligible Agent source (%j)",
  async (flags) => {
    const { user } = mountSavedAgent({ kind: "agent", ...flags });
    const menu = screen.queryByRole("button", {
      name: "More configuration actions",
    });
    if (menu) await user.click(menu);
    expect(screen.queryByRole("menuitem", { name: /Duplicate/ })).toBeNull();
  },
);

it("shows and searches saved ACP profiles with the same name and preset", async () => {
  const queries = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity } },
  });
  const agents = [
    {
      agent_id: "acp-first",
      name: "Antigravity",
      kind: "acp_agent",
      preset: "antigravity",
      default_options: { model: "gemini-4-neon", thought_level: "high" },
    },
    {
      agent_id: "acp-second",
      name: "Antigravity",
      kind: "acp_agent",
      preset: "antigravity",
      default_options: { model: "claude-sonnet" },
    },
  ];
  queries.setQueryData(["selectors"], { agents });
  queries.setQueryData(["sources"], {
    sources: agents.map((agent) => ({
      relative_path: `acp_agents/${agent.agent_id}.yaml`,
      resource_kind: "acp_agent",
      resource_ids: [agent.agent_id],
      writable: true,
      content_available: true,
    })),
  });
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={queries}>
      <TransportContext value={{ client: {} } as Transport}>
        <MemoryRouter>
          <SourcesPage kinds={["agent", "acp_agent"]} title="Agents" />
        </MemoryRouter>
      </TransportContext>
    </QueryClientProvider>,
  );
  expect(
    screen.getByRole("link", { name: /Antigravity.*gemini-4-neon · high/ }),
  ).toBeTruthy();
  expect(
    screen.getByRole("link", { name: /Antigravity.*claude-sonnet/ }),
  ).toBeTruthy();
  await user.type(
    screen.getByRole("searchbox", { name: "Search agents" }),
    "claude",
  );
  expect(screen.queryByRole("link", { name: /gemini-4-neon/ })).toBeNull();
  expect(
    screen.getByRole("link", { name: /Antigravity.*claude-sonnet/ }),
  ).toBeTruthy();
});
