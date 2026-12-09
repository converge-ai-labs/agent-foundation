// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { i18n } from "../i18n";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { TransportContext } from "../transport/context";
import { ApiError, type Schema, type Transport } from "../transport/client";
import { ConversationConfiguration, ThreadSelections } from "./configuration";

vi.mock("../configuration/project-folders", () => ({
  ProjectFolders: ({
    roots,
    onChange,
  }: {
    roots: { path: string }[];
    onChange: (roots: { path: string }[]) => void;
  }) => (
    <>
      {roots.map(({ path }) => (
        <p key={path}>{path}</p>
      ))}
      <button
        type="button"
        onClick={() => onChange([{ path: "/updated" }, ...roots.slice(1)])}
      >
        Edit local folders
      </button>
    </>
  ),
}));
vi.mock("../configuration/environment-bindings", () => ({
  EnvironmentBindings: () => null,
  BindingSummary: () => null,
  DefaultWorkingDirectory: () => null,
}));
afterEach(cleanup);

const selectors = {
  agents: [
    { agent_id: "agent-one", kind: "agent", name: "Native assistant" },
    {
      agent_id: "acp-one",
      kind: "acp_agent",
      name: "External assistant",
      default_options: { model: "claude-sonnet" },
    },
  ],
  models: [{ model_id: "model-one", name: "Harness model" }],
  environments: [
    {
      profile_id: "environment-native",
      name: "Full Control",
      mode: "full-control",
    },
    { profile_id: "environment-sandbox", name: "Sandbox", mode: "sandbox" },
  ],
  harness_plugins: [{ resource_id: "plugin-one", name: "Metrics plugin" }],
  environment_run_extensions: [
    { resource_id: "extension-one", name: "Run monitor" },
  ],
  mcp_servers: [
    {
      resource_id: "mcp-one",
      name: "Tool server",
      source_path: "mcp/tool.yaml",
    },
  ],
};

const nativeConfiguration = {
  agent_source: { kind: "agent", id: "agent-one" },
  version: 3,
  default_model_id: "model-one",
  environment_profile_id: "environment-sandbox",
  local_roots: ["/workspace"],
  environment_bindings: [
    { alias: "remote", device_id: "device-one", working_directory: "/remote" },
  ],
  default_environment: "remote",
  harness_plugin_ids: ["plugin-one"],
} satisfies Schema<"ResolvedThreadConfiguration">;

function renderWithTransport(
  node: React.ReactNode,
  methods: Record<string, unknown>,
) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <TransportContext value={{ client: methods } as unknown as Transport}>
        <MemoryRouter>{node}</MemoryRouter>
      </TransportContext>
    </QueryClientProvider>,
  );
}

