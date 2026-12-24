import { isAlias, isMap, visit } from "yaml";
import { readDocument } from "./documents";

export type ResourceOwnership = {
  navPath: string;
  backPath: string;
  backLabel: string;
};

const ownershipByKind: Record<string, ResourceOwnership> = {
  project: {
    navPath: "/projects",
    backPath: "/projects",
    backLabel: "Projects",
  },
  agent: {
    navPath: "/settings/agents",
    backPath: "/settings/agents",
    backLabel: "Agents",
  },
  acp_agent: {
    navPath: "/settings/agents",
    backPath: "/settings/agents",
    backLabel: "Agents",
  },
  subscription_group: {
    navPath: "/settings/accounts",
    backPath: "/settings/accounts?tab=groups",
    backLabel: "Account groups",
  },
  model: {
    navPath: "/settings/models",
    backPath: "/settings/models",
    backLabel: "Models",
  },
  device: {
    navPath: "/settings/environments",
    backPath: "/settings/environments?tab=devices",
    backLabel: "Devices",
  },
  environment_profile: {
    navPath: "/settings/environments",
    backPath: "/settings/environments?tab=profiles",
    backLabel: "Environments",
  },
  environment_run_extension: {
    navPath: "/settings/environments",
    backPath: "/settings/environments?tab=profiles",
    backLabel: "Environments",
  },
  mcp_server: {
    navPath: "/settings/connections",
    backPath: "/settings/connections?tab=mcp",
    backLabel: "Connections",
  },
  web_provider: {
    navPath: "/settings/connections",
    backPath: "/settings/connections?tab=web-providers",
    backLabel: "Connections",
  },
  harness_plugin: {
    navPath: "/settings/connections",
    backPath: "/settings/connections?tab=plugins",
    backLabel: "Connections",
  },
  root: {
    navPath: "/settings/resources",
    backPath: "/settings/resources",
    backLabel: "Configuration files",
  },
};

const fallbackOwnership: ResourceOwnership = {
  navPath: "/settings/resources",
  backPath: "/settings/resources",
  backLabel: "Configuration files",
};

export function resourceOwnership(
  kind?: string | null,
  projectId?: string,
): ResourceOwnership {
  if (projectId) return ownershipByKind.project;
  if (!kind) return fallbackOwnership;
  if (kind === "subagent" || kind === "instructions")
    return ownershipByKind.agent;
  return ownershipByKind[kind] ?? fallbackOwnership;
}

export const settingsRouteTitles: Record<string, string> = {
  "/settings": "Preferences",
  "/settings/appearance": "Preferences",
  "/settings/notifications": "Notifications",
  "/settings/people": "Preferences",
  "/settings/defaults": "Defaults",
  "/settings/chats": "Chats",
  "/settings/voice": "Voice",
  "/settings/bot": "Bot",
  "/settings/computer": "Computer",
  "/settings/memory": "Memory",
  "/settings/agents": "Agents",
  "/settings/models": "Models",
  "/settings/accounts": "Accounts & keys",
  "/settings/connections": "Connections",
  "/settings/environments": "Environments",
  "/settings/apps": "App Plugins",
  "/settings/diagnostics": "Health & updates",
  "/settings/resources": "Configuration files",
  "/settings/source": "Edit configuration",
};

type RootKeyAttribution = {
  section: string;
  navPath: string;
  restartSection?: string;
};

export type RootDraftSummary = {
  invalidYaml: boolean;
  sections: string[];
  restartSections: string[];
  navPaths: string[];
};

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function stableValue(value: unknown, seen = new WeakSet<object>()): string {
  if (value === undefined) return "__missing__";
  if (value === null || typeof value !== "object") {
    try {
      return JSON.stringify(value);
    } catch {
      return String(value);
    }
  }
  if (seen.has(value)) return "__cycle__";
  seen.add(value);
  if (Array.isArray(value)) {
    return `[${value.map((item) => stableValue(item, seen)).join(",")}]`;
  }
  const entries = Object.entries(value as Record<string, unknown>).sort(
    ([a], [b]) => a.localeCompare(b),
  );
  return `{${entries.map(([k, v]) => `${JSON.stringify(k)}:${stableValue(v, seen)}`).join(",")}}`;
}

function parseRootMap(source: string): Record<string, unknown> | null {
  const doc = readDocument(source);
  if (!doc || !isMap(doc.contents)) return null;
  let hasAnchorOrAlias = false;
  visit(doc, {
    Alias() {
      hasAnchorOrAlias = true;
      return visit.BREAK;
    },
    Node(_key, node) {
      if (isAlias(node) || ("anchor" in node && node.anchor)) {
        hasAnchorOrAlias = true;
        return visit.BREAK;
      }
      return undefined;
    },
  });
  if (hasAnchorOrAlias) return null;
  try {
    const raw = doc.toJS({ maxAliasCount: 0 });
    return isPlainObject(raw) ? raw : null;
  } catch {
    return null;
  }
}

