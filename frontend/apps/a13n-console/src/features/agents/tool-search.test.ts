import { expect, it } from "vitest";
import {
  automaticSearchGroups,
  enableConnectionDiscovery,
  toolSearchConfig,
  toolSearchDraft,
  usesToolDiscovery,
  toggleDiscoverySource,
  searchSources,
  groupHasSource,
  setGroupSource,
  automaticSources,
  type SearchSource,
} from "./tool-search";
import type { Schema } from "../../shared/api";

const platformGroups = {
  agents: "Agents",
  models: "Models",
  execution: "Execution",
};

const catalog: Schema["ToolsetCatalog"] = {
  items: Object.entries({
    computer: "Computer",
    browser: "Browser",
    files: "Files",
    shell: "Terminal",
    web: "Web",
    memory: "Memory",
    assets: "Asset",
    ...platformGroups,
  }).map(([key, display_name]) => ({
    key: key as Schema["ToolsetDefinition"]["key"],
    display_name,
    config_schema: {},
    description: `${display_name} operations.`,
    default_enabled: !Object.hasOwn(platformGroups, key),
    platform: Object.hasOwn(platformGroups, key),
    tools: [
      {
        key: "use",
        display_name: "Use",
        execution_id: `${key}.use`,
        model_name: `${key}_use`,
        default_enabled: true,
        default_permission: "allow",
        config_schema: {},
        supported_permissions: ["inherit"],
        resource_selector: null,
        deployment_supported: true,
      },
    ],
  })),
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
      kind: "capabilities" as const,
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
    ...Object.entries(platformGroups).map(([id, display_name]) => ({
      kind: "platform" as const,
      id,
      display_name,
      description: `${display_name} operations.`,
      group_name: id,
    })),
    {
      kind: "connections",
      id: "all",
      display_name: "MCP tools",
      description: "Connection tools.",
      group_name: null,
    },
  ],
  discovery_defaults: {
    capabilities: ["computer", "browser"],
    connections: true,
    exclude_connections: [],
    exclude_platform: false,
  },
};
it("previews automatic names after applying Agent overrides to catalog defaults", () => {
  const connections = ["con_a", "con_b", "con_raw", "con_legacy"].map((id) => ({
    kind: "connections" as const,
    id,
    display_name: id,
    description: "Connection tools.",
    group_name: `fallback-${id}`,
    fallback_group_name: `fallback-${id}`,
    default_tool_prefix: "git",
  }));
  const preview = searchSources(
    {
      connection_tools: [
        { connection_id: "con_a", tool_prefix: true },
        { connection_id: "con_b", tool_prefix: "second" },
        { connection_id: "con_legacy" },
        { connection_id: "con_raw", tool_prefix: false },
      ],
    },
    { ...catalog, discovery_sources: connections },
  );
  expect(preview.map(({ groupName }) => groupName)).toEqual([
    "git",
    "second",
    "fallback-con_raw",
    "fallback-con_legacy",
  ]);
});

const sources = searchSources({}, catalog);
const findSource = (id: string) => sources.find((source) => source.id === id)!;
const connection = (id: string): SearchSource => ({
  kind: "connections",
  id,
  label: id,
  groupName: `server-${id}`,
  description: "Connection tools.",
  defaultDiscovery: true,
  available: true,
});

it("round-trips automatic mode and follows source changes without opting excluded sources back in", () => {
  const draft = toolSearchDraft({
    automatic: { exclude_connections: ["con_old", "con_excluded"] },
    config: { max_results: 3 },
  });
  const saved = toolSearchConfig(draft, [
    { connection_id: "con_excluded" },
    { connection_id: "con_new" },
  ]);
  if (!saved || "mode" in saved) throw new Error("Expected proxy discovery");
  expect(saved.automatic).toEqual({ exclude_connections: ["con_excluded"] });
  expect(saved?.config?.max_results).toBe(3);
  const reopened = toolSearchDraft(saved);
  expect(usesToolDiscovery(reopened, connection("con_new"))).toBe(true);
  expect(usesToolDiscovery(reopened, connection("con_excluded"))).toBe(false);
  expect(
    usesToolDiscovery(reopened, {
      kind: "plugins",
      id: "custom",
      defaultDiscovery: false,
    }),
  ).toBe(false);
  expect(toolSearchConfig({ ...reopened, mode: "direct" }, [])).toBeUndefined();
});

it("keeps explicitly empty group plans custom", () => {
  const plans: Parameters<typeof toolSearchDraft>[0][] = [
    { groups: {} },
    {
      groups: {
        knowledge: { description: "Lookup", connections: ["con_saved"] },
      },
    },
  ];
  for (const plan of plans) {
    const draft = toolSearchDraft(plan);
    expect(draft.automatic).toBeNull();
    const saved = toolSearchConfig(draft, [{ connection_id: "con_saved" }]);
    if (!saved || "mode" in saved || (plan && "mode" in plan))
      throw new Error("Expected proxy discovery");
    expect(saved.groups).toEqual(plan?.groups);
  }
  expect(toolSearchDraft(undefined).automatic).toEqual({});
});

