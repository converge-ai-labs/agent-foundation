import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router";
import type { Schema } from "../../shared/api";
import type { UsageGroup } from "./breakdown";
import type { BudgetFilters } from "./budget-queries";

export type UsageAgent = Pick<Schema["AgentUsage"], "agent_id" | "name">;
export type UsageMember = Pick<
  Schema["MemberUsage"],
  "principal_id" | "name" | "kind" | "status"
>;

interface UsageView {
  workspaceId: string;
  range: { preset: number } | { start: string; end: string };
  now: string;
  metric: "cost" | "tokens";
  group: UsageGroup;
  agent: UsageAgent | null;
  member: UsageMember | null;
  breakdownPages: string[];
  sessionPages: string[];
}

/** Keep this visit's selections in its history entry, including across Debug navigation. */
export function useUsageView(workspaceId: string, admin: boolean) {
  const location = useLocation();
  const navigate = useNavigate();
  const [initial] = useState<UsageView>(() => ({
    workspaceId,
    range: { preset: 7 * 86400 },
    now: new Date().toISOString(),
    metric: "cost",
    group: "agents",
    agent: null,
    member: null,
    breakdownPages: [],
    sessionPages: [],
  }));
  const saved = location.state?.usageView as UsageView | undefined;
  const restored = saved?.workspaceId === workspaceId ? saved : initial;
  // Restored UI state never grants access to admin-only member analytics.
  const view =
    !admin && (restored.member || restored.group === "members")
      ? {
          ...restored,
          member: null,
          group:
            restored.group === "members" ? ("agents" as const) : restored.group,
          breakdownPages: [],
          sessionPages: [],
        }
      : restored;
  function update(change: Partial<UsageView>) {
    void navigate(location, {
      replace: true,
      preventScrollReset: true,
      state: { ...location.state, usageView: { ...view, ...change } },
    });
  }
  const params = new URLSearchParams(location.search);
  const tab = params.get("tab") === "budgets" ? "budgets" : "overview";
  const filters = budgetFilters(params, admin);
  const redact =
    !admin &&
    (params.has("principal_id") || params.get("scope") === "service_account");
  useEffect(() => {
    if (!redact) return;
    const clean = new URLSearchParams(location.search);
    clean.delete("principal_id");
    if (clean.get("scope") === "service_account") clean.delete("scope");
    void navigate(
      { ...location, search: clean.toString() },
      { replace: true, state: location.state, preventScrollReset: true },
    );
  }, [redact, location, navigate]);
  function selectTab(value: "overview" | "budgets", change?: BudgetFilters) {
    if (value === "budgets") params.set("tab", "budgets");
    else params.delete("tab");
    if (change) {
      for (const key of ["scope", "agent_id", "principal_id"] as const) {
        const value = change[key];
        if (value) params.set(key, value);
        else params.delete(key);
      }
    }
    void navigate(
      { ...location, search: params.toString() },
      { state: location.state, preventScrollReset: true },
    );
  }
  return { view, update, tab, filters, selectTab };
}

export function usagePage(
  history: string[],
  onChange: (history: string[]) => void,
) {
  return {
    cursor: history.at(-1),
    next: (cursor: string) => onChange([...history, cursor]),
    previous: history.length ? () => onChange(history.slice(0, -1)) : undefined,
  };
}

export function budgetFilters(
  params: URLSearchParams,
  admin: boolean,
): BudgetFilters {
  const scope = params.get("scope");
  const agent = params.get("agent_id") || undefined;
  const account = admin ? params.get("principal_id") || undefined : undefined;
  if (scope === "workspace") return { scope };
  if (scope === "agent" || (scope === null && agent))
    return { scope: "agent", agent_id: agent };
  if (admin && (scope === "service_account" || (scope === null && account)))
    return { scope: "service_account", principal_id: account };
  return {};
}

export function budgetPath(basePath: string, filters: BudgetFilters = {}) {
  const params = new URLSearchParams({ tab: "budgets" });
  if (filters.scope) params.set("scope", filters.scope);
  if (filters.agent_id) params.set("agent_id", filters.agent_id);
  if (filters.principal_id) params.set("principal_id", filters.principal_id);
  return `${basePath}/usage?${params}`;
}