it("repairs incompatible environments and drops the model override on a native-to-ACP switch without overwriting saved plugins", async () => {
  const get = vi.fn(async (path: string) => ({
    data:
      path === "/api/selectors"
        ? selectors
        : path === "/api/projects"
          ? []
          : {},
  }));
  const patch = vi.fn(
    async (
      _path: string,
      { body }: { body: { patch: Schema<"ThreadConfigurationPatch"> } },
    ) => ({
      data: {
        thread_id: "thread-one",
        configuration: {
          ...nativeConfiguration,
          ...body.patch,
          // The API clears a Harness model override before validating an ACP switch.
          default_model_id: null,
          version: body.patch.agent_id === "acp-one" ? 4 : 5,
          agent_source:
            body.patch.agent_id === "acp-one"
              ? { kind: "acp_agent", id: "acp-one" }
              : nativeConfiguration.agent_source,
        },
      },
    }),
  );
  renderWithTransport(
    <ThreadSelections
      threadId="thread-one"
      configuration={nativeConfiguration}
    />,
    { GET: get, PATCH: patch },
  );
  const user = userEvent.setup();
  async function choose(label: string, option: string) {
    await user.click(screen.getByRole("combobox", { name: label }));
    await user.click(await screen.findByRole("option", { name: option }));
  }
  await screen.findByRole("checkbox", { name: "Metrics plugin" });
  await choose("Default model", "Follow Agent model");
  await user.click(screen.getByRole("checkbox", { name: "Metrics plugin" }));
  await choose("Agent", "External assistant claude-sonnet");
  expect(screen.queryByRole("combobox", { name: "Default model" })).toBeNull();
  expect(
    screen.getByText(
      "Choose ACP models and options from Agent & Model in the composer.",
    ),
  ).toBeTruthy();
  expect(screen.getByText("Sandbox - Unavailable")).toBeTruthy();
  expect(screen.queryByRole("checkbox", { name: "Metrics plugin" })).toBeNull();
  const save = screen.getByRole<HTMLButtonElement>("button", {
    name: "Save for next run",
  });
  expect(save.disabled).toBe(true);
  await user.click(
    screen.getByRole("button", {
      name: "Use Full Control and remove remote selections",
    }),
  );
  expect(save.disabled).toBe(false);
  await user.click(screen.getByRole("button", { name: "Edit local folders" }));
  await user.click(screen.getByRole("checkbox", { name: "Tool server" }));
  await user.click(screen.getByRole("checkbox", { name: "Run monitor" }));
  await user.click(save);
  await waitFor(() =>
    expect(patch).toHaveBeenCalledWith(
      "/api/threads/{thread_id}/configuration",
      expect.objectContaining({
        body: {
          expected_version: 3,
          patch: {
            agent_id: "acp-one",
            environment_profile_id: "environment-native",
            environment_bindings: [],
            default_environment: null,
            local_roots: ["/updated"],
            mcp_server_ids: ["mcp-one"],
            environment_run_extension_ids: ["extension-one"],
          },
        },
      }),
    ),
  );
  await waitFor(() => expect(save.disabled).toBe(true));
  await choose("Agent", "Native assistant");
  expect(screen.getByRole("combobox", { name: "Default model" })).toBeTruthy();
  expect(screen.getByRole("combobox", { name: "Local mode" })).toBeTruthy();
  expect(
    screen
      .getByRole("checkbox", { name: "Metrics plugin" })
      .getAttribute("aria-checked"),
  ).toBe("true");
  await user.click(save);
  await waitFor(() =>
    expect(patch).toHaveBeenLastCalledWith(
      "/api/threads/{thread_id}/configuration",
      expect.objectContaining({
        body: { expected_version: 4, patch: { agent_id: "agent-one" } },
      }),
    ),
  );
});

it("detaches a followed ACP chat by removing inherited remote selections", async () => {
  const configuration = {
    ...nativeConfiguration,
    agent_source: { kind: "acp_agent", id: "acp-one" },
    project_id: "project-a",
    working_directory_mode: "project",
    default_model_id: null,
    environment_profile_id: "environment-native",
  } satisfies Schema<"ResolvedThreadConfiguration">;
  const get = async (path: string) => ({
    data:
      path === "/api/selectors"
        ? selectors
        : path === "/api/projects"
          ? []
          : {},
  });
  const patch = vi.fn(async () => ({
    data: {
      thread_id: "thread-one",
      configuration: {
        ...configuration,
        version: 4,
        environment_bindings: [],
        default_environment: null,
      },
    },
  }));
  renderWithTransport(
    <ThreadSelections threadId="thread-one" configuration={configuration} />,
    { GET: get, PATCH: patch },
  );
  const user = userEvent.setup();
  expect(
    screen.getByRole("button", { name: "Follow Project", pressed: true }),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Use Full Control/ })).toBeNull();
  await user.click(
    screen.getByRole("button", { name: "Remove remote selections" }),
  );
  expect(
    screen.getByRole("button", { name: "Custom", pressed: true }),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Save for next run" }));
  await waitFor(() =>
    expect(patch).toHaveBeenCalledWith(
      "/api/threads/{thread_id}/configuration",
      expect.objectContaining({
        body: {
          expected_version: 3,
          patch: {
            working_directory_mode: "custom",
            local_roots: ["/workspace"],
            environment_bindings: [],
            default_environment: null,
          },
        },
      }),
    ),
  );
});

