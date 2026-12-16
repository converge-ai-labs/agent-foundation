// @vitest-environment node
import { expect, it } from "vitest";
import { DraftStore, hasAnyDirtyDrafts, isDraftDirty } from "./drafts";
import { summarizeRootDraftChanges } from "./routes";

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

it.each([
  ["", "new_run_summary_reminder: true"],
  [
    "new_run_summary_reminder: true",
    "new_run_summary_reminder: { enabled: true, threshold: 0.75 }",
  ],
  [
    "new_run_summary_reminder: { enabled: true }",
    "new_run_summary_reminder: { enabled: false }",
  ],
  [
    "new_run_summary_reminder: { threshold: 0.50 }",
    "new_run_summary_reminder: { threshold: 0.75 }",
  ],
])(
  "attributes new-task summary changes to Chats (%s → %s)",
  (before, after) => {
    const root = 'schema_version: "1"\nwebui:\n  send_shortcut: enter\n';
    expect(
      summarizeRootDraftChanges(`${root}  ${before}\n`, `${root}  ${after}\n`),
    ).toEqual({
      invalidYaml: false,
      sections: ["Chats"],
      restartSections: [],
      navPaths: ["/settings/chats"],
    });
  },
);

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
