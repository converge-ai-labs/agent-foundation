import { createClient } from "../../service-client";
import { expect, it, vi } from "vitest";
import { initialConfig } from "./configuration";
import {
  agentDependencies,
  inspectAgentDependencies,
} from "./transfer-dependencies";

const signal = new AbortController().signal;

it("remaps Session credential references while preserving policy and checks active workspace resources", async () => {
  const config = {
    ...initialConfig(),
    model: "local",
    default_session_configuration: {
      working_directory: "/workspace",
      egress_mode: "controlled" as const,
      egress: {
        destinations: { mode: "public" as const },
        secrets: [
          {
            env: "GH_TOKEN",
            credential_id: "ecred_source",
            inject_hosts: ["api.github.com"],
          },
        ],
      },
    },
  };
  const reference = agentDependencies(config).find(
    (item) => item.kind === "credential",
  )!;
  const replaced = reference.replace("ecred_local");
  expect(
    config.default_session_configuration.egress.secrets[0].credential_id,
  ).toBe("ecred_source");
  expect(replaced.default_session_configuration).toEqual({
    ...config.default_session_configuration,
    egress: {
      ...config.default_session_configuration.egress,
      secrets: [
        {
          ...config.default_session_configuration.egress.secrets[0],
          credential_id: "ecred_local",
        },
      ],
    },
  });
  const { client } = clientFor((url) =>
    url.pathname.endsWith("/models")
      ? { items: [{ key: "local", name: "Local model", enabled: true }] }
      : {
          items: [
            {
              id: "ecred_source",
              name: "Revoked",
              state: "revoked",
              allowed_hosts: ["api.github.com"],
            },
            {
              id: "ecred_local",
              name: "GitHub",
              state: "active",
              allowed_hosts: ["api.github.com"],
            },
          ],
        },
  );
  const checks = await inspectAgentDependencies(
    client,
    "ws_target",
    config,
    signal,
  );
  expect(checks.find((item) => item.path === reference.path)).toMatchObject({
    available: false,
    options: [{ value: "ecred_local" }],
  });
  const remapped = await inspectAgentDependencies(
    client,
    "ws_target",
    replaced,
    signal,
  );
  expect(remapped.every((item) => item.available)).toBe(true);
  client.close();
});

function clientFor(read: (url: URL) => object) {
  const fetch = vi.fn<typeof globalThis.fetch>(
    async (input, init) =>
      new Response(
        JSON.stringify(read(new URL(new Request(input, init).url))),
        { headers: { "Content-Type": "application/json" } },
      ),
  );
  return {
    client: createClient({
      baseUrl: "http://localhost",
      auth: { type: "session" },
      fetch,
    }),
    fetch,
  };
}

it("checks every catalog page and retains an unavailable pinned version", async () => {
  const { client, fetch } = clientFor((url) => {
    if (url.pathname.endsWith("/models"))
      return {
        items: [{ key: "model-local", name: "Research", enabled: true }],
      };
    if (url.pathname.endsWith("/skills"))
      return { items: [{ id: "sk_local", name: "Sources" }] };
    if (url.pathname.endsWith("/revisions"))
      return { items: [{ id: "skr_other", number: 1 }] };
    if (url.searchParams.has("cursor"))
      return {
        items: [
          {
            id: "conn_available",
            name: "Local",
            status: "ready",
            enabled: true,
          },
        ],
      };
    return {
      items: [
        {
          id: "conn_disabled",
          name: "Disabled",
          status: "ready",
          enabled: false,
        },
      ],
      next_cursor: "next",
    };
  });
  const checks = await inspectAgentDependencies(
    client,
    "ws_target",
    {
      ...initialConfig(),
      model: "model-local",
      skills: [{ skill_id: "sk_local", revision_id: "skr_pinned" }],
      connection_tools: [
        { connection_id: "conn_available" },
        { connection_id: "conn_missing" },
      ],
    },
    signal,
  );
  expect(checks.map((item) => item.available)).toEqual([
    true,
    false,
    true,
    false,
  ]);
  expect(checks[1]).toMatchObject({
    path: "skills.0.skill_id",
    options: [
      { value: "sk_local", label: "Sources · sk_local", id: "sk_local" },
    ],
  });
  expect(checks[1]?.issue).toContain("Pinned version");
  // The pinned version is looked up under the skill's ID.
  expect(
    fetch.mock.calls.some(
      ([request]) =>
        new URL(new Request(request).url).pathname ===
        "/api/v1/skills/sk_local/revisions",
    ),
  ).toBe(true);
  expect(checks[2]?.options.map((item) => item.value)).toEqual([
    "conn_available",
  ]);
  expect(
    fetch.mock.calls.filter(([request]) =>
      new URL(new Request(request).url).pathname.endsWith("/connections"),
    ),
  ).toHaveLength(2);
  const models = new URL(new Request(fetch.mock.calls[0]![0]).url);
  expect(models.pathname).toBe("/api/v1/models");
  expect(
    new Request(fetch.mock.calls[0]![0]).headers.get("X-Workspace-ID"),
  ).toBe("ws_target");
});