it.each(["agent", "acp_agent"] as const)(
  "summarizes a %s capture independently of the next agent",
  async (kind) => {
    const captured = {
      agent: {
        source_kind: kind,
        name: "Saved assistant",
        model_id: kind === "agent" ? "saved-model" : null,
        thinking_summary: null,
        reasoning_mode: "default",
      },
      project_roots: [],
      capability_ids: [],
    };
    const get = async (path: string) => ({
      data:
        path === "/api/threads/{thread_id}/configuration"
          ? {
              next_run: {
                configuration: {
                  ...nativeConfiguration,
                  agent_source:
                    kind === "agent"
                      ? { kind: "acp_agent", id: "acp-one" }
                      : nativeConfiguration.agent_source,
                },
              },
              captured,
              capture_source: "selected_continuation",
            }
          : path === "/api/selectors"
            ? { ...selectors, agents: [] }
            : path === "/api/projects"
              ? []
              : {},
    });
    renderWithTransport(
      <ConversationConfiguration threadId="thread-one" reconcile={() => {}} />,
      { GET: get },
    );
    const disclosure = await screen.findByText("Saved run settings");
    expect(!!screen.queryByRole("combobox", { name: "Default model" })).toBe(
      kind === "acp_agent",
    );
    await userEvent.setup().click(disclosure);
    const summary = within(disclosure.parentElement!);
    expect(summary.getByText("Saved assistant")).toBeTruthy();
    expect(summary.getByText("Captured environments")).toBeTruthy();
    for (const label of [
      "Model",
      "Thinking (requested)",
      "Reasoning mode (requested)",
    ]) {
      expect(!!summary.queryByText(label)).toBe(kind === "agent");
    }
  },
);

it("explains an ACP Project defaults preview and blocks incompatible environment changes", async () => {
  const current = { ...nativeConfiguration, project_id: "project-one" };
  const replacement = {
    ...current,
    agent_source: { id: "acp-one", kind: "acp_agent" },
    default_model_id: null,
    environment_run_extension_ids: ["extension-one"],
  };
  const get = async (path: string) => ({
    data:
      path === "/api/selectors"
        ? selectors
        : path === "/api/projects"
          ? []
          : path === "/api/threads/{thread_id}/project-defaults"
            ? {
                current,
                replacement,
                patch: {
                  agent_source: replacement.agent_source,
                  default_model_id: null,
                  environment_run_extension_ids: ["extension-one"],
                },
                expected_version: 3,
                defaults_digest: "reviewed",
              }
            : { next_run: { configuration: current }, capture_source: "none" },
  });
  renderWithTransport(
    <ConversationConfiguration threadId="thread-one" reconcile={() => {}} />,
    { GET: get },
  );
  await userEvent
    .setup()
    .click(
      await screen.findByRole("button", { name: "Apply Project defaults" }),
    );
  const dialog = await screen.findByRole("dialog", {
    name: "Apply Project defaults",
  });
  expect(
    await within(dialog).findByText("Managed by the ACP agent"),
  ).toBeTruthy();
  expect(
    within(dialog).getByText("Saved for native agents: Metrics plugin"),
  ).toBeTruthy();
  expect(within(dialog).getByText("Run monitor")).toBeTruthy();
  expect(
    within(dialog).getByText(/These defaults cannot be applied/),
  ).toBeTruthy();
  expect(
    within(dialog).getByRole<HTMLButtonElement>("button", {
      name: "Apply defaults",
    }).disabled,
  ).toBe(true);
});

