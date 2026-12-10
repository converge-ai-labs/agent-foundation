// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ComposerSettings } from "../conversations/composer-settings";
import {
  AcpQuotaPanel,
  AcpQuotaSection,
  activeAcpUsageGroup,
  shortQuotaGroupName,
  useAcpQuotaAlert,
} from "./acp-usage";

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock("../transport/context", () => ({
  useTransport: () => ({ client: { GET: get, POST: post } }),
}));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const SAMPLE_USAGE = {
  status: "ready" as const,
  observed_at: "2026-12-10T04:00:00Z",
  checked_at: "2026-12-10T04:00:00Z",
  groups: [
    {
      name: "Gemini Models",
      buckets: [
        {
          id: "gemini-weekly",
          label: "Weekly Limit Remaining",
          window: "weekly",
          remaining_percent: 79,
          reset_at: "2026-12-13T02:16:39Z",
        },
        {
          id: "gemini-5h",
          label: "Five Hour Limit Remaining",
          window: "5h",
          remaining_percent: 97,
          reset_at: "2026-12-10T06:57:38Z",
        },
      ],
    },
    {
      name: "Claude and GPT models",
      buckets: [
        {
          id: "3p-weekly",
          label: "Weekly Limit Remaining",
          window: "weekly",
          remaining_percent: 50,
          reset_at: null,
        },
        {
          id: "3p-5h",
          label: "Five Hour Limit Remaining",
          window: "5h",
          remaining_percent: 15,
          reset_at: "2026-12-10T07:00:00Z",
        },
      ],
    },
  ],
};

function wrap(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return {
    client,
    ...render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>),
  };
}

function QuotaHarness({
  agentId,
  modelId,
  active = false,
}: {
  agentId: string;
  modelId?: string;
  active?: boolean;
}) {
  const alert = useAcpQuotaAlert(agentId, modelId, active);
  return (
    <div>
      {alert && <span data-testid="quota-alert">{alert}</span>}
      <ComposerSettings label="Gemini 4 Neon">
        <AcpQuotaPanel agentId={agentId} modelId={modelId} />
      </ComposerSettings>
    </div>
  );
}

it("matches the active model group and avoids guessing when multiple groups are unmatched", () => {
  expect(
    activeAcpUsageGroup(SAMPLE_USAGE.groups, "gemini-4-neon-high")?.name,
  ).toBe("Gemini Models");
  expect(
    activeAcpUsageGroup(SAMPLE_USAGE.groups, "claude-opus-5-5-high")?.name,
  ).toBe("Claude and GPT models");
  expect(activeAcpUsageGroup(SAMPLE_USAGE.groups, undefined)).toBeUndefined();
  expect(
    activeAcpUsageGroup(SAMPLE_USAGE.groups, "unknown-model"),
  ).toBeUndefined();
  expect(activeAcpUsageGroup([SAMPLE_USAGE.groups[0]], undefined)?.name).toBe(
    "Gemini Models",
  );
  expect(shortQuotaGroupName("Gemini Models")).toBe("Gemini");
  expect(shortQuotaGroupName("Claude and GPT models")).toBe("Claude / GPT");
  expect(shortQuotaGroupName("Custom Group")).toBe("Custom Group");
});

it("renders dual 5h and weekly rings inside Agent & Model, drills into details, and refreshes on demand", async () => {
  get.mockResolvedValueOnce({ data: SAMPLE_USAGE });
  post.mockResolvedValueOnce({
    data: {
      ...SAMPLE_USAGE,
      groups: [
        {
          ...SAMPLE_USAGE.groups[0],
          buckets: [
            SAMPLE_USAGE.groups[0].buckets[0],
            { ...SAMPLE_USAGE.groups[0].buckets[1], remaining_percent: 82 },
          ],
        },
        SAMPLE_USAGE.groups[1],
      ],
    },
  });

  wrap(<QuotaHarness agentId="acp-antigravity" modelId="gemini-4-neon-high" />);

  fireEvent.click(
    screen.getByRole("button", { name: "Agent & Model settings" }),
  );

  const quotaRow = await screen.findByRole("button", {
    name: "Gemini · Antigravity 5h quota: 97% left · Weekly: 79% left",
  });
  expect(quotaRow.hasAttribute("data-low")).toBe(false);
  expect(quotaRow.textContent).toContain("Gemini");
  expect(quotaRow.textContent).toContain("5h");
  expect(quotaRow.textContent).toContain("97%");
  expect(quotaRow.textContent).toContain("Weekly");
  expect(quotaRow.textContent).toContain("79%");
  expect(screen.queryByTestId("quota-alert")).toBeNull();

  fireEvent.click(quotaRow);
  expect(await screen.findByText("Antigravity quota")).toBeTruthy();
  expect(screen.getByText("Gemini Models")).toBeTruthy();
  expect(screen.getByText("Claude and GPT models")).toBeTruthy();
  expect(screen.getByText("Active")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Refresh quota" }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith(
      "/api/acp-agents/{agent_id}/usage/refresh",
      { params: { path: { agent_id: "acp-antigravity" } } },
    ),
  );

  fireEvent.click(
    screen.getByRole("button", { name: "Back to Agent & Model settings" }),
  );
  await screen.findByRole("button", {
    name: "Gemini · Antigravity 5h quota: 82% left · Weekly: 79% left",
  });
});

