import { allPages, data, type Schema } from "../../shared/api";
import type { Client } from "../../service-client";

export type Budget = Schema["Budget"];
export type BudgetScope = Budget["scope"];
export type BudgetFilters = {
  scope?: BudgetScope;
  agent_id?: string;
  principal_id?: string;
};

export function budgetKey(workspaceId: string) {
  return ["usage", workspaceId, "budgets"] as const;
}

export function budgetQueries(client: Client, workspaceId: string) {
  const http = client.workspace(workspaceId);
  const fetchPage = (
    filters: BudgetFilters,
    cursor: string | undefined,
    limit: number,
    signal: AbortSignal,
  ) =>
    http
      .GET("/api/v1/budgets", {
        params: { query: { ...filters, cursor, limit } },
        signal,
      })
      .then(data);
  return {
    list: (
      filters: BudgetFilters,
      cursor: string | undefined,
      signal: AbortSignal,
    ) => fetchPage(filters, cursor, 25, signal),
    workspace: (signal: AbortSignal) =>
      fetchPage({ scope: "workspace" }, undefined, 4, signal),
    all: (signal: AbortSignal) =>
      allPages((cursor) => fetchPage({}, cursor, 100, signal)),
  };
}
