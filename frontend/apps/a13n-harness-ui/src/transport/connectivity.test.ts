import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { PageState } from "../page-lifecycle";
import { isConnectionError, NetworkError } from "./client";
import { ConnectivityStore } from "./connectivity";

function setup() {
  let page: PageState = { phase: "visible", online: true, generation: 0 };
  let observe: (next: PageState, previous: PageState) => void;
  const wakeRealtime = vi.fn();
  const store = new ConnectivityStore(isConnectionError, wakeRealtime, {
    getSnapshot: () => page,
    subscribe: (callback) => {
      observe = callback;
      return () => {};
    },
  });
  const setPage = (patch: Partial<PageState>) => {
    const previous = page;
    page = { ...page, ...patch };
    observe(page, previous);
  };
  const publish = vi.fn();
  const onFailure = vi.fn();
  const probe = vi.fn(
    async (_signal: AbortSignal): Promise<() => void> => publish,
  );
  return { store, wakeRealtime, setPage, publish, onFailure, probe };
}

const network = () => new NetworkError(new TypeError("fetch failed"));
const tick = () => vi.advanceTimersByTimeAsync(0);
beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

it("hides short server outages and displays then clears the recovered status for a sustained outage", async () => {
  const { store, probe, onFailure } = setup();
  const stop = store.start(probe, onFailure);
  await tick();
  expect(store.getSnapshot()).toMatchObject({
    phase: "reachable",
    verification: 1,
    recoveryEpoch: 0,
  });
  probe.mockRejectedValueOnce(network());
  store.suspect(network());
  await tick();
  expect(store.getSnapshot()).toMatchObject({
    phase: "unreachable",
    notice: "hidden",
  });
  await vi.advanceTimersByTimeAsync(1000);
  expect(store.getSnapshot()).toMatchObject({
    phase: "reachable",
    notice: "hidden",
    recoveryEpoch: 1,
  });
  probe.mockRejectedValueOnce(network()).mockRejectedValueOnce(network());
  store.suspect();
  await tick();
  await vi.advanceTimersByTimeAsync(1499);
  expect(store.getSnapshot().notice).toBe("hidden");
  await vi.advanceTimersByTimeAsync(1);
  expect(store.getSnapshot().notice).toBe("reconnecting");
  store.retryNow();
  await tick();
  expect(store.getSnapshot()).toMatchObject({
    notice: "reconnected",
    recoveryEpoch: 2,
  });
  await vi.advanceTimersByTimeAsync(1500);
  expect(store.getSnapshot().notice).toBe("hidden");
  stop();
});

it("reports browser offline immediately, replaces stale probes, and fences publication across two outages", async () => {
  const { store, probe, publish, onFailure, setPage, wakeRealtime } = setup();
  let unlock!: (publish: () => void) => void;
  const old = new Promise<() => void>((resolve) => {
    unlock = resolve;
  });
  const stale = vi.fn();
  probe.mockReturnValueOnce(old);
  const stop = store.start(probe, onFailure);
  store.retryNow();
  expect(wakeRealtime).toHaveBeenCalledOnce();
  expect(probe).toHaveBeenCalledOnce();
  setPage({ online: false });
  expect(probe.mock.calls[0][0].aborted).toBe(true);
  expect(store.getSnapshot().notice).toBe("offline");
  setPage({ online: true });
  await tick();
  setPage({ online: false });
  unlock(stale);
  await tick();
  expect(stale).not.toHaveBeenCalled();
  expect(store.getSnapshot()).toMatchObject({
    phase: "unreachable",
    notice: "offline",
    recoveryEpoch: 1,
  });
  setPage({ online: true });
  await tick();
  expect(publish).toHaveBeenCalledTimes(2);
  expect(store.getSnapshot().recoveryEpoch).toBe(2);
  stop();
});

it("bounds a hung check, parks in quiescence, and keeps HTTP reachable during WS-only degradation", async () => {
  const { store, probe, onFailure, setPage } = setup();
  const stop = store.start(probe, onFailure);
  await tick();
  store.suspect();
  await tick();
  expect(store.getSnapshot()).toMatchObject({
    phase: "reachable",
    notice: "hidden",
    recoveryEpoch: 0,
  });
  probe.mockReturnValueOnce(new Promise(() => {}));
  store.suspect();
  setPage({ phase: "grace" });
  setPage({ phase: "quiesced", generation: 1 });
  await vi.advanceTimersByTimeAsync(10000);
  expect(store.getSnapshot().recoveryEpoch).toBe(0);
  expect(store.getSnapshot().phase).toBe("reachable");
  probe.mockReturnValueOnce(new Promise(() => {}));
  setPage({ phase: "visible", generation: 2 });
  await vi.advanceTimersByTimeAsync(5000);
  expect(store.getSnapshot().phase).toBe("unreachable");
  store.realtimeReady();
  await tick();
  expect(store.getSnapshot().recoveryEpoch).toBe(1);
  expect(onFailure).not.toHaveBeenCalled();
  stop();
});

it("does not unlock an access lifetime after an incompatible scoped check", async () => {
  const { store, probe, onFailure, setPage } = setup();
  const stop = store.start(probe, onFailure);
  await tick();
  expect(store.canSubmit()).toBe(true);
  setPage({ online: false });
  const error = new Error("Incompatible listener");
  probe.mockRejectedValueOnce(error);
  setPage({ online: true });
  await tick();
  expect(onFailure).toHaveBeenCalledWith(error);
  expect(store.canSubmit()).toBe(false);
  expect(store.getSnapshot().recoveryEpoch).toBe(0);
  store.retryNow();
  await tick();
  expect(store.canSubmit()).toBe(true);
  expect(store.getSnapshot().recoveryEpoch).toBe(1);
  stop();
});
