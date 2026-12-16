import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { ToolSearchSection } from "./tool-search";
import { buildDraftConfig, useAgentDraft } from "./draft";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      key.replace(/\{\{(\w+)\}\}/g, (_, name) =>
        String(values?.[name] ?? name),
      ),
  }),
}));
vi.mock("../toolsets", () => ({
  useToolsetCatalog: (connectionIds: string[]) => ({
    data: {
      discovery_sources: [
        ...Object.entries({
          computer: "Computer",
          browser: "Browser",
          files: "Files",
          shell: "Terminal",
          web: "Web",
          memory: "Memory",
          assets: "Asset",
        }).map(([id, display_name]) => ({
          kind: "capabilities",
          id,
          display_name,
          description: `${display_name} operations.`,
          group_name: id,
        })),
        {
          kind: "platform",
          id: "all",
          display_name: "Platform tools",
          description: "Platform operations.",
          group_name: null,
        },
        {
          kind: "platform",
          id: "execution",
          display_name: "Execution",
          description: "Execution operations.",
          group_name: "execution",
        },
        {
          kind: "connections",
          id: "all",
          display_name: "MCP tools",
          description: "Connection tools.",
          group_name: null,
        },
        {
          kind: "connections",
          id: "con_0123456789abcdef0123",
          display_name: "Knowledge",
          description: "Knowledge tools.",
          group_name: "conn-stable",
        },
        {
          kind: "connections",
          id: "con_abcdef0123456789abcd",
          display_name: "Team docs",
          description: "Team tools.",
          group_name: "conn-team",
        },
        ...connectionIds
          .filter((id) => id.startsWith("con_ffff"))
          .map((id) => ({
            kind: "connections",
            id,
            display_name: id,
            description: "MCP tools.",
            group_name: id,
          })),
      ],
      discovery_defaults: {
        capabilities: ["computer", "browser"],
        connections: true,
        exclude_connections: [],
        exclude_platform: false,
      },
      items: [
        ...Object.entries({
          computer: "Computer",
          browser: "Browser",
          files: "Files",
          shell: "Terminal",
          web: "Web",
          memory: "Memory",
          assets: "Asset",
        }).map(([key, display_name]) => ({
          key,
          display_name,
          description: `${display_name} operations.`,
          default_enabled: key === "files",
          tools: [{ key: "use", default_enabled: true }],
        })),
        {
          key: "execution",
          default_enabled: false,
          platform: true,
          tools: [{ key: "get_trace", default_enabled: true }],
        },
      ],
    },
  }),
}));
afterEach(cleanup);
const id = "con_0123456789abcdef0123";

it("preserves custom grouping behind a disclosure", async () => {
  const submit = vi.fn();
  function Editor() {
    const draft = useAgentDraft({
      model: "test",
      connection_tools: [{ connection_id: id }],
      tool_search: { groups: {} },
    });
    return (
      <>
        <ToolSearchSection draft={draft} readOnly={false} />
        <button
          onClick={() => {
            const result = buildDraftConfig(draft, undefined, (key) => key);
            if (result.ok) submit(result.config);
          }}
        >
          Save
        </button>
      </>
    );
  }
  const user = userEvent.setup();
  render(<Editor />);
  expect(screen.queryByRole("button", { name: "Add group" })).toBeNull();
  await user.click(screen.getByRole("button", { name: /Advanced grouping/ }));
  await user.click(screen.getByRole("button", { name: "Add group" }));
  fireEvent.change(screen.getByLabelText("Group name"), {
    target: { value: "knowledge" },
  });
  fireEvent.change(screen.getByLabelText("Group description"), {
    target: { value: "Search team knowledge" },
  });
  await user.click(screen.getByRole("checkbox", { name: "Knowledge" }));
  await user.click(screen.getByRole("checkbox", { name: "Files" }));
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(submit).toHaveBeenCalledWith(
    expect.objectContaining({
      connection_tools: [{ connection_id: id, tool_prefix: false }],
      tool_search: {
        config: { mode: "proxy" },
        groups: {
          knowledge: {
            description: "Search team knowledge",
            connections: [id],
            capabilities: ["files"],
            plugins: [],
            platform: false,
          },
        },
      },
    }),
  );
});

it("hides unselected disabled platform groups and shows dormant saved membership", async () => {
  function Editor({ saved }: { saved: boolean }) {
    const draft = useAgentDraft({
      model: "test",
      tool_search: {
        config: { mode: "proxy" },
        groups: {
          tools: {
            description: "Tools",
            platform_groups: saved ? ["execution"] : [],
          },
        },
      },
    });
    return <ToolSearchSection draft={draft} readOnly={false} />;
  }
  const { rerender } = render(<Editor key="new" saved={false} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: /Advanced grouping/ }));
  await user.click(screen.getByRole("button", { name: /^tools/ }));
  expect(screen.queryByRole("checkbox", { name: /Execution/ })).toBeNull();
  rerender(<Editor key="saved" saved />);
  await user.click(screen.getByRole("button", { name: /Advanced grouping/ }));
  await user.click(screen.getByRole("button", { name: /^tools/ }));
  const source = screen.getByRole("checkbox", {
    name: /Execution.*No enabled tools/,
  });
  expect(source.getAttribute("aria-checked")).toBe("true");
  await user.click(source);
  expect(screen.queryByRole("checkbox", { name: /Execution/ })).toBeNull();
});