it("marks low quota for the active Claude group, surfaces a trigger alert, and hides in API-key mode", async () => {
  get.mockResolvedValueOnce({ data: SAMPLE_USAGE });
  wrap(
    <QuotaHarness agentId="acp-antigravity" modelId="claude-opus-5-5-high" />,
  );

  expect((await screen.findByTestId("quota-alert")).textContent).toBe(
    "Antigravity quota low: 5h 15% left",
  );

  fireEvent.click(
    screen.getByRole("button", { name: "Agent & Model settings" }),
  );
  const quotaRow = await screen.findByRole("button", {
    name: "Claude / GPT · Antigravity 5h quota: 15% left · Weekly: 50% left",
  });
  expect(quotaRow.hasAttribute("data-low")).toBe(true);
  expect(quotaRow.textContent).toContain("Claude / GPT");

  cleanup();
  get.mockResolvedValueOnce({
    data: {
      status: "api_key",
      groups: [],
      checked_at: "2026-12-10T04:00:00Z",
      error: "Quota is not available when using a Gemini API key.",
    },
  });
  wrap(<QuotaHarness agentId="acp-antigravity" />);
  fireEvent.click(
    screen.getByRole("button", { name: "Agent & Model settings" }),
  );
  await waitFor(() => {
    expect(get).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("button", { name: /quota/i })).toBeNull();
    expect(screen.queryByTestId("quota-alert")).toBeNull();
  });
});

it("retains last-known groups on stale unavailable responses and refetches when a turn settles", async () => {
  get
    .mockResolvedValueOnce({
      data: {
        ...SAMPLE_USAGE,
        status: "unavailable",
        error: "Antigravity quota check timed out.",
      },
    })
    .mockResolvedValueOnce({ data: SAMPLE_USAGE });

  const { rerender, client } = wrap(
    <QuotaHarness
      agentId="acp-antigravity"
      modelId="gemini-4-neon-high"
      active={true}
    />,
  );
  fireEvent.click(
    screen.getByRole("button", { name: "Agent & Model settings" }),
  );
  const quotaRow = await screen.findByRole("button", {
    name: "Gemini · Antigravity 5h quota: 97% left · Weekly: 79% left",
  });
  expect(quotaRow.hasAttribute("data-stale")).toBe(true);
  fireEvent.click(quotaRow);
  expect(
    await screen.findByText("Refresh failed; showing last known quota."),
  ).toBeTruthy();

  rerender(
    <QueryClientProvider client={client}>
      <QuotaHarness
        agentId="acp-antigravity"
        modelId="gemini-4-neon-high"
        active={false}
      />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
});

it("renders the Settings Antigravity quota section and shows AI Studio guidance for API keys", async () => {
  get.mockResolvedValueOnce({ data: SAMPLE_USAGE });
  wrap(<AcpQuotaSection agentId="acp-antigravity" />);
  expect(await screen.findByText("Gemini Models")).toBeTruthy();
  expect(screen.getByText("Claude and GPT models")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Refresh" })).toBeTruthy();

  cleanup();
  get.mockResolvedValueOnce({
    data: {
      status: "api_key",
      groups: [],
      checked_at: "2026-12-10T04:00:00Z",
    },
  });
  wrap(<AcpQuotaSection agentId="acp-antigravity" />);
  expect(
    await screen.findByText(
      "Quota is unavailable when signed in with a Gemini API key.",
    ),
  ).toBeTruthy();
  expect(
    screen.getByRole("link", { name: "View usage in Google AI Studio ↗" }),
  ).toBeTruthy();
});

it("falls back to View details without Active badge or false alert when multiple groups have no confirmed model", async () => {
  get.mockResolvedValueOnce({ data: SAMPLE_USAGE });
  wrap(<QuotaHarness agentId="acp-antigravity" modelId={undefined} />);

  fireEvent.click(
    screen.getByRole("button", { name: "Agent & Model settings" }),
  );
  await screen.findByText("View details");
  const row = screen.getByRole("button", { name: "Quota" });
  expect(row.textContent).toContain("View details");
  expect(screen.queryByTestId("quota-alert")).toBeNull();

  fireEvent.click(row);
  expect(await screen.findByText("Gemini Models")).toBeTruthy();
  expect(screen.getByText("Claude and GPT models")).toBeTruthy();
  expect(screen.queryByText("Active")).toBeNull();
});