it("keeps previews mode-specific and requires a refreshed review after a conflict", async () => {
  const configuration = {
    version: 3,
    project_id: "project-one",
    agent_source: { id: "agent-one" },
    environment_profile_id: "environment-native",
    local_roots: ["/old"],
  };
  const preview = (version: number, digest: string, directory: string) => ({
    data: {
      expected_version: version,
      defaults_digest: digest,
      current: configuration,
      replacement: { ...configuration, local_roots: [directory] },
      patch: { local_roots: [directory] },
    },
  });
  let finishDefaults!: (value: ReturnType<typeof preview>) => void;
  let environmentRequests = 0;
  const get = vi.fn(async (path: string) => {
    if (path === "/api/threads/{thread_id}/configuration") {
      return {
        data: {
          capture_source: "none",
          captured: null,
          next_run: { configuration },
        },
      };
    }
    if (path === "/api/threads/{thread_id}/project-defaults") {
      return new Promise<ReturnType<typeof preview>>((resolve) => {
        finishDefaults = resolve;
      });
    }
    if (path === "/api/threads/{thread_id}/project-environments") {
      return ++environmentRequests === 1
        ? preview(3, "reviewed-digest", "/new")
        : preview(4, "refreshed-digest", "/refreshed");
    }
    return {
      data:
        path === "/api/selectors"
          ? selectors
          : path === "/api/projects"
            ? []
            : {},
    };
  });
  const post = vi
    .fn(async () => ({ data: {} }))
    .mockRejectedValueOnce(new ApiError("Conflict", 409));
  const reconcile = vi.fn();
  const user = userEvent.setup();
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <TransportContext
        value={{ client: { GET: get, POST: post } } as unknown as Transport}
      >
        <MemoryRouter>
          <ConversationConfiguration
            threadId="thread-one"
            reconcile={reconcile}
          />
        </MemoryRouter>
      </TransportContext>
    </QueryClientProvider>,
  );
  await user.click(
    await screen.findByRole("button", { name: "Apply Project defaults" }),
  );
  await user.click(
    await screen.findByRole("button", { name: "Environments only" }),
  );
  const apply = await screen.findByRole("button", {
    name: "Apply environments",
  });
  expect(apply).toBeTruthy();
  await act(async () => {
    finishDefaults(preview(6, "wrong-mode", "/wrong-mode"));
  });
  expect(screen.queryByText("/wrong-mode")).toBeNull();
  expect(screen.getByText("/new", { exact: false })).toBeTruthy();
  expect(post).not.toHaveBeenCalled();
  expect(get).toHaveBeenCalledWith(
    "/api/threads/{thread_id}/project-environments",
    {
      params: { path: { thread_id: "thread-one" } },
      signal: expect.any(AbortSignal),
    },
  );
  await act(async () => {
    await i18n.changeLanguage("zh-CN");
  });
  expect(screen.getByText("更改前 - 版本 3")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "应用环境" }));
  await act(async () => {
    await i18n.changeLanguage("en");
  });
  await screen.findByText(/Refresh and review the preview before applying/);
  expect(reconcile).toHaveBeenCalledTimes(1);
  expect(
    screen.getByRole("button", { name: "Apply environments" }),
  ).toHaveProperty("disabled", true);
  expect(post).toHaveBeenNthCalledWith(
    1,
    "/api/threads/{thread_id}/project-environments",
    {
      params: { path: { thread_id: "thread-one" } },
      body: { expected_version: 3, defaults_digest: "reviewed-digest" },
    },
  );
  await user.click(screen.getByRole("button", { name: "Refresh preview" }));
  await screen.findByText("Before - version 4");
  expect(post).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole("button", { name: "Apply environments" }));
  await waitFor(() => expect(reconcile).toHaveBeenCalledTimes(2));
  expect(post).toHaveBeenNthCalledWith(
    2,
    "/api/threads/{thread_id}/project-environments",
    {
      params: { path: { thread_id: "thread-one" } },
      body: { expected_version: 4, defaults_digest: "refreshed-digest" },
    },
  );
});