it("only queries dependency kinds actually selected by the configuration", async () => {
  const { client, fetch } = clientFor(() => ({
    items: [{ key: "model-local", name: "Research", enabled: true }],
  }));
  const checks = await inspectAgentDependencies(
    client,
    "ws_target",
    { ...initialConfig(), model: "model-local" },
    signal,
  );
  expect(checks[0]?.available).toBe(true);
  expect(fetch).toHaveBeenCalledOnce();
});

it("checks dedicated child environments against the same template catalog", async () => {
  const { client, fetch } = clientFor((url) => {
    if (url.pathname.endsWith("/models"))
      return {
        items: [{ key: "model-local", name: "Research", enabled: true }],
      };
    if (url.pathname.endsWith("/agents"))
      return { items: [{ id: "ap_child", name: "Helper" }] };
    return {
      items: [{ id: "et_local", name: "Sandbox", enabled: true }],
    };
  });
  const checks = await inspectAgentDependencies(
    client,
    "ws_target",
    {
      ...initialConfig(),
      model: "model-local",
      default_environment_template_id: "et_local",
      subagents: {
        named: {
          helper: {
            agent_id: "ap_child",
            environment: { mode: "dedicated", template_id: "et_local" },
          },
        },
      },
    },
    signal,
  );
  expect(checks.every((item) => item.available)).toBe(true);
  expect(
    checks
      .find(
        (item) =>
          item.path === "subagents.named.helper.environment.template_id",
      )
      ?.options.map((item) => item.value),
  ).toEqual(["et_local"]);
  expect(
    fetch.mock.calls.filter(([request]) =>
      new URL(new Request(request).url).pathname.endsWith(
        "/environment-templates",
      ),
    ),
  ).toHaveLength(1);
});

it("blocks an unavailable root template and remaps only its identity", async () => {
  const { client } = clientFor((url) => {
    if (url.pathname.endsWith("/models"))
      return {
        items: [{ key: "model-local", name: "Research", enabled: true }],
      };
    return { items: [{ id: "et_local", name: "Sandbox", enabled: true }] };
  });
  const config = {
    ...initialConfig(),
    model: "model-local",
    default_environment_template_id: "et_source",
    retries: { tools: 2, output: 1 },
  };
  const checks = await inspectAgentDependencies(
    client,
    "ws_target",
    config,
    signal,
  );
  const root = checks.find(
    (item) => item.path === "default_environment_template_id",
  );
  expect(root?.available).toBe(false);
  expect(root?.options.map((item) => item.value)).toEqual(["et_local"]);
  const replaced = agentDependencies(config)
    .find((item) => item.path === "default_environment_template_id")!
    .replace("et_local");
  expect(replaced).toEqual({
    ...config,
    default_environment_template_id: "et_local",
  });
});

