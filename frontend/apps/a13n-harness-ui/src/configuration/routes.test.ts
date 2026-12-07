// @vitest-environment node
import { expect, it } from "vitest";
import { DraftStore, hasAnyDirtyDrafts, isDraftDirty } from "./drafts";
import { resourceOwnership, summarizeRootDraftChanges } from "./routes";

it("maps every resource kind including acp_agent to its owning navigation and back link", () => {
  expect(resourceOwnership("agent")).toEqual({
    navPath: "/settings/agents",
    backPath: "/settings/agents",
    backLabel: "Agents",
  });
  expect(resourceOwnership("acp_agent")).toEqual({
    navPath: "/settings/agents",
    backPath: "/settings/agents",
    backLabel: "Agents",
  });
  expect(resourceOwnership("model").navPath).toBe("/settings/models");
  expect(resourceOwnership("mcp_server")).toEqual({
    navPath: "/settings/connections",
    backPath: "/settings/connections?tab=mcp",
    backLabel: "Connections",
  });
  expect(resourceOwnership("web_provider").backPath).toBe(
    "/settings/connections?tab=web-providers",
  );
  expect(resourceOwnership("harness_plugin").backPath).toBe(
    "/settings/connections?tab=plugins",
  );
  expect(resourceOwnership("device").backPath).toBe(
    "/settings/environments?tab=devices",
  );
  expect(resourceOwnership("environment_profile").backPath).toBe(
    "/settings/environments?tab=profiles",
  );
  expect(resourceOwnership("root").navPath).toBe("/settings/resources");
  expect(resourceOwnership("unknown", "project-1").navPath).toBe("/projects");
});

it("summarizes cross-section root YAML changes and restart requirements", () => {
  const base = [
    'schema_version: "1"',
    "defaults:",
    "  agent: agent-a",
    "webui:",
    "  bot:",
    "    enabled: false",
    "browser:",
    "  mode: auto",
    "app_plugins:",
    "  surfaces:",
    "    home: core",
    "    notification_urgent: core",
  ].join("\n");

  const edited = [
    'schema_version: "1"',
    "defaults:",
    "  agent: agent-b",
    "webui:",
    "  bot:",
    "    enabled: true",
    "browser:",
    "  mode: disabled",
    "app_plugins:",
    "  surfaces:",
    "    home: app-custom",
    "    notification_urgent: presenter",
  ].join("\n");

  const summary = summarizeRootDraftChanges(base, edited);
  expect(summary.invalidYaml).toBe(false);
  expect(summary.sections).toEqual([
    "Defaults",
    "Bot",
    "Host browser",
    "App Plugins",
  ]);
  expect(summary.restartSections).toEqual(["Host browser", "App Plugins"]);
  expect(summary.navPaths).toEqual([
    "/settings/defaults",
    "/settings/bot",
    "/settings/environments",
    "/settings/apps",
  ]);
});

it("does not mark urgent-only app surface changes or formatting-only edits as requiring restart", () => {
  const base =
    'schema_version: "1"\napp_plugins:\n  surfaces:\n    notification_urgent: core\n';
  const hot =
    'schema_version: "1"\napp_plugins:\n  surfaces:\n    notification_urgent: presenter\n';
  expect(summarizeRootDraftChanges(base, hot)).toEqual({
    invalidYaml: false,
    sections: ["App Plugins"],
    restartSections: [],
    navPaths: ["/settings/apps"],
  });

  const formatted =
    '# comment\nschema_version: "1"\napp_plugins:\n  surfaces:\n    notification_urgent: core\n';
  expect(summarizeRootDraftChanges(base, formatted)).toEqual({
    invalidYaml: false,
    sections: ["Formatting"],
    restartSections: [],
    navPaths: ["/settings/resources"],
  });
});

it("reports invalid YAML cleanly without guessing restart impact", () => {
  const invalid = {
    invalidYaml: true,
    sections: [],
    restartSections: [],
    navPaths: ["/settings/resources"],
  };
  expect(
    summarizeRootDraftChanges('schema_version: "1"\n', "invalid: ["),
  ).toEqual(invalid);
  expect(
    summarizeRootDraftChanges('schema_version: "1"\n', "webui: *missing\n"),
  ).toEqual(invalid);
  expect(
    summarizeRootDraftChanges('schema_version: "1"\n', "x: &x {x: *x}\n"),
  ).toEqual(invalid);
});

it("attributes first-time nested additions and whole-section deletions accurately", () => {
  expect(
    summarizeRootDraftChanges(
      'schema_version: "1"\n',
      'schema_version: "1"\nwebui:\n  bot:\n    enabled: true\n',
    ),
  ).toEqual({
    invalidYaml: false,
    sections: ["Bot"],
    restartSections: [],
    navPaths: ["/settings/bot"],
  });

  const withHome =
    'schema_version: "1"\napp_plugins:\n  surfaces:\n    home: app-custom\n';
  expect(summarizeRootDraftChanges('schema_version: "1"\n', withHome)).toEqual({
    invalidYaml: false,
    sections: ["App Plugins"],
    restartSections: ["App Plugins"],
    navPaths: ["/settings/apps"],
  });
  expect(summarizeRootDraftChanges(withHome, 'schema_version: "1"\n')).toEqual({
    invalidYaml: false,
    sections: ["App Plugins"],
    restartSections: ["App Plugins"],
    navPaths: ["/settings/apps"],
  });

  expect(
    summarizeRootDraftChanges(
      'schema_version: "1"\n',
      'schema_version: "1"\nwebui: {}\n',
    ).sections,
  ).toEqual(["Other YAML changes"]);
  expect(
    summarizeRootDraftChanges(
      'schema_version: "1"\nwebui: null\n',
      'schema_version: "1"\nwebui: {}\n',
    ).sections,
  ).toEqual(["Other YAML changes"]);
});

it("notifies DraftStore subscribers and tracks dirty state across files", () => {
  const store = new DraftStore();
  let notifications = 0;
  const unsubscribe = store.subscribe(() => {
    notifications += 1;
  });
  expect(hasAnyDirtyDrafts(store)).toBe(false);

  store.set("config.yaml", {
    content: "auto_chat_title: true\n",
    base: "auto_chat_title: true\n",
    digest: "d1",
    replacement: false,
  });
  expect(notifications).toBe(1);
  expect(isDraftDirty(store.get("config.yaml"))).toBe(false);
  expect(hasAnyDirtyDrafts(store)).toBe(false);

  store.set("config.yaml", {
    content: "auto_chat_title: false\n",
    base: "auto_chat_title: true\n",
    digest: "d1",
    replacement: false,
  });
  expect(notifications).toBe(2);
  expect(hasAnyDirtyDrafts(store)).toBe(true);

  store.delete("config.yaml");
  expect(notifications).toBe(3);
  expect(hasAnyDirtyDrafts(store)).toBe(false);
  unsubscribe();
});
