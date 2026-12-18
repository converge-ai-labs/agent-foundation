// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { DebugProvider } from "../shell/debug";
import { LanguageChoice, LanguageProvider } from "../i18n/language";
import { i18n } from "../i18n";
import type { Schema } from "../transport/client";
import { UsageDetails } from "./usage-details";

beforeEach(() => {
  vi.spyOn(navigator, "languages", "get").mockReturnValue(["en-US"]);
});
afterEach(async () => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
  delete document.documentElement.dataset.debug;
  await i18n.changeLanguage("en");
});

async function language(name: string) {
  await userEvent.click(screen.getByRole("combobox"));
  await userEvent.click(await screen.findByRole("option", { name }));
}

const root: Schema<"UsageTotals"> = {
  model_requests: 2,
  provider_receipts: 1,
  tokens: [
    ["input_tokens", 12000],
    ["output_tokens", 3456],
    ["cache_read_tokens", 8000],
    ["cache_write_tokens", 1000],
  ],
  model_cost_usd: "0.125",
  unknown_model_costs: 1,
  provider_costs: [["USD", "0.5000"]],
  unknown_provider_costs: 2,
  omitted_currency_receipts: 3,
};
const usage: Schema<"ThreadUsageView"> = {
  thread_id: "one",
  first_observed_at: "2026-01-01T00:00:00Z",
  observed_through: "2026-01-01T00:01:00Z",
  root,
  descendants: { ...root, model_requests: 1 },
  combined: { ...root, model_requests: 3 },
  models: [["provider/root-model", root]],
  other_models: { ...root, model_requests: 1, unknown_model_costs: 0 },
  groups: [
    {
      model: "provider/root-model",
      agent_instance_id: "agent-root",
      descendant: false,
      source: "workflows.custom_source",
      totals: root,
    },
  ],
  other_groups: { ...root, model_requests: 1 },
  recent_runs: [],
  other_runs: { ...root, model_requests: 0 },
};

it("translates usage details while keeping model names, unknown sources and observed counts", async () => {
  render(
    <LanguageProvider>
      <LanguageChoice />
      <DebugProvider>
        <UsageDetails usage={usage} />
      </DebugProvider>
    </LanguageProvider>,
  );
  const breakdown = screen.getByText("Token breakdown").closest("details")!;
  fireEvent.click(screen.getByText("Token breakdown"));
  fireEvent.click(screen.getByText("Agents and sources"));
  expect(breakdown.open).toBe(true);
  expect(screen.getByText("3 requests")).toBeTruthy();
  expect(screen.getByText("Root - workflows.custom_source")).toBeTruthy();
  expect(screen.getByText("1 response has no recorded price.")).toBeTruthy();
  expect(screen.getByText("Non-model providers - 1 receipt")).toBeTruthy();
  await language("简体中文");
  expect(breakdown.open).toBe(true);
  expect(await screen.findByText("token 明细")).toBeTruthy();
  expect(screen.getByText("3 次请求")).toBeTruthy();
  expect(screen.getByText("主智能体 - workflows.custom_source")).toBeTruthy();
  expect(screen.getByText("provider/root-model")).toBeTruthy();
  expect(screen.getByText("其他模型")).toBeTruthy();
  expect(screen.getByText("1 次响应没有记录价格。")).toBeTruthy();
  expect(screen.getByText("非模型提供商 - 1 条计费记录")).toBeTruthy();
  expect(screen.getByText("USD").nextElementSibling!.textContent).toBe(
    "0.5000",
  );
  fireEvent.click(screen.getByRole("button", { name: "子智能体" }));
  await language("English");
  expect(
    (await screen.findByRole("button", { name: "Subagents" })).getAttribute(
      "aria-pressed",
    ),
  ).toBe("true");
  expect(screen.getByText("Token breakdown")).toBeTruthy();
});