it("checks search and scrape against the shared Web Provider catalog", async () => {
  const { client, fetch } = clientFor((url) => {
    if (url.pathname.endsWith("/models"))
      return {
        items: [{ key: "model-local", name: "Research", enabled: true }],
      };
    if (url.pathname.endsWith("/web-providers"))
      return {
        items: [
          {
            id: "wprov_ready",
            name: "Ready",
            type: "tavily",
            enabled: true,
            credential_configured: true,
          },
          {
            id: "wprov_disabled",
            name: "Disabled",
            type: "tavily",
            enabled: false,
            credential_configured: true,
          },
        ],
      };
    throw new Error(`Unexpected catalog: ${url.pathname}`);
  });
  const checks = await inspectAgentDependencies(
    client,
    "ws_target",
    {
      ...initialConfig(),
      model: "model-local",
      toolsets: {
        web: {
          enabled: true,
          tools: {
            search: { config: { provider_id: "wprov_ready" } },
            scrape: { config: { provider_id: "wprov_disabled" } },
            fetch: { enabled: true },
          },
        },
      },
    },
    signal,
  );
  expect(checks.map(({ available }) => available)).toEqual([true, true, false]);
  expect(checks[2]?.options.map(({ value }) => value)).toEqual(["wprov_ready"]);
  expect(
    fetch.mock.calls.filter(([request]) =>
      new URL(new Request(request).url).pathname.endsWith("/web-providers"),
    ),
  ).toHaveLength(1);
});

it("lists every selected media model and remaps one kind at a time", () => {
  const config = {
    ...initialConfig(),
    model: "model-primary",
    media_understanding: {
      image: "model-vision",
      video: null,
      audio: "model-speech",
    },
  };
  const refs = agentDependencies(config);
  expect(
    refs.filter((ref) => ref.path.startsWith("media_understanding.")),
  ).toEqual([
    expect.objectContaining({
      path: "media_understanding.image",
      kind: "model",
      value: "model-vision",
    }),
    expect.objectContaining({
      path: "media_understanding.audio",
      kind: "model",
      value: "model-speech",
    }),
  ]);
  const image = refs.find((ref) => ref.path === "media_understanding.image")!;
  expect(image.replace("model-eyes").media_understanding).toEqual({
    image: "model-eyes",
    video: null,
    audio: "model-speech",
  });
});

it("checks the reviewer and media models against the workspace's enabled models", async () => {
  const { client, fetch } = clientFor(() => ({
    items: [
      { key: "model-primary", name: "Primary", enabled: true },
      { key: "model-vision", name: "Vision", enabled: true },
      { key: "model-judge", name: "Judge", enabled: false },
    ],
  }));
  const checks = await inspectAgentDependencies(
    client,
    "ws_target",
    {
      ...initialConfig(),
      model: "model-primary",
      media_understanding: { image: "model-vision", audio: "model-missing" },
      reviewer: { model: "model-judge" },
    },
    signal,
  );
  expect(checks.map(({ path, available }) => ({ path, available }))).toEqual([
    { path: "model", available: true },
    { path: "media_understanding.image", available: true },
    { path: "media_understanding.audio", available: false },
    { path: "reviewer.model", available: false },
  ]);
  expect(checks[3]?.options.map((option) => option.value)).toEqual([
    "model-primary",
    "model-vision",
  ]);
  // One model catalog read serves every model reference.
  expect(fetch).toHaveBeenCalledOnce();
});

it("checks default memory mounts and remaps only the memory", async () => {
  const { client, fetch } = clientFor((url) => {
    if (url.pathname.endsWith("/models"))
      return {
        items: [{ key: "model-local", name: "Research", enabled: true }],
      };
    if (url.pathname.endsWith("/memories"))
      return {
        items: [{ id: "mem_local", key: "handbook", name: "Handbook" }],
      };
    throw new Error(`Unexpected catalog: ${url.pathname}`);
  });
  const config = {
    ...initialConfig(),
    model: "model-local",
    memory_mounts: [
      { name: "handbook", memory_id: "mem_local", access: "read" as const },
      { name: "prefs", memory_id: "mem_source", access: "write" as const },
    ],
  };
  const checks = await inspectAgentDependencies(
    client,
    "ws_target",
    config,
    signal,
  );
  expect(checks.map(({ path, available }) => [path, available])).toEqual([
    ["model", true],
    ["memory_mounts.0.memory_id", true],
    ["memory_mounts.1.memory_id", false],
  ]);
  expect(checks[2]?.options).toEqual([
    { value: "mem_local", label: "Handbook · mem_local", id: "mem_local" },
  ]);
  expect(
    fetch.mock.calls.filter(([request]) =>
      new URL(new Request(request).url).pathname.endsWith("/memories"),
    ),
  ).toHaveLength(1);
  const replaced = agentDependencies(config)
    .find((item) => item.path === "memory_mounts.1.memory_id")!
    .replace("mem_local");
  expect(replaced.memory_mounts).toEqual([
    config.memory_mounts[0],
    { name: "prefs", memory_id: "mem_local", access: "write" },
  ]);
});

