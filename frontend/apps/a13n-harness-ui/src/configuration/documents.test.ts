import { expect, it } from "vitest";
import { parse } from "yaml";
import {
  applyAgentCapabilityUpgrade,
  editableAgentLists,
  readDocument,
  updateDocument,
  template,
} from "./documents";

it("edits structured fields without dropping comments or unknown source fields", () => {
  const text =
    '# user comment\nschema_version: "1"\nkind: agent\nname: Original # name note\ninstructions: |\n  Keep my instructions.\ncapabilities:\n  - capability: custom\n    configuration:\n      future: true\n';
  const next = updateDocument(text, ["name"], "Revised");
  expect(next).toContain("# user comment");
  expect(next).toContain("# name note");
  expect(parse(next)).toEqual({ ...parse(text), name: "Revised" });
});
it("preserves inherited, explicitly empty and custom list axes", () => {
  const source = template("project", "project-test");
  const none = updateDocument(source, ["defaults", "mcp_servers"], []);
  expect(parse(none).defaults.mcp_servers).toEqual([]);
  const custom = updateDocument(none, ["defaults", "mcp_servers"], ["mcp-one"]);
  expect(parse(custom).defaults.mcp_servers).toEqual(["mcp-one"]);
  const inherited = updateDocument(
    custom,
    ["defaults", "mcp_servers"],
    undefined,
  );
  expect(parse(inherited).defaults).not.toHaveProperty("mcp_servers");
});
it("does not guess a document on invalid or markdown input", () => {
  expect(readDocument("not: [valid")).toBeNull();
  expect(readDocument("plain instructions")).toBeNull();
  expect(() => updateDocument("not: [valid", ["name"], "new")).toThrow();
});

it("creates MCP templates with schema v2 and unrestricted tool access", () => {
  expect(parse(template("mcp_server", "mcp-docs"))).toEqual({
    schema_version: "2",
    kind: "mcp_server",
    id: "mcp-docs",
    name: "Untitled",
    transport: { command: "", arguments: [] },
  });
  expect(parse(template("agent", "agent-test")).schema_version).toBe("1");
  expect(parse(template("model", "model-test")).schema_version).toBe("1");
  expect(parse(template("project", "project-test")).schema_version).toBe("1");
});

it("creates an Antigravity ACP agent template without process-per-session", () => {
  expect(parse(template("acp_agent", "acp-antigravity"))).toEqual({
    schema_version: "1",
    kind: "acp_agent",
    id: "acp-antigravity",
    name: "Antigravity",
    preset: "antigravity",
    args: ["acp", "--dangerously-skip-permissions"],
    instructions: "",
  });
});

it("creates a Device template with references instead of credential bytes or Sessions", () => {
  expect(parse(template("device", "device-build"))).toEqual({
    schema_version: "1",
    kind: "device",
    id: "device-build",
    name: "Untitled",
    device_id: "",
    transport: { kind: "http", configuration: { endpoint: "" } },
    authentication: { kind: "api_key", env: "A13N_DEVICE_TOKEN" },
  });
});

it("projects the server's Web upgrade into a saveable draft without rewriting unrelated YAML", () => {
  const source =
    "kind: agent\nname: Research # keep name\ncapabilities:\n  - capability: WebSearch\n  - capability: skills # keep skills\n  - capability: web\n    configuration:\n      search: {mode: off}\n";
  const capabilities = [
    { capability: "skills", configuration: {} },
    {
      capability: "web",
      configuration: {
        search: { backends: ["native"] },
        scrape: { backends: ["default"] },
      },
    },
  ];
  const draft = applyAgentCapabilityUpgrade(source, capabilities);
  expect(draft).toContain("# keep name");
  expect(draft).toContain("# keep skills");
  expect(draft).not.toContain("WebSearch");
  expect(parse(draft).capabilities[1]).toEqual(capabilities[1]);
});

it.each([
  ["{}", true],
  ["capabilities: [{capability: web, configuration: {keep: true}}]", true],
  ["capabilities: null", false],
  ["capabilities: [null]", false],
  ["capabilities: [{capability: 2}]", false],
  ["subagents: [{agent: assistant}, {markdown: delegate}]", true],
  ["subagents: [{name: malformed}]", false],
  ["tools: [lookup]", true],
  ["tools: null", true],
  ["tools: [42]", false],
] as const)(
  "determines whether agent lists can be edited without losing source data: %s",
  (source, valid) => {
    expect(editableAgentLists(readDocument(source)!.toJS())).toBe(valid);
  },
);