it("previews destination directories and detaches only when a directory is edited", async () => {
  const move = vi.fn(async () => ({
    data: {
      thread_id: "thread-one",
      configuration: { ...nativeConfiguration, version: 4 },
    },
  }));
  renderWithTransport(
    <ThreadSelections
      threadId="thread-one"
      configuration={{
        ...nativeConfiguration,
        project_id: "project-a",
        working_directory_mode: "project",
      }}
    />,
    {
      GET: vi.fn(async (path: string) => ({
        data:
          path === "/api/selectors"
            ? selectors
            : path === "/api/projects"
              ? [
                  {
                    project_id: "project-a",
                    name: "Source Project",
                    roots: ["/workspace"],
                  },
                  {
                    project_id: "project-b",
                    name: "Target Project",
                    roots: ["/target", "/other"],
                  },
                ]
              : {},
      })),
      PATCH: move,
    },
  );
  const user = userEvent.setup();
  expect(screen.getByText("/workspace")).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Edit local folders" }),
  ).toBeTruthy();
  await user.click(screen.getByRole("combobox", { name: "Project" }));
  await user.click(
    await screen.findByRole("option", { name: "Target Project" }),
  );
  expect(screen.getByText("/target")).toBeTruthy();
  expect(screen.getByText("/other")).toBeTruthy();
  expect(screen.queryByText("/workspace")).toBeNull();
  const follow = screen.getByRole("button", {
    name: "Follow Project",
    pressed: true,
  });
  await user.click(screen.getByRole("button", { name: "Edit local folders" }));
  expect(
    screen.getByRole("button", { name: "Custom", pressed: true }),
  ).toBeTruthy();
  expect(screen.getByText("/updated")).toBeTruthy();
  await user.click(follow);
  expect(screen.getByText("/target")).toBeTruthy();
  expect(screen.queryByText("/updated")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Edit local folders" }));
  await user.click(screen.getByRole("button", { name: "Save for next run" }));
  await waitFor(() =>
    expect(move).toHaveBeenCalledWith(
      "/api/threads/{thread_id}/configuration",
      expect.objectContaining({
        body: {
          expected_version: 3,
          patch: {
            project_id: "project-b",
            working_directory_mode: "custom",
            local_roots: ["/updated", "/other"],
            environment_bindings: [],
            default_environment: null,
          },
        },
      }),
    ),
  );
});

it("keeps following the Coordinator when only the local mode changes", async () => {
  const configuration = {
    ...nativeConfiguration,
    project_id: "project-a",
    working_directory_mode: "coordinator" as const,
  };
  const save = vi.fn(async () => ({
    data: {
      thread_id: "worker",
      configuration: {
        ...configuration,
        version: 4,
        environment_profile_id: "environment-native",
      },
    },
  }));
  renderWithTransport(
    <ThreadSelections
      threadId="worker"
      configuration={configuration}
      coordinatorThreadId="owner"
    />,
    {
      GET: vi.fn(async (path: string) => ({
        data:
          path === "/api/selectors"
            ? selectors
            : path.startsWith("/api/threads/")
              ? { thread: { configuration } }
              : [],
      })),
      PATCH: save,
    },
  );
  const user = userEvent.setup();
  expect(
    screen.getByRole("button", { name: "Edit local folders" }),
  ).toBeTruthy();
  await user.click(screen.getByRole("combobox", { name: "Local mode" }));
  await user.click(await screen.findByRole("option", { name: "Full Control" }));
  expect(
    screen.getByRole("button", { name: "Follow Coordinator", pressed: true }),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Save for next run" }));
  await waitFor(() =>
    expect(save).toHaveBeenCalledWith(
      "/api/threads/{thread_id}/configuration",
      expect.objectContaining({
        body: {
          expected_version: 3,
          patch: { environment_profile_id: "environment-native" },
        },
      }),
    ),
  );
});
