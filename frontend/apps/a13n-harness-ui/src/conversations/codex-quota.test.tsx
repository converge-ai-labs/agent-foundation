// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import type { Schema } from "../transport/client";
import { ComposerSettings } from "./composer-settings";
import {
  CodexQuotaPanel,
  codexLimitsForModel,
  resolveCodexQuota,
  useCodexQuotaAlert,
} from "./codex-quota";

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock("../transport/context", () => ({
  useTransport: () => ({ client: { GET: get, POST: post } }),
}));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const SINGLE_CATALOG: Schema<"SubscriptionCatalog"> = {
  adoption: {},
  groups: [
    {
      schema_version: "1",
      kind: "subscription_group",
      id: "codex-default",
      name: "Codex default",
      provider: "codex",
      strategy: "ordered",
      allow_credits: false,
      accounts: [{ account: "acct-work", weight: 1 }],
    },
  ],
  accounts: [
    {
      account: {
        id: "acct-work",
        provider: "codex",
        name: "Work Plus",
        enabled: true,
      },
      authentication: {
        provider: "codex",
        availability: "available",
        source: "file",
        usable: true,
        expiry: "valid",
        required_action: "none",
      },
      usage: {
        observed_at: 1_796_892_000,
        checked_at: 1_796_892_000,
        usage: {
          provider: "codex",
          account_id: "upstream-1",
          plan_type: "Plus",
          rate_limit: {
            allowed: true,
            limit_reached: false,
            primary_window: {
              used_percent: 16,
              limit_window_seconds: 18_000,
              reset_at: 1_796_900_000,
            },
            secondary_window: {
              used_percent: 38,
              limit_window_seconds: 604_800,
              reset_at: 1_797_400_000,
            },
          },
          additional_rate_limits: [
            {
              limit_name: "GPT-5.4 Pro",
              metered_feature: "gpt-5.4-pro",
              rate_limit: {
                allowed: true,
                limit_reached: false,
                primary_window: {
                  used_percent: 88,
                  limit_window_seconds: 18_000,
                  reset_at: 1_796_900_000,
                },
                secondary_window: null,
              },
            },
          ],
        },
      },
    },
  ],
};

const MULTI_CATALOG: Schema<"SubscriptionCatalog"> = {
  adoption: {},
  groups: [
    {
      schema_version: "1",
      kind: "subscription_group",
      id: "codex-pool",
      name: "Codex Pool",
      provider: "codex",
      strategy: "ordered",
      allow_credits: false,
      accounts: [
        { account: "acct-work", weight: 1 },
        { account: "acct-backup", weight: 1 },
      ],
    },
  ],
  accounts: [
    SINGLE_CATALOG.accounts[0],
    {
      ...SINGLE_CATALOG.accounts[0],
      account: {
        id: "acct-backup",
        provider: "codex",
        name: "Backup Pro",
        enabled: true,
      },
    },
  ],
};

function wrap(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return {
    client,
    ...render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/"]}>
          <Routes>
            <Route path="/" element={ui} />
            <Route
              path="/settings/subscriptions"
              element={
                <div data-testid="subscriptions-page">Subscriptions</div>
              }
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  };
}

function CodexHarness({
  groupId,
  modelId = "model-gpt-5-4",
  modelRoute = "openai-codex:gpt-5.4",
  mainAccount,
  active = false,
}: {
  groupId: string;
  modelId?: string;
  modelRoute?: string;
  mainAccount?: Schema<"MainAccountSelection"> | null;
  active?: boolean;
}) {
  const alert = useCodexQuotaAlert({
    enabled: true,
    groupId,
    modelId,
    modelRoute,
    active,
  });
  return (
    <div>
      {alert && <span data-testid="codex-alert">{alert}</span>}
      <ComposerSettings label="GPT-5.4">
        <CodexQuotaPanel
          groupId={groupId}
          modelId={modelId}
          modelRoute={modelRoute}
          mainAccount={mainAccount}
          active={active}
        />
      </ComposerSettings>
    </div>
  );
}

it("prefers model-specific additional rate limits when metered_feature matches the provider model name", () => {
  const usage = SINGLE_CATALOG.accounts[0].usage.usage;
  if (!usage || !("account_id" in usage))
    throw new Error("expected codex usage");
  expect(
    codexLimitsForModel(usage, "openai-codex:gpt-5.4")?.primary_window
      ?.used_percent,
  ).toBe(16);
  expect(
    codexLimitsForModel(usage, "openai-codex:gpt-5.4-pro")?.primary_window
      ?.used_percent,
  ).toBe(88);
});

