// @vitest-environment jsdom
import { StrictMode } from "react";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import type { Schema } from "../../shared/api";
import { PendingSubscriptions } from "./pending-subscriptions";
import { subscriptionPlan, subscriptionStore } from "./event-drafts";
const http = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
const identity = vi.hoisted(() => ({ id: "usr_a" }));
vi.mock("../../auth/context", () => ({
  useClient: () => ({ workspace: () => http }),
  useAuth: () => ({ data: { user: { value: identity } } }),
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({ workspace: { id: "ws_a" }, can: () => true }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
const connection = {
  id: "conn_a",
  workspace_id: "ws_a",
  connector_provider_id: "cprov_a",
  status: "ready",
  enabled: true,
  authorization_pending: false,
} as Schema["Connection"];
const draft = {
  name: "Issues",
  event_type: "GITHUB_ISSUE",
  parameters: {},
  target: { mode: "store_only" as const },
};
const store = () => subscriptionStore("usr_a", "ws_a", "conn_a");
function mount(value = connection) {
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  http.GET.mockResolvedValue({
    data: { configured: true, version: 1 },
    response: new Response(),
  });
  const tree = (resource: Schema["Connection"]) => (
    <StrictMode>
      <QueryClientProvider client={cache}>
        <PendingSubscriptions connection={resource} onView={() => {}} />
      </QueryClientProvider>
    </StrictMode>
  );
  const view = render(tree(value));
  return {
    ...view,
    update: (resource: Schema["Connection"]) => view.rerender(tree(resource)),
  };
}
afterEach(() => {
  cleanup();
  sessionStorage.clear();
  vi.resetAllMocks();
  identity.id = "usr_a";
});
it("waits for authoritative readiness and resumes once even in StrictMode", async () => {
  store().write(subscriptionPlan("conn_a", [draft]));
  http.POST.mockResolvedValue({
    data: { id: "ctrig_a" },
    response: new Response(),
  });
  const view = mount({
    ...connection,
    status: "pending",
    authorization_pending: true,
  });
  await screen.findByText(
    "Complete authorization to create the selected subscriptions.",
  );
  expect(http.POST).not.toHaveBeenCalled();
  view.update(connection);
  await screen.findByText("Subscription saved");
  expect(http.POST).toHaveBeenCalledTimes(1);
  view.unmount();
  mount();
  await screen.findByText("Subscription saved");
  expect(http.POST).toHaveBeenCalledTimes(1);
});
it("keeps partial success across refresh and retries only failed requests", async () => {
  const plan = subscriptionPlan("conn_a", [
    draft,
    { ...draft, name: "Pull requests", event_type: "GITHUB_PR" },
  ]);
  store().write(plan);
  http.POST.mockResolvedValueOnce({
    data: { id: "ctrig_a" },
    response: new Response(),
  }).mockRejectedValueOnce(new Error("Try later"));
  const view = mount();
  await screen.findByText("Try later");
  view.unmount();
  mount();
  await screen.findByText("Needs retry");
  expect(http.POST).toHaveBeenCalledTimes(2);
  http.POST.mockResolvedValueOnce({
    data: { id: "ctrig_b" },
    response: new Response(),
  });
  await userEvent.click(
    screen.getByRole("button", { name: "Retry unfinished subscriptions" }),
  );
  await waitFor(() =>
    expect(screen.getAllByText("Subscription saved")).toHaveLength(2),
  );
  expect(http.POST.mock.calls[2]).toEqual(http.POST.mock.calls[1]);
});
it("never resumes another user's pending selections", async () => {
  store().write(subscriptionPlan("conn_a", [draft]));
  identity.id = "usr_b";
  mount();
  expect(http.GET).not.toHaveBeenCalled();
  expect(screen.queryByText("Selected event subscriptions")).toBeNull();
  expect(http.POST).not.toHaveBeenCalled();
});