it("seeds custom groups including dormant selected sources, without display-name collisions", () => {
  const draft = {
    ...toolSearchDraft({ automatic: {} }),
    mode: "proxy" as const,
  };
  const groups = automaticSearchGroups(draft, [
    findSource("computer"),
    findSource("web"),
    connection("con_one"),
    connection("con_two"),
  ]);
  expect(groups.map((group) => group.name)).toEqual([
    "computer",
    "server-con_one",
    "server-con_two",
  ]);
  expect(groups.every((group) => group.description.trim())).toBe(true);
});

it("shows one platform category in automatic and native discovery", () => {
  const platform = { kind: "platform", id: "all", label: "Platform tools" };
  const choices = (items: SearchSource[]) =>
    automaticSources(items, catalog).filter(
      (source) => source.kind === "platform",
    );
  expect(choices(sources)).toMatchObject([
    { ...platform, available: false, defaultDiscovery: true },
  ]);
  const selected = searchSources(
    { toolsets: { agents: { enabled: true }, models: { enabled: true } } },
    catalog,
  );
  const [category] = choices(selected);
  expect(choices(selected)).toMatchObject([
    { ...platform, available: true, defaultDiscovery: true },
  ]);
  for (const draft of [
    toolSearchDraft({ automatic: {} }),
    toolSearchDraft({ mode: "native" }),
  ]) {
    expect(usesToolDiscovery(draft, category)).toBe(true);
    expect(
      usesToolDiscovery(
        toggleDiscoverySource(draft, category, false, selected),
        category,
      ),
    ).toBe(false);
  }
});

it("materializes only available platform groups and retains dormant saved membership in custom mode", () => {
  const platform = (items: SearchSource[]) =>
    items.filter((source) => source.kind === "platform");
  const selected = {
    toolsets: {
      agents: { enabled: true },
      models: { enabled: true },
      execution: { enabled: true, tools: { use: { enabled: false } } },
    },
  };
  expect(platform(sources)).toEqual([]);
  const available = platform(searchSources(selected, catalog));
  expect(available.map(({ id, available }) => [id, available])).toEqual([
    ["agents", true],
    ["models", true],
    ["execution", false],
  ]);
  const draft = toolSearchDraft({ automatic: {} });
  expect(automaticSearchGroups(draft, available)).toMatchObject([
    { name: "agents", platform_groups: ["agents"] },
    { name: "models", platform_groups: ["models"] },
  ]);
  expect(
    automaticSearchGroups(
      toolSearchDraft({ automatic: { exclude_platform: true } }),
      available,
    ),
  ).toEqual([]);
  const saved = toolSearchDraft({
    groups: {
      dormant: { description: "Read runs", platform_groups: ["execution"] },
    },
  });
  const [dormant] = platform(searchSources({}, catalog, saved.groups));
  expect(dormant).toMatchObject({ id: "execution", available: false });
  expect(groupHasSource(saved.groups[0], dormant)).toBe(true);
  const removed = toggleDiscoverySource(saved, dormant, false, [dormant]);
  expect(
    JSON.parse(JSON.stringify(toolSearchConfig(removed, []))).groups.dormant
      .platform_groups,
  ).toBeUndefined();
});

it("round-trips legacy all-platform groups until a platform source is changed", () => {
  const saved = {
    groups: { legacy: { description: "Platform", platform: true } },
  };
  const draft = toolSearchDraft(saved);
  expect(toolSearchConfig(draft, [])).toMatchObject(saved);
  const visible = searchSources({}, catalog, draft.groups).filter(
    (source) => source.kind === "platform",
  );
  expect(visible.map((source) => source.id)).toEqual([
    "agents",
    "models",
    "execution",
  ]);
  expect(
    visible.every((source) => groupHasSource(draft.groups[0], source)),
  ).toBe(true);
  const removed = toggleDiscoverySource(draft, visible[0], false, visible);
  expect(removed.groups[0]).toMatchObject({
    platform: false,
    platform_groups: ["models", "execution"],
  });
  const restored = setGroupSource(removed.groups[0], visible[0], true, visible);
  expect(restored).toMatchObject({
    platform: false,
    platform_groups: ["models", "execution", "agents"],
  });
});