it("preserves explicit null model-specific rate limits instead of falling back to an exhausted generic bucket", async () => {
  const baseUsage = SINGLE_CATALOG.accounts[0].usage
    .usage as Schema<"CodexUsage">;
  const catalogWithNullModelLimit: Schema<"SubscriptionCatalog"> = {
    ...SINGLE_CATALOG,
    accounts: [
      {
        ...SINGLE_CATALOG.accounts[0],
        usage: {
          ...SINGLE_CATALOG.accounts[0].usage,
          usage: {
            ...baseUsage,
            rate_limit: {
              allowed: false,
              limit_reached: true,
              primary_window: {
                used_percent: 100,
                limit_window_seconds: 18_000,
                reset_at: 1_796_900_000,
              },
              secondary_window: null,
            },
            additional_rate_limits: [
              {
                limit_name: "GPT-5.4 Mini",
                metered_feature: "gpt-5.4-mini",
                rate_limit: null,
              },
            ],
          },
        },
      },
    ],
  };

  const usage = catalogWithNullModelLimit.accounts[0].usage
    .usage as Schema<"CodexUsage">;
  expect(codexLimitsForModel(usage, "openai-codex:gpt-5.4-mini")).toBeNull();

  const resolved = resolveCodexQuota(
    catalogWithNullModelLimit,
    "codex-default",
    "model-gpt-5-4-mini",
    "openai-codex:gpt-5.4-mini",
  );
  expect(resolved?.kind).toBe("single");
  if (resolved?.kind === "single") {
    expect(resolved.limits).toBeNull();
    expect(resolved.windows).toEqual([]);
    expect(resolved.exhausted).toBe(false);
    expect(resolved.low).toBe(false);
  }

  get.mockResolvedValueOnce({ data: catalogWithNullModelLimit });
  wrap(
    <CodexHarness
      groupId="codex-default"
      modelId="model-gpt-5-4-mini"
      modelRoute="openai-codex:gpt-5.4-mini"
    />,
  );
  fireEvent.click(
    screen.getByRole("button", { name: "Agent & Model settings" }),
  );
  await screen.findByText("Unavailable");
  expect(screen.queryByTestId("codex-alert")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Quota" }));
  expect(await screen.findByText("Work Plus")).toBeTruthy();
  expect(screen.getByText("Usage windows unavailable")).toBeTruthy();
  expect(screen.queryByText("Included allowance unavailable")).toBeNull();
});

it("renders dual rings for a single-account Codex group, refreshes via /refresh, and surfaces low quota", async () => {
  get.mockResolvedValueOnce({ data: SINGLE_CATALOG });
  post.mockResolvedValueOnce({
    data: {
      ...SINGLE_CATALOG.accounts[0].usage,
      usage: {
        ...(SINGLE_CATALOG.accounts[0].usage.usage as Schema<"CodexUsage">),
        rate_limit: {
          allowed: true,
          limit_reached: false,
          primary_window: {
            used_percent: 25,
            limit_window_seconds: 18_000,
            reset_at: 1_796_900_000,
          },
          secondary_window: {
            used_percent: 40,
            limit_window_seconds: 604_800,
            reset_at: 1_797_400_000,
          },
        },
      },
    },
  });

  wrap(<CodexHarness groupId="codex-default" />);
  fireEvent.click(
    screen.getByRole("button", { name: "Agent & Model settings" }),
  );

  const row = await screen.findByRole("button", {
    name: "Quota · Work Plus · 5h 84% left · Weekly 62% left",
  });
  expect(row.textContent).toContain("Work Plus");
  expect(row.textContent).toContain("5h");
  expect(row.textContent).toContain("84%");
  expect(row.textContent).toContain("Weekly");
  expect(row.textContent).toContain("62%");
  expect(screen.queryByTestId("codex-alert")).toBeNull();

  fireEvent.click(row);
  expect(await screen.findByText("Codex quota")).toBeTruthy();
  expect(screen.getByText("Work Plus")).toBeTruthy();
  expect(screen.getByText("Plus")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Refresh quota" }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith(
      "/api/subscriptions/accounts/{account_id}/refresh",
      { params: { path: { account_id: "acct-work" } } },
    ),
  );

  // Model-specific low quota surfaces the quiet alert.
  cleanup();
  get.mockResolvedValueOnce({ data: SINGLE_CATALOG });
  wrap(
    <CodexHarness
      groupId="codex-default"
      modelRoute="openai-codex:gpt-5.4-pro"
    />,
  );
  expect((await screen.findByTestId("codex-alert")).textContent).toBe(
    "Codex quota low: 5h 12% left",
  );
});

it("shows a clean Subscriptions jump link for multi-account groups using verified MAIN account or group name", async () => {
  expect(
    resolveCodexQuota(
      MULTI_CATALOG,
      "codex-pool",
      "model-gpt-5-4",
      "openai-codex:gpt-5.4",
      {
        model_id: "model-other",
        group_id: "codex-pool",
        account_id: "acct-backup",
        account_name: "Backup Pro",
        reason: "initial_selection",
      },
    ),
  ).toEqual({
    kind: "group",
    group: MULTI_CATALOG.groups[0],
    verifiedAccountName: undefined,
  });

  get.mockResolvedValueOnce({ data: MULTI_CATALOG });
  wrap(
    <CodexHarness
      groupId="codex-pool"
      mainAccount={{
        model_id: "model-gpt-5-4",
        group_id: "codex-pool",
        account_id: "acct-backup",
        account_name: "Backup Pro",
        reason: "initial_selection",
      }}
    />,
  );

  fireEvent.click(
    screen.getByRole("button", { name: "Agent & Model settings" }),
  );
  await screen.findByText("Backup Pro");
  const row = screen.getByRole("button", { name: "Quota" });
  expect(row.textContent).toContain("Backup Pro");
  expect(screen.queryByTestId("codex-alert")).toBeNull();

  fireEvent.click(row);
  expect(await screen.findByTestId("subscriptions-page")).toBeTruthy();
});