it("remaps grouped membership together with its selected connection", () => {
  const config = {
    model: "test",
    connection_tools: [{ connection_id: "con_source" }],
    tool_search: {
      config: { mode: "proxy" as const },
      groups: {
        knowledge: {
          description: "Lookup",
          connections: ["con_source"],
          plugins: ["audit"],
        },
      },
    },
  };
  const dependency = agentDependencies(config).find(
    (item) => item.kind === "connection",
  )!;
  const replaced = dependency.replace("con_target");
  expect(replaced.connection_tools).toEqual([{ connection_id: "con_target" }]);
  expect(replaced.tool_search).toMatchObject({
    groups: {
      knowledge: {
        description: "Lookup",
        connections: ["con_target"],
        plugins: ["audit"],
      },
    },
  });
  expect(config.tool_search.groups.knowledge.connections).toEqual([
    "con_source",
  ]);
});

it("remaps automatic discovery exclusions on connection replacement", () => {
  const config = {
    model: "test",
    connection_tools: [{ connection_id: "con_source" }],
    tool_search: {
      automatic: {
        exclude_connections: ["con_source"],
        exclude_platform: true,
      },
    },
  };
  const dependency = agentDependencies(config).find(
    (item) => item.kind === "connection",
  )!;
  expect(dependency.replace("con_target").tool_search).toMatchObject({
    automatic: {
      exclude_connections: ["con_target"],
      exclude_platform: true,
    },
  });
  expect(config.tool_search.automatic.exclude_connections).toEqual([
    "con_source",
  ]);
});

it("keeps an existing environment as a remappable dependency", () => {
  const config = { model: "model", default_environment_id: "env_source" };
  const dependency = agentDependencies(config).find(
    (item) => item.path === "default_environment_id",
  )!;
  expect(dependency.kind).toBe("environment");
  expect(dependency.replace("env_target")).toEqual({
    ...config,
    default_environment_id: "env_target",
  });
});

it("remaps native source exclusions without creating proxy fields", () => {
  const config = {
    model: "test",
    connection_tools: [{ connection_id: "con_source" }],
    tool_search: {
      mode: "native" as const,
      sources: { exclude_connections: ["con_source"], exclude_platform: true },
    },
  };
  const dependency = agentDependencies(config).find(
    (item) => item.kind === "connection",
  )!;
  expect(dependency.replace("con_target").tool_search).toEqual({
    mode: "native",
    sources: { exclude_connections: ["con_target"], exclude_platform: true },
  });
  expect(config.tool_search.sources.exclude_connections).toEqual([
    "con_source",
  ]);
});

it("remaps each ordered Host backend without replacing the native backend or its options", () => {
  const config = {
    ...initialConfig(),
    toolsets: {
      web: {
        tools: {
          search: {
            config: {
              backends: ["native", "wprov_one", "wprov_two"],
              native: { external_web_access: true },
            },
          },
        },
      },
    },
  };
  const refs = agentDependencies(config).filter((item) => item.kind === "web");
  expect(refs.map((item) => [item.path, item.value])).toEqual([
    ["toolsets.web.tools.search.config.backends.1", "wprov_one"],
    ["toolsets.web.tools.search.config.backends.2", "wprov_two"],
  ]);
  const updated = refs[1]!.replace("wprov_target");
  expect(updated.toolsets?.web?.tools?.search?.config).toEqual({
    backends: ["native", "wprov_one", "wprov_target"],
    native: { external_web_access: true },
  });
});
