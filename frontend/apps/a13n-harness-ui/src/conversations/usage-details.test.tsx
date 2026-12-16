// @vitest-environment jsdom
import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { DebugProvider } from "../shell/debug";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import type { Schema } from "../transport/client";
import { GuestAccessContext } from "../transport/context";
import { ContextDetails, UsageDetails } from "./usage-details";

afterEach(() => {
  cleanup();
  localStorage.clear();
  delete document.documentElement.dataset.debug;
});

const root: Schema<"UsageTotals"> = {
  model_requests: 2,
  provider_receipts: 0,
  tokens: [
    ["input_tokens", 12000],
    ["output_tokens", 3456],
    ["cache_read_tokens", 8000],
    ["cache_write_tokens", 1000],
  ],
  model_cost_usd: "0.125",
  unknown_model_costs: 0,
  provider_costs: [],
  unknown_provider_costs: 0,
  omitted_currency_receipts: 0,
};
const zero = { ...root, model_requests: 0, tokens: [], model_cost_usd: "0" };
const usage: Schema<"ThreadUsageView"> = {
  thread_id: "one",
  first_observed_at: "2026-01-01T00:00:00Z",
  observed_through: "2026-01-01T00:01:00Z",
  root,
  descendants: { ...root, model_cost_usd: "0.3", unknown_model_costs: 1 },
  combined: {
    ...root,
    model_requests: 4,
    model_cost_usd: "0.425",
    unknown_model_costs: 1,
  },
  models: [
    ["provider/root-model", root],
    [
      "provider/child-model",
      { ...root, model_requests: 1, model_cost_usd: "0.3" },
    ],
  ],
  other_models: { ...zero, model_requests: 1, unknown_model_costs: 1 },
  recent_runs: [],
  other_runs: zero,
};

it("opens analytics in the Router with the current Thread filter", () => {
  function Analytics() {
    return (
      <h1>
        Usage for {new URLSearchParams(useLocation().search).get("thread_id")}
      </h1>
    );
  }
  render(
    <MemoryRouter initialEntries={["/threads/one"]}>
      <Routes>
        <Route path="/threads/one" element={<UsageDetails usage={usage} />} />
        <Route path="/usage" element={<Analytics />} />
      </Routes>
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("link", { name: "Open analytics" }));
  expect(screen.getByRole("heading", { name: "Usage for one" })).toBeTruthy();
});

it("does not offer owner analytics in a shared Thread", () => {
  render(
    <MemoryRouter
      basename="/share/share-a"
      initialEntries={["/share/share-a/threads/one"]}
    >
      <GuestAccessContext
        value={{
          title: null,
          grant: {
            share_id: "share-a",
            target_id: "one",
            scope: "thread",
            permission: "view",
            created_at: "2026-10-19",
            expires_at: "2026-10-20",
          },
        }}
      >
        <UsageDetails usage={usage} />
      </GuestAccessContext>
    </MemoryRouter>,
  );
  expect(screen.getByText("Model cost - USD")).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Open analytics" })).toBeNull();
});

function number(label: string) {
  return screen.getAllByText(label, { selector: "dt" })[0].nextElementSibling!
    .textContent;
}

it("switches model scope without treating a subagent media source as extra usage", () => {
  const child = { ...root, model_requests: 1, model_cost_usd: "0.3" };
  render(
    <DebugProvider>
      <UsageDetails
        usage={{
          ...usage,
          model_scopes: [
            {
              name: "provider/root-model",
              root,
              descendants: zero,
              combined: root,
            },
            {
              name: "provider/media-model",
              root: zero,
              descendants: child,
              combined: child,
            },
          ],
          groups: [
            {
              model: "provider/media-model",
              agent_instance_id: "agent-child",
              descendant: true,
              source: "files.media_understanding",
              reported_models: ["gateway-media-v2"],
              totals: child,
            },
          ],
        }}
      />
    </DebugProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "This chat" }));
  expect(screen.getByText("provider/root-model")).toBeTruthy();
  expect(screen.queryByText("provider/media-model")).toBeNull();
  expect(number("Model cost - USD")).toBe("$0.1250");
  fireEvent.click(screen.getByRole("button", { name: "Subagents" }));
  expect(screen.queryByText("provider/root-model")).toBeNull();
  expect(screen.getByText("provider/media-model")).toBeTruthy();
  expect(screen.getByText(/Reported models: gateway-media-v2/)).toBeTruthy();
  fireEvent.click(screen.getByText("Agents and sources"));
  expect(
    screen.getByText("Subagent - Media understanding - view"),
  ).toBeTruthy();
  expect(screen.queryByText("agent-child")).toBeNull();
  fireEvent.keyDown(window, {
    key: "d",
    code: "KeyD",
    ctrlKey: true,
    altKey: true,
  });
  expect(screen.getByText("agent-child")).toBeTruthy();
});

