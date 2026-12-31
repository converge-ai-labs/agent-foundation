import { expect, it } from "vitest";
import { selectHostDomain, selectSearchServer } from "./tool-search";
it("changes only the selected server and preserves custom groups and proxy settings", () => {
  const original = {
    enabled: false,
    config: { call_name: "invoke" },
    groups: {
      knowledge: {
        description: "Our documents",
        mcp_servers: ["mcp-one", "mcp-two"],
        harness_plugins: ["plugin-memory"],
      },
    },
  };
  const next = selectSearchServer(original, "mcp-one", "One", false);
  expect(next.enabled).toBe(false);
  expect(next.config).toEqual(original.config);
  expect(next.groups?.knowledge).toEqual({
    ...original.groups.knowledge,
    mcp_servers: ["mcp-two"],
  });
  expect(original.groups.knowledge.mcp_servers).toEqual(["mcp-one", "mcp-two"]);
});
it("omits the MCP resource kind from new group names", () => {
  const state = selectSearchServer({}, "mcp-openviking", "OpenViking", true);
  expect(Object.keys(state.groups!)).toEqual(["openviking"]);
});
it("uses stable distinct group names when server identifiers have the same prefix", () => {
  const prefix = "mcp-" + "x".repeat(30);
  const first = selectSearchServer({}, prefix + "one", "One", true);
  const second = selectSearchServer(first, prefix + "two", "Two", true);
  expect(Object.keys(second.groups!)).toHaveLength(2);
  expect(Object.keys(second.groups!).every((name) => name.length <= 32)).toBe(
    true,
  );
});

it("retains groups with plugin or capability sources when their last MCP server is removed", () => {
  const plan = {
    groups: {
      plugin: {
        description: "Plugin",
        mcp_servers: ["mcp-one"],
        harness_plugins: ["plugin-one"],
      },
      capability: { description: "Capability", capabilities: ["native"] },
    },
  };
  expect(selectSearchServer(plan, "mcp-one", "One", false).groups).toEqual({
    plugin: { ...plan.groups.plugin, mcp_servers: [] },
    capability: plan.groups.capability,
  });
});

it("keeps an exclusively grouped Host domain through quick MCP changes", () => {
  const groups = selectHostDomain(
    { web: { description: "Browser automation" } },
    "web",
    "browser",
  );
  const added = selectSearchServer({ groups }, "mcp-web", "Web", true);
  expect(added.groups).toEqual({
    web: { description: "Browser automation", host: "browser" },
    "web-1": {
      description: "Search and use Web tools.",
      mcp_servers: ["mcp-web"],
    },
  });
  expect(selectSearchServer(added, "mcp-web", "Web", false).groups).toEqual(
    groups,
  );
});

it("requires a free Host domain and a group without catalog sources", () => {
  const groups = selectHostDomain(
    {
      web: { description: "Browser automation" },
      cron: { description: "Schedules" },
      docs: { description: "Docs", mcp_servers: ["mcp-docs"] },
    },
    "web",
    "browser",
  );
  expect(selectHostDomain(groups, "cron", "browser")).toBe(groups);
  expect(selectHostDomain(groups, "docs", "schedules")).toBe(groups);
  const scheduled = selectHostDomain(groups, "cron", "schedules");
  expect(scheduled.cron.host).toBe("schedules");
  expect(selectHostDomain(scheduled, "cron", undefined).cron).toEqual(
    groups.cron,
  );
});
