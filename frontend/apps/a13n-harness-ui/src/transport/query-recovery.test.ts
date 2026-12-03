import { InfiniteQueryObserver, QueryObserver } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, isConnectionError, NetworkError } from "./client";
import { ConnectivityStore } from "./connectivity";
import { createQueries, recoverQueries } from "./query-recovery";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());
const tick = () => vi.advanceTimersByTimeAsync(0);

it.each(["forward", "backward"] as const)(
  "repeats only the failed %s page, not the cached window",
  async (direction) => {
    const queryClient = createQueries();
    const connection = new ConnectivityStore(isConnectionError, () => {});
    const offRecovery = recoverQueries(queryClient, connection);
    const probe = vi.fn(async () => () => {});
    const stop = connection.start(probe, vi.fn());
    let unavailable = false;
    const queryFn = vi.fn(async ({ pageParam }: { pageParam: number }) => {
      if (unavailable) {
        const error = new NetworkError(null);
        connection.suspect(error);
        throw error;
      }
      return pageParam;
    });
    const observer = new InfiniteQueryObserver(queryClient, {
      queryKey: ["pages"],
      queryFn,
      initialPageParam: 5,
      getNextPageParam: (last: number) => last + 1,
      getPreviousPageParam: (first: number) => first - 1,
    });
    const unsubscribe = observer.subscribe(() => {});
    await tick();
    unavailable = true;
    probe.mockRejectedValueOnce(new ApiError("Gateway unavailable", 503));
    await (direction === "forward"
      ? observer.fetchNextPage()
      : observer.fetchPreviousPage());
    expect(connection.getSnapshot().phase).toBe("unreachable");
    const failed = observer.getCurrentResult();
    expect(
      direction === "forward"
        ? failed.isFetchNextPageError
        : failed.isFetchPreviousPageError,
    ).toBe(true);
    expect(connection.owns(failed.error)).toBe(true);
    unavailable = false;
    connection.realtimeReady();
    await tick();
    const wanted = direction === "forward" ? 6 : 4;
    expect(queryFn.mock.calls.map(([input]) => input.pageParam)).toEqual([
      5,
      wanted,
      wanted,
    ]);
    expect(observer.getCurrentResult().data?.pages).toEqual(
      direction === "forward" ? [5, 6] : [4, 5],
    );
    expect(connection.getSnapshot().recoveryEpoch).toBe(1);
    unsubscribe();
    offRecovery();
    stop();
    queryClient.clear();
  },
);

it("releases a local failure after one retry when the same listener is healthy", async () => {
  const queryClient = createQueries();
  const connection = new ConnectivityStore(isConnectionError, () => {});
  const offRecovery = recoverQueries(queryClient, connection);
  const stop = connection.start(async () => () => {}, vi.fn());
  await tick();
  const queryFn = vi.fn(async () => {
    const error = new NetworkError(null);
    connection.suspect(error);
    throw error;
  });
  const observer = new QueryObserver(queryClient, {
    queryKey: ["isolated"],
    queryFn,
  });
  const unsubscribe = observer.subscribe(() => {});
  await tick();
  expect(queryFn).toHaveBeenCalledTimes(2);
  expect(connection.getSnapshot()).toMatchObject({
    phase: "reachable",
    recoveryEpoch: 0,
  });
  expect(observer.getCurrentResult().status).toBe("error");
  expect(connection.owns(observer.getCurrentResult().error)).toBe(false);
  unsubscribe();
  offRecovery();
  stop();
  queryClient.clear();
});