function attributeRootPath(path: string[]): RootKeyAttribution {
  const [top, second, third] = path;
  if (top === "defaults" || top === "run_configuration") {
    return { section: "Defaults", navPath: "/settings/defaults" };
  }
  if (top === "mcp" || (top === "webui" && second === "mcp_apps"))
    return {
      section: "Connections",
      navPath: "/settings/connections",
      restartSection: second === "mcp_apps" ? "MCP Apps" : undefined,
    };
  if (top === "display")
    return { section: "Health & updates", navPath: "/settings/diagnostics" };
  if (top === "webui") {
    if (second === "coordinator_by_default")
      return { section: "Defaults", navPath: "/settings/defaults" };
    if (second === "shortcuts")
      return { section: "Workbench shortcuts", navPath: "/settings/chats" };
    if (second === "bot") return { section: "Bot", navPath: "/settings/bot" };
    if (second === "computer")
      return { section: "Computer", navPath: "/settings/computer" };
    if (
      second === "send_shortcut" ||
      second === "new_run_summary_reminder" ||
      second === "schedules"
    )
      return { section: "Chats", navPath: "/settings/chats" };
    if (second === "allowed_origins")
      return {
        section: "Health & updates",
        navPath: "/settings/diagnostics",
        restartSection: "Server origins",
      };
    return { section: "Other YAML changes", navPath: "/settings/resources" };
  }
  if (top === "tools") {
    if (
      second === "interaction_timeout_seconds" ||
      second === "enable_ask_user_question" ||
      second === "ask_user_question_mode"
    )
      return { section: "Chats", navPath: "/settings/chats" };
    if (second === "execution" || second === "enable_codeact")
      return { section: "Agents", navPath: "/settings/agents" };
    return { section: "Other YAML changes", navPath: "/settings/resources" };
  }
  if (
    top === "max_goal_iterations" ||
    top === "auto_chat_title" ||
    top === "chat_title_model" ||
    top === "chat_title_instructions" ||
    top === "thread_retention" ||
    top === "input_prediction" ||
    top === "inbox" ||
    top === "input" ||
    top === "background_compaction"
  ) {
    return { section: "Chats", navPath: "/settings/chats" };
  }
  if (top === "dictation" || top === "live") {
    return { section: "Voice", navPath: "/settings/chats" };
  }
  if (top === "agent_creation" || top === "subagents" || top === "security") {
    return { section: "Agents", navPath: "/settings/agents" };
  }
  if (top === "memory") {
    return { section: "Memory", navPath: "/settings/memory" };
  }
  if (top === "auto_prompt_cache" || top === "media_understanding") {
    return { section: "Caching & media", navPath: "/settings/models" };
  }
  if (top === "envd") {
    return {
      section: "Local runtime",
      restartSection:
        second === "monitoring_interval_seconds" ? "Local runtime" : undefined,
      navPath: "/settings/environments",
    };
  }
  if (top === "browser") {
    return {
      section: "Host browser",
      navPath: "/settings/environments",
      restartSection: "Host browser",
    };
  }
  if (top === "app_plugins") {
    const coldSurface =
      second === "surfaces" &&
      (third === "home" || third === "notification_presenter");
    return {
      section: "App Plugins",
      navPath: "/settings/apps",
      restartSection:
        coldSurface ||
        second === "paths" ||
        (second === "apps" && path[3] === "enabled")
          ? "App Plugins"
          : undefined,
    };
  }
  if (top === "process") {
    return {
      section: "Health & updates",
      navPath: "/settings/diagnostics",
      restartSection: "Process settings",
    };
  }
  return { section: "Other YAML changes", navPath: "/settings/resources" };
}

function collectChangedPaths(
  baseValue: unknown,
  draftValue: unknown,
  prefix: string[],
  out: string[][],
  maxDepth: number,
) {
  if (stableValue(baseValue) === stableValue(draftValue)) return;
  if (prefix.length >= maxDepth) {
    out.push(prefix);
    return;
  }
  const baseIsObj = isPlainObject(baseValue);
  const draftIsObj = isPlainObject(draftValue);
  const canDescend =
    (baseIsObj && draftIsObj) ||
    (baseIsObj && (draftValue === undefined || draftValue === null)) ||
    (draftIsObj && (baseValue === undefined || baseValue === null));
  if (!canDescend) {
    out.push(prefix);
    return;
  }
  const baseObj = baseIsObj ? baseValue : {};
  const draftObj = draftIsObj ? draftValue : {};
  const keys = new Set([...Object.keys(baseObj), ...Object.keys(draftObj)]);
  if (!keys.size) {
    out.push(prefix);
    return;
  }
  for (const key of keys) {
    const nextPrefix = [...prefix, key];
    const limit =
      nextPrefix[0] === "app_plugins" && nextPrefix[1] === "surfaces"
        ? 3
        : nextPrefix[0] === "webui" ||
            nextPrefix[0] === "tools" ||
            nextPrefix[0] === "envd"
          ? 2
          : 1;
    collectChangedPaths(baseObj[key], draftObj[key], nextPrefix, out, limit);
  }
}

export function summarizeRootDraftChanges(
  base: string | null,
  content: string,
): RootDraftSummary {
  const draftRaw = parseRootMap(content);
  if (!draftRaw) {
    return {
      invalidYaml: true,
      sections: [],
      restartSections: [],
      navPaths: ["/settings/resources"],
    };
  }
  const baseRaw = (base ? parseRootMap(base) : null) ?? {};
  const changedPaths: string[][] = [];
  const topKeys = new Set([...Object.keys(baseRaw), ...Object.keys(draftRaw)]);
  for (const key of topKeys) {
    const limit =
      key === "app_plugins" ? 3 : key === "webui" || key === "tools" ? 2 : 1;
    collectChangedPaths(
      baseRaw[key],
      draftRaw[key],
      [key],
      changedPaths,
      limit,
    );
  }
  const sections: string[] = [];
  const restartSections: string[] = [];
  const navPaths: string[] = [];
  const addUnique = (list: string[], value?: string) => {
    if (value && !list.includes(value)) list.push(value);
  };
  for (const path of changedPaths) {
    const attribution = attributeRootPath(path);
    addUnique(sections, attribution.section);
    addUnique(navPaths, attribution.navPath);
    addUnique(restartSections, attribution.restartSection);
  }
  if (!sections.length && base !== null && content !== base) {
    sections.push("Formatting");
    navPaths.push("/settings/resources");
  }
  return {
    invalidYaml: false,
    sections,
    restartSections,
    navPaths,
  };
}
