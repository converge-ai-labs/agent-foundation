type SettingsTab = {
  key: string;
  label: string;
  to: string;
  pathAlias?: string;
};

export type SettingsTabSection = {
  path: string;
  label: string;
  tabs: readonly [SettingsTab, ...SettingsTab[]];
};

export const agentPoliciesPath = "/settings/agents?tab=policies";

export const settingsTabSections = {
  preferences: {
    path: "/settings",
    label: "Preference sections",
    tabs: [
      {
        key: "appearance",
        label: "Appearance & profile",
        to: "/settings",
        pathAlias: "/settings/appearance",
      },
      {
        key: "notifications",
        label: "Notifications",
        to: "/settings/notifications",
      },
    ],
  },
  chats: {
    path: "/settings/chats",
    label: "Chat sections",
    tabs: [
      { key: "behavior", label: "Behavior", to: "/settings/chats" },
      { key: "voice", label: "Voice", to: "/settings/voice" },
      {
        key: "shortcuts",
        label: "Workbench shortcuts",
        to: "/settings/chats?tab=shortcuts",
      },
    ],
  },
  agents: {
    path: "/settings/agents",
    label: "Agent sections",
    tabs: [
      { key: "agents", label: "Agents", to: "/settings/agents" },
      { key: "policies", label: "Policies & execution", to: agentPoliciesPath },
    ],
  },
  models: {
    path: "/settings/models",
    label: "Model sections",
    tabs: [
      { key: "models", label: "Models", to: "/settings/models" },
      {
        key: "defaults",
        label: "Caching & media",
        to: "/settings/models?tab=defaults",
      },
    ],
  },
  accounts: {
    path: "/settings/accounts",
    label: "Account settings",
    tabs: [
      {
        key: "accounts",
        label: "Subscription accounts",
        to: "/settings/accounts",
      },
      {
        key: "groups",
        label: "Account groups",
        to: "/settings/accounts?tab=groups",
      },
      { key: "keys", label: "API keys", to: "/settings/accounts?tab=keys" },
    ],
  },
  connections: {
    path: "/settings/connections",
    label: "Connection sections",
    tabs: [
      { key: "connectors", label: "Connectors", to: "/settings/connections" },
      { key: "mcp", label: "MCP servers", to: "/settings/connections?tab=mcp" },
      {
        key: "web-providers",
        label: "Web providers",
        to: "/settings/connections?tab=web-providers",
      },
      {
        key: "plugins",
        label: "Plugins",
        to: "/settings/connections?tab=plugins",
      },
    ],
  },
  environments: {
    path: "/settings/environments",
    label: "Environment sections",
    tabs: [
      {
        key: "runtime",
        label: "Local runtime",
        to: "/settings/environments?tab=runtime",
      },
      {
        key: "devices",
        label: "Devices",
        to: "/settings/environments?tab=devices",
      },
      {
        key: "profiles",
        label: "Profiles & extensions",
        to: "/settings/environments?tab=profiles",
      },
      {
        key: "browser",
        label: "Host browser",
        to: "/settings/environments?tab=browser",
      },
    ],
  },
} satisfies Record<string, SettingsTabSection>;

function matchesTabPath(tab: SettingsTab, pathname: string) {
  return tab.to.split("?", 1)[0] === pathname || tab.pathAlias === pathname;
}

function normalizePath(pathname: string) {
  return pathname.toLowerCase().replace(/\/+$/, "");
}

export function findSettingsTabSection(
  pathname: string,
): SettingsTabSection | undefined {
  const path = normalizePath(pathname);
  return Object.values(settingsTabSections).find((section) =>
    section.tabs.some((tab) => matchesTabPath(tab, path)),
  );
}

export function resolveSettingsTab(
  section: SettingsTabSection,
  location: { pathname: string; search: string },
): string {
  const queryTab = new URLSearchParams(location.search).get("tab");
  const path = normalizePath(location.pathname);
  return (
    section.tabs.find((tab) => tab.key === queryTab) ??
    section.tabs.find((tab) => matchesTabPath(tab, path)) ??
    section.tabs[0]
  ).key;
}

export function groupPath(id?: string) {
  return `${settingsTabSections.accounts.path}?tab=groups${id ? `&group=${encodeURIComponent(id)}` : ""}`;
}

export function accountPath(id: string) {
  return `${settingsTabSections.accounts.path}?account=${encodeURIComponent(id)}`;
}
export function groupDraftPath(path: string) {
  return `${groupPath("new")}&draft=${encodeURIComponent(path)}`;
}