it("enables automatic discovery in one choice and saves without opening groups", async () => {
  const submit = vi.fn();
  function Editor() {
    const draft = useAgentDraft({
      model: "test",
      connection_tools: [{ connection_id: id }],
      toolsets: { execution: { enabled: true } },
    });
    return (
      <>
        <ToolSearchSection draft={draft} readOnly={false} />
        <button
          onClick={() =>
            submit(buildDraftConfig(draft, undefined, (key) => key))
          }
        >
          Save
        </button>
      </>
    );
  }
  const user = userEvent.setup();
  render(<Editor />);
  await user.hover(
    screen.getByRole("button", { name: "About tool availability" }),
  );
  expect(
    await screen.findByText(/reads their parameters when needed/),
  ).toBeTruthy();
  await user.unhover(
    screen.getByRole("button", { name: "About tool availability" }),
  );
  await user.click(screen.getByRole("combobox", { name: "Mode" }));
  await user.click(
    await screen.findByRole("option", { name: "Discover tools on demand" }),
  );
  expect(screen.queryByRole("button", { name: "Add group" })).toBeNull();
  expect(screen.queryByLabelText("Group name")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(submit).toHaveBeenLastCalledWith(
    expect.objectContaining({
      ok: true,
      config: expect.objectContaining({
        tool_search: { config: { mode: "proxy" }, automatic: {} },
      }),
    }),
  );
  for (const name of ["Computer", "Browser", "Platform tools", "MCP tools"]) {
    expect(
      screen.getByRole("button", { name: `Provide ${name} directly` }),
    ).toBeTruthy();
  }
  expect(
    screen.queryByRole("button", { name: "Provide Files directly" }),
  ).toBeNull();
  await user.click(screen.getByRole("button", { name: "Add tool source" }));
  await user.click(await screen.findByRole("menuitem", { name: "Files" }));
  await user.click(
    screen.getByRole("button", { name: "Provide Computer directly" }),
  );
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(submit).toHaveBeenLastCalledWith(
    expect.objectContaining({
      ok: true,
      config: expect.objectContaining({
        tool_search: {
          config: { mode: "proxy" },
          automatic: { capabilities: ["browser", "files"] },
        },
      }),
    }),
  );
  await user.click(screen.getByRole("button", { name: /Advanced grouping/ }));
  await user.click(screen.getByRole("combobox", { name: "Grouping" }));
  await user.click(
    await screen.findByRole("option", { name: "Custom groups" }),
  );
  expect(screen.queryByLabelText("Group name")).toBeNull();
  await user.click(screen.getByRole("button", { name: /^files Files/ }));
  expect(screen.getByLabelText("Group name")).toHaveProperty("value", "files");
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(submit).toHaveBeenLastCalledWith(
    expect.objectContaining({
      ok: true,
      config: expect.objectContaining({
        tool_search: {
          config: { mode: "proxy" },
          groups: {
            browser: {
              description: "Browser operations.",
              capabilities: ["browser"],
            },
            files: {
              description: "Files operations.",
              capabilities: ["files"],
            },
            execution: {
              description: "Execution operations.",
              platform_groups: ["execution"],
            },
            "conn-stable": {
              description: "Knowledge tools.",
              connections: [id],
            },
          },
        },
      }),
    }),
  );
});

it("keeps automatic grouping when conversion would exceed the custom group limit", async () => {
  function Editor() {
    const draft = useAgentDraft({
      model: "test",
      toolsets: { execution: { enabled: true } },
      connection_tools: Array.from({ length: 126 }, (_, index) => ({
        connection_id: `con_ffff${index.toString(16).padStart(16, "0")}`,
      })),
      tool_search: { automatic: {} },
    });
    return <ToolSearchSection draft={draft} readOnly={false} />;
  }
  const user = userEvent.setup();
  render(<Editor />);
  await user.click(screen.getByRole("button", { name: /Advanced grouping/ }));
  expect(screen.getByText("Use at most 128 custom tool groups.")).toBeTruthy();
  await user.click(screen.getByRole("combobox", { name: "Grouping" }));
  const custom = await screen.findByRole("option", { name: "Custom groups" });
  expect(custom.getAttribute("aria-disabled")).toBe("true");
});

it("shows empty discovery and reveals invalid custom fields without changing read-only drafts", async () => {
  function Editor({ error }: { error?: Error }) {
    const draft = useAgentDraft({
      model: "test",
      tool_search: { groups: { empty: { description: "Empty" } } },
    });
    return (
      <>
        <ToolSearchSection
          draft={draft}

          readOnly
          error={error}
        />
        <span>{draft.dirty ? "Changed" : "Saved"}</span>
      </>
    );
  }
  const { rerender } = render(<Editor />);
  expect(screen.getByRole("status").textContent).toContain(
    "No sources selected",
  );
  expect(screen.queryByLabelText("Group name")).toBeNull();
  rerender(<Editor error={new Error("Select a source")} />);
  expect(screen.getByLabelText("Group name").textContent).toContain("empty");
  expect(screen.queryByRole("textbox", { name: "Group name" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Add group" })).toBeNull();
  expect(screen.getByText("Saved")).toBeTruthy();
});

it("edits individual connection exclusions under advanced grouping and keeps them across category toggles", async () => {
  const submit = vi.fn();
  const excludedId = "con_abcdef0123456789abcd";
  function Editor() {
    const draft = useAgentDraft({
      model: "test",
      connection_tools: [{ connection_id: id }, { connection_id: excludedId }],
      tool_search: { automatic: { exclude_connections: [excludedId] } },
    });
    return (
      <>
        <ToolSearchSection draft={draft} readOnly={false} />
        <button
          onClick={() =>
            submit(buildDraftConfig(draft, undefined, (key) => key))
          }
        >
          Save
        </button>
      </>
    );
  }
  const user = userEvent.setup();
  render(<Editor />);
  expect(screen.getAllByText("1 of 2 connections")).toHaveLength(1);
  expect(
    screen.getByText("Platform tools").parentElement?.textContent,
  ).toContain("Not enabled");
  expect(screen.queryByRole("checkbox", { name: "Team docs" })).toBeNull();
  await user.click(screen.getByRole("button", { name: /Advanced grouping/ }));
  expect(
    screen
      .getByRole("checkbox", { name: "Knowledge" })
      .getAttribute("aria-checked"),
  ).toBe("true");
  expect(
    screen
      .getByRole("checkbox", { name: "Team docs" })
      .getAttribute("aria-checked"),
  ).toBe("false");
  await user.click(
    screen.getByRole("button", { name: "Provide MCP tools directly" }),
  );
  await user.click(screen.getByRole("button", { name: "Add tool source" }));
  await user.click(await screen.findByRole("menuitem", { name: "MCP tools" }));
  expect(
    screen
      .getByRole("checkbox", { name: "Team docs" })
      .getAttribute("aria-checked"),
  ).toBe("false");
  await user.click(screen.getByRole("checkbox", { name: "Team docs" }));
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(submit).toHaveBeenLastCalledWith(
    expect.objectContaining({
      ok: true,
      config: expect.objectContaining({
        tool_search: {
          config: { mode: "proxy" },
          automatic: { connections: true, exclude_connections: [] },
        },
      }),
    }),
  );
});

it("edits native discovery without grouping and preserves selections across mode switches", async () => {
  const submit = vi.fn();
  function Editor() {
    const draft = useAgentDraft({
      model: "test",
      connection_tools: [{ connection_id: id }],
      tool_search: { mode: "native", sources: {} },
    });
    return (
      <>
        <ToolSearchSection draft={draft} readOnly={false} />
        <button
          onClick={() => {
            const result = buildDraftConfig(draft, undefined, (key) => key);
            if (result.ok) submit(result.config);
          }}
        >
          Save
        </button>
      </>
    );
  }
  const user = userEvent.setup();
  render(<Editor />);
  expect(
    screen.queryByRole("button", { name: /Advanced grouping/ }),
  ).toBeNull();
  await user.click(screen.getByRole("checkbox", { name: "Knowledge" }));
  await user.click(screen.getByRole("button", { name: "Add tool source" }));
  await user.click(await screen.findByRole("menuitem", { name: "Files" }));
  await user.click(screen.getByRole("combobox", { name: "Mode" }));
  await user.click(
    await screen.findByRole("option", { name: "Discover tools on demand" }),
  );
  expect(
    screen.getByRole("button", { name: /Advanced grouping/ }),
  ).toBeTruthy();
  await user.click(screen.getByRole("combobox", { name: "Mode" }));
  await user.click(
    await screen.findByRole("option", { name: "Native tool discovery" }),
  );
  expect(
    screen.queryByRole("button", { name: /Advanced grouping/ }),
  ).toBeNull();
  expect(
    screen
      .getByRole("checkbox", { name: "Knowledge" })
      .getAttribute("aria-checked"),
  ).toBe("false");
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(submit.mock.calls[0][0].tool_search).toEqual({
    mode: "native",
    sources: {
      capabilities: ["computer", "browser", "files"],
      exclude_connections: [id],
    },
  });
});
