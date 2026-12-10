// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { CopilotAllowance } from "./provider-usage";
import { createTransport } from "../transport/client";
import { TransportContext } from "../transport/context";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("refreshes Copilot independently and retains its last quota after a failed refresh", async () => {
  let calls = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      expect(new URL(request.url).pathname).toBe(
        "/api/subscriptions/copilot/usage",
      );
      calls++;
      return new Response(
        JSON.stringify(
          calls === 1
            ? {
                quota_snapshots: {
                  chat: { unlimited: true },
                  premium_models: {
                    percent_remaining: 35,
                    overage_permitted: false,
                  },
                },
                quota_reset_date: "2030-02-01T00:00:00Z",
              }
            : { detail: "Provider unavailable" },
        ),
        {
          status: calls === 1 ? 200 : 503,
          headers: { "Content-Type": "application/json" },
        },
      );
    }),
  );
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <TransportContext value={createTransport("", () => {})}>
        <CopilotAllowance identity="native:user" ready />
      </TransportContext>
    </QueryClientProvider>,
  );
  await screen.findByText("Premium models - 35% left");
  expect(screen.getByText("Chat - Unlimited")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Refresh allowance" }));
  await screen.findByRole("alert");
  expect(calls).toBe(2);
  expect(screen.getByText("Premium models - 35% left")).toBeTruthy();
});
