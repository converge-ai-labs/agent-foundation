import { beforeEach, afterEach, expect, it, vi } from "vitest";
import type { Client } from "../../service-client";
import {
  subscriptionPlan,
  subscriptionStore,
  submitSubscriptions,
} from "./event-drafts";
const draft = {
  name: "Issues",
  event_type: "GITHUB_ISSUE",
  parameters: { repo: "owner/repo" },
  target: { mode: "store_only" as const },
};
beforeEach(() => {
  const entries = new Map<string, string>();
  vi.stubGlobal("sessionStorage", {
    get length() {
      return entries.size;
    },
    getItem: (key: string) => entries.get(key) ?? null,
    setItem: (key: string, value: string) => entries.set(key, value),
    removeItem: (key: string) => entries.delete(key),
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
it("keeps replay keys through refresh and isolates drafts by user, workspace and connection", () => {
  const store = subscriptionStore("usr_a", "ws_a", "conn_a");
  const plan = subscriptionPlan("conn_a", [draft]);
  store.write(plan);
  expect(subscriptionStore("usr_a", "ws_a", "conn_a").read()).toEqual(plan);
  for (const scope of [
    ["usr_b", "ws_a", "conn_a"],
    ["usr_a", "ws_b", "conn_a"],
    ["usr_a", "ws_a", "conn_b"],
  ])
    expect(subscriptionStore(scope[0], scope[1], scope[2]).read()).toBeNull();
  vi.spyOn(Date, "now").mockReturnValue(plan.expiresAt + 1);
  expect(store.read()).toBeNull();
  expect(sessionStorage.length).toBe(0);
});
it("replays a lost acknowledgement with the original key and skips successful subscriptions", async () => {
  const store = subscriptionStore("usr_a", "ws_a", "conn_a");
  const plan = subscriptionPlan("conn_a", [
    draft,
    { ...draft, event_type: "GITHUB_PR" },
  ]);
  store.write(plan);
  const POST = vi
    .fn()
    .mockResolvedValueOnce({
      data: { id: "ctrig_1" },
      response: new Response(),
    })
    .mockRejectedValueOnce(new Error("Response lost"))
    .mockResolvedValueOnce({
      data: { id: "ctrig_2" },
      response: new Response(),
    });
  const client = { workspace: () => ({ POST }) } as unknown as Client;
  await submitSubscriptions(client, "ws_a", plan, store.write);
  expect(store.read()?.items.map((item) => item.state)).toEqual([
    "created",
    "failed",
  ]);
  await submitSubscriptions(client, "ws_a", store.read()!, store.write);
  expect(POST).toHaveBeenCalledTimes(2);
  await submitSubscriptions(client, "ws_a", store.read()!, store.write, true);
  expect(POST).toHaveBeenCalledTimes(3);
  expect(POST.mock.calls[2]).toEqual(POST.mock.calls[1]);
  expect(store.read()?.items.map((item) => item.triggerId)).toEqual([
    "ctrig_1",
    "ctrig_2",
  ]);
});
it("persists interrupted state before sending and refuses to send when storage fails", async () => {
  const plan = subscriptionPlan("conn_a", [draft]);
  const POST = vi.fn();
  const client = { workspace: () => ({ POST }) } as unknown as Client;
  await expect(
    submitSubscriptions(client, "ws_a", plan, () => {
      throw new Error("Full");
    }),
  ).rejects.toThrow("Full");
  expect(POST).not.toHaveBeenCalled();
});
