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
import { AcpQuotaRing } from "./acp-usage";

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