it("keeps common tools direct until added and follows the catalog defaults", () => {
  let draft = toolSearchDraft({ automatic: {} });
  for (const id of ["files", "shell", "web", "memory", "assets"])
    expect(usesToolDiscovery(draft, findSource(id))).toBe(false);
  for (const id of ["computer", "browser"])
    expect(usesToolDiscovery(draft, findSource(id))).toBe(true);
  const files = findSource("files");
  draft = toggleDiscoverySource(draft, files, true, sources);
  expect(toolSearchConfig(draft, [])).toMatchObject({
    automatic: { capabilities: ["computer", "browser", "files"] },
  });
  const mcp = automaticSources(sources, catalog).find(
    (source) => source.kind === "connections" && source.id === "all",
  )!;
  draft = toggleDiscoverySource(draft, mcp, false, [files]);
  expect(usesToolDiscovery(draft, connection("con_later"))).toBe(false);
  const changedCatalog = {
    ...catalog,
    discovery_defaults: {
      ...catalog.discovery_defaults,
      capabilities: ["files" as const],
    },
  };
  const changedSources = searchSources({}, changedCatalog);
  const defaults = toolSearchDraft({ automatic: {} });
  expect(
    changedSources
      .filter(
        (source) =>
          source.kind === "capabilities" && usesToolDiscovery(defaults, source),
      )
      .map((source) => source.id),
  ).toEqual(["files"]);
});

it("round-trips native sources without groups and keeps proxy settings separate", () => {
  let draft = toolSearchDraft({
    mode: "native",
    sources: { exclude_connections: ["con_excluded", "con_removed"] },
  });
  expect(draft.mode).toBe("native");
  expect(usesToolDiscovery(draft, connection("con_new"))).toBe(true);
  expect(usesToolDiscovery(draft, connection("con_excluded"))).toBe(false);
  draft = toggleDiscoverySource(draft, findSource("files"), true, sources);
  const saved = toolSearchConfig(draft, [{ connection_id: "con_excluded" }]);
  expect(saved).toEqual({
    mode: "native",
    sources: {
      capabilities: ["computer", "browser", "files"],
      exclude_connections: ["con_excluded"],
    },
  });
  expect(
    toolSearchConfig(toolSearchDraft(saved), [
      { connection_id: "con_excluded" },
    ]),
  ).toEqual(saved);
  const proxy = {
    ...draft,
    mode: "proxy" as const,
    automatic: {},
    config: { max_results: 3 },
    groups: [],
  };
  expect(toolSearchConfig(proxy, [])).toEqual({
    config: { mode: "proxy", max_results: 3 },
    automatic: {},
  });
  expect(
    toolSearchConfig({ ...proxy, mode: "native" }, [
      { connection_id: "con_excluded" },
    ]),
  ).toEqual(saved);
});

it("enables tool discovery for one connection across direct, native, automatic proxy, and custom proxy modes", () => {
  const fromDirect = enableConnectionDiscovery(
    toolSearchDraft(undefined),
    "con_photon",
    "Photon",
  );
  expect(fromDirect.mode).toBe("native");
  expect(usesToolDiscovery(fromDirect, connection("con_photon"))).toBe(true);
  expect(
    toolSearchConfig(fromDirect, [{ connection_id: "con_photon" }]),
  ).toEqual({
    mode: "native",
    sources: { connections: true },
  });

  const fromNativeExcluded = enableConnectionDiscovery(
    toolSearchDraft({
      mode: "native",
      sources: {
        connections: false,
        exclude_connections: ["con_photon", "con_other"],
      },
    }),
    "con_photon",
  );
  expect(usesToolDiscovery(fromNativeExcluded, connection("con_photon"))).toBe(
    true,
  );
  expect(usesToolDiscovery(fromNativeExcluded, connection("con_other"))).toBe(
    false,
  );

  const fromProxyAutomatic = enableConnectionDiscovery(
    toolSearchDraft({
      automatic: {
        connections: false,
        exclude_connections: ["con_photon"],
      },
    }),
    "con_photon",
  );
  expect(fromProxyAutomatic.mode).toBe("proxy");
  expect(usesToolDiscovery(fromProxyAutomatic, connection("con_photon"))).toBe(
    true,
  );

  const fromCustomGroups = enableConnectionDiscovery(
    toolSearchDraft({
      groups: {
        photon: { description: "Existing group", capabilities: ["browser"] },
      },
    }),
    "con_photon",
    "Photon",
  );
  expect(fromCustomGroups.mode).toBe("proxy");
  expect(fromCustomGroups.automatic).toBeNull();
  expect(fromCustomGroups.groups).toHaveLength(2);
  expect(fromCustomGroups.groups[0]?.name).toBe("photon");
  expect(fromCustomGroups.groups[1]).toEqual({
    name: "photon-2",
    description: "Tools from Photon.",
    connections: ["con_photon"],
  });
  expect(usesToolDiscovery(fromCustomGroups, connection("con_photon"))).toBe(
    true,
  );
  expect(
    toolSearchConfig(fromCustomGroups, [{ connection_id: "con_photon" }]),
  ).toMatchObject({
    groups: {
      photon: { capabilities: ["browser"] },
      "photon-2": { connections: ["con_photon"] },
    },
  });
});