it("shows reported zero cache rates for models and attributes ACP usage to the external agent", () => {
  const reportedZero: typeof root = {
    ...root,
    tokens: [
      ["input_tokens", 10],
      ["output_tokens", 5],
      ["cache_read_tokens", 0],
      ["cache_write_tokens", 0],
    ],
  };
  render(
    <UsageDetails
      usage={{
        ...usage,
        model_scopes: [
          {
            name: "peer-model",
            root: reportedZero,
            descendants: zero,
            combined: reportedZero,
          },
        ],
        groups: [
          {
            model: "peer-model",
            agent_instance_id: "agent-peer",
            descendant: false,
            source: "acp",
            totals: reportedZero,
          },
        ],
      }}
    />,
  );
  fireEvent.click(screen.getByText("By model"));
  fireEvent.click(screen.getByText("peer-model"));
  expect(screen.getAllByText("0.0%")).toHaveLength(2);
  fireEvent.click(screen.getByText("Agents and sources"));
  expect(screen.getByText(/External ACP agent/)).toBeTruthy();
  expect(screen.getAllByText("0.0%")).toHaveLength(2);
  expect(
    screen
      .getAllByText("Cache write")
      .filter((label) => label.nextElementSibling?.textContent === "0"),
  ).toHaveLength(2);
});

it("estimates input groups by character weight and measures shares against the full window", () => {
  const request: Schema<"ContextUsageView"> = {
    thread_id: "one",
    input_tokens: 1000,
    output_tokens: 200,
    context_window: 4000,
    context_breakdown: {
      counted_input_characters: 100,
      groups: {
        skills: {
          characters: 25,
          items: {
            sample: { characters: 20 },
          },
        },
        conversation: { characters: 75 },
      },
    },
  };
  const view = render(
    <ContextDetails compact used={1200} capacity={4000} request={request} />,
  );
  expect(screen.getByText("250")).toBeTruthy();
  expect(screen.getByText("6.3%")).toBeTruthy();
  expect(screen.getByRole("meter").getAttribute("aria-valuenow")).toBe("1200");
  expect(screen.queryByRole("button", { name: /Conversation/ })).toBeNull();
  const skills = screen.getByRole("button", { name: /Skills/ });
  expect(skills.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(skills);
  expect(skills.getAttribute("aria-expanded")).toBe("true");
  expect(screen.getByText("sample")).toBeTruthy();
  view.rerender(
    <ContextDetails
      compact
      used={1200}
      capacity={4000}
      request={{
        ...request,
        context_breakdown: {
          ...request.context_breakdown!,
          unmeasured_content: ["other"],
        },
      }}
    />,
  );
  expect(screen.getByText("250")).toBeTruthy();
  expect(screen.getByText("Of window")).toBeTruthy();
  const segments = screen.getByRole("meter").children;
  expect(segments).toHaveLength(3);
  expect((segments[0] as HTMLElement).style.width).toBe("6.25%");
  expect((segments[1] as HTMLElement).style.width).toBe("18.75%");
  view.rerender(
    <ContextDetails
      compact
      used={1200}
      capacity={4000}
      request={{
        ...request,
        input_audio_tokens: 100,
        context_breakdown: {
          ...request.context_breakdown!,
          unmeasured_content: ["audio", "other"],
        },
      }}
    />,
  );
  expect(screen.getByText("225")).toBeTruthy();
  expect(screen.getByText("5.6%")).toBeTruthy();
});
