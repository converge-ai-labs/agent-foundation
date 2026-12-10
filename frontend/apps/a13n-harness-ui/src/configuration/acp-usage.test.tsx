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
import {
  AcpQuotaRing,
  AcpQuotaSection,
  activeAcpUsageGroup,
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

it("matches the active model group for Gemini and third-party models", () => {
  expect(
    activeAcpUsageGroup(SAMPLE_USAGE.groups, "gemini-4-neon-high")?.name,
  ).toBe("Gemini Models");
  expect(
    activeAcpUsageGroup(SAMPLE_USAGE.groups, "claude-opus-5-5-high")?.name,
  ).toBe("Claude and GPT models");
});

it("renders the circular 5h quota ring, opens the popover, and refreshes on demand", async () => {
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

  wrap(<AcpQuotaRing agentId="acp-antigravity" modelId="gemini-4-neon-high" />);

  const trigger = await screen.findByRole("button", {
    name: "Antigravity 5h quota: 97% left · Weekly: 79% left",
  });
  expect(trigger.hasAttribute("data-low")).toBe(false);

  fireEvent.click(trigger);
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
  await screen.findByRole("button", {
    name: "Antigravity 5h quota: 82% left · Weekly: 79% left",
  });
});

it("marks low 5h quota for the active Claude group and hides the ring in API-key mode", async () => {
  get.mockResolvedValueOnce({ data: SAMPLE_USAGE });
  wrap(
    <AcpQuotaRing agentId="acp-antigravity" modelId="claude-opus-5-5-high" />,
  );
  const trigger = await screen.findByRole("button", {
    name: "Antigravity 5h quota: 15% left · Weekly: 50% left",
  });
  expect(trigger.hasAttribute("data-low")).toBe(true);

  cleanup();
  get.mockResolvedValueOnce({
    data: {
      status: "api_key",
      groups: [],
      checked_at: "2026-12-10T04:00:00Z",
      error: "Quota is not available when using a Gemini API key.",
    },
  });
  const { container } = wrap(<AcpQuotaRing agentId="acp-antigravity" />);
  await waitFor(() => {
    expect(get).toHaveBeenCalledTimes(2);
    expect(container.querySelector("button")).toBeNull();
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
    <AcpQuotaRing
      agentId="acp-antigravity"
      modelId="gemini-4-neon-high"
      active={true}
    />,
  );
  const trigger = await screen.findByRole("button", {
    name: "Antigravity 5h quota: 97% left · Weekly: 79% left",
  });
  expect(trigger.hasAttribute("data-stale")).toBe(true);
  fireEvent.click(trigger);
  expect(
    await screen.findByText("Refresh failed; showing last known quota."),
  ).toBeTruthy();

  rerender(
    <QueryClientProvider client={client}>
      <AcpQuotaRing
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
