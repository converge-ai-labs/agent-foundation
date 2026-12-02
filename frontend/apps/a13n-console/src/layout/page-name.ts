/** Destination names, keyed by the first segment of the in-workspace path. */
const destinations: Record<string, string> = {
  "api-keys": "API keys",
  agents: "Agents",
  findings: "Findings",
  connections: "Connections",
  credentials: "Credentials",
  environments: "Environments",
  browsers: "Browsers",
  memories: "Memory collections",
  "memory-spaces": "Memory Spaces",
  models: "Models",
  schedules: "Schedules",
  sessions: "Sessions",
  settings: "Settings",
  skills: "Skills",
  traces: "Traces",
  usage: "Usage",
};

/**
 * The name of the destination a path leads to, before translation. Detail
 * routes keep their collection's name; unknown paths have no name and leave
 * the document title to the workspace alone.
 */
export function pageName(pathname: string): string | undefined {
  const segments = pathname.split("/").filter(Boolean);
  if (segments[0] === "organization") return "Organization settings";
  if (segments[0] === "settings") return "Personal settings";
  const scoped = segments[0] === "workspace" ? segments.slice(2) : segments;
  if (!scoped.length) return undefined;
  return destinations[scoped[0]];
}
