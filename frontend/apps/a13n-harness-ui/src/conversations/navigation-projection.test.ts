// @vitest-environment node

import { expect, it } from "vitest";
import type { Schema } from "../transport/client";
import {
  groupProjectNavigationRows,
  projectNavigationOwners,
  projectRowVisibility,
  reconcileNavigationRows,
} from "./navigation-projection";

type Thread = Schema<"ThreadSummary">;
function thread(thread_id: string, values: Partial<Thread> = {}): Thread {
  return {
    thread_id,
    title: thread_id,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    continuation_state: "initial",
    configuration: {
      project_id: "project",
      environment_profile_id: "local",
      version: 1,
      agent_source: { kind: "agent", id: "assistant" },
    },
    root_activity: { state: "inactive" },
    archived: false,
    metadata_version: 1,
    role: "ordinary",
    ...values,
  };
}
const included = (item: Thread) =>
  !item.archived || item.role === "coordinator";

it("uses selected detail across pagination, then accepts a newer first-page observation", () => {
  const selected = thread("selected", {
    title: "Detail",
    unread: false,
    read_state_version: 1,
  });
  const reading = thread("selected", {
    title: "Stale tracker",
    unread: true,
    read_state_version: 3,
  });
  const results = new Map([["selected", { thread: reading, observedAt: 1 }]]);
  const page = { rows: [{ thread: thread("selected") }], observedAt: 2 };
  const older = { rows: [{ thread: thread("other") }], observedAt: 4 };
  const reconcile = (observedAt: number) =>
    reconcileNavigationRows(
      [{ ...page, observedAt }, older],
      results,
      included,
      selected,
      3,
      () => false,
    ).observed;
  expect(reconcile(2).get("selected")?.thread).toMatchObject({
    title: "Detail",
    unread: true,
    read_state_version: 3,
  });
  expect(reconcile(5).get("selected")?.thread).toMatchObject({
    title: "selected",
    unread: true,
    read_state_version: 3,
  });
});

it("anchors off-page owners, counts only live workers and ignores old evidence after a refreshed zero", () => {
  const owner = thread("owner", {
    role: "coordinator",
    archived: true,
    unarchived_worker_count: 0,
  });
  const worker = thread("worker", {
    role: "worker",
    coordinator_thread_id: "owner",
    root_activity: { state: "running" },
  });
  const { observed, ownerIds, anchoredOwnerIds } = reconcileNavigationRows(
    [{ rows: [{ thread: worker }], observedAt: 6 }],
    new Map(),
    included,
    worker,
    8,
    () => false,
  );
  expect([...ownerIds]).toEqual(["owner"]);
  expect([...anchoredOwnerIds]).toEqual(["owner"]);
  const projection = projectNavigationOwners(
    observed,
    ownerIds,
    [owner],
    7,
    included,
  );
  expect(projection.activeWorkerCounts.get("owner")).toBe(1);
  expect(projection.ownersWithObservedWorkers.has("owner")).toBe(true);
  expect(
    groupProjectNavigationRows(
      observed.values(),
      anchoredOwnerIds,
      projection.activeWorkerCounts,
      () => false,
    ).activeRows.map((row) => row.thread.thread_id),
  ).toEqual(["owner"]);
  observed.set("owner", { thread: owner, observedAt: 9 });
  expect(
    projectNavigationOwners(
      observed,
      ownerIds,
      [],
      0,
      included,
    ).ownersWithObservedWorkers.has("owner"),
  ).toBe(false);
  observed.set("worker", {
    thread: { ...worker, root_activity: { state: "inactive" } },
    observedAt: 10,
  });
  const idle = projectNavigationOwners(observed, ownerIds, [], 0, included);
  expect(idle.activeWorkerCounts.size).toBe(0);
  expect(
    groupProjectNavigationRows(
      observed.values(),
      anchoredOwnerIds,
      idle.activeWorkerCounts,
      () => false,
    ).recentRows.map((row) => row.thread.thread_id),
  ).toEqual(["owner"]);
});

it("drops archived owners of idle unselected workers and excludes archived rows from unread counts", () => {
  const archivedOwner = thread("archived-owner", {
    role: "coordinator",
    archived: true,
    unread: true,
    read_state_version: 2,
  });
  const idleWorker = thread("idle-worker", {
    role: "worker",
    coordinator_thread_id: "archived-owner",
  });
  const { observed, ownerIds, anchoredOwnerIds } = reconcileNavigationRows(
    [{ rows: [{ thread: idleWorker }], observedAt: 5 }],
    new Map([["archived-owner", { thread: archivedOwner, observedAt: 6 }]]),
    included,
    undefined,
    0,
    (id) => id === "archived-owner",
  );
  expect([...ownerIds]).toEqual(["archived-owner"]);
  expect([...anchoredOwnerIds]).toEqual([]);
  expect(observed.has("archived-owner")).toBe(false);
  projectNavigationOwners(observed, ownerIds, [archivedOwner], 7, included);
  const grouped = groupProjectNavigationRows(
    observed.values(),
    anchoredOwnerIds,
    new Map(),
    (id) => id === "archived-owner",
  );
  expect(grouped.activeRows).toEqual([]);
  expect(grouped.unreadRows).toEqual([]);
  expect(grouped.recentRows).toEqual([]);
  expect(grouped.unreadCount).toBe(0);
  // Even when anchored for an active worker, an archived owner does not count as unread.
  const anchored = groupProjectNavigationRows(
    observed.values(),
    new Set(["archived-owner"]),
    new Map([["archived-owner", 1]]),
    (id) => id === "archived-owner",
  );
  expect(anchored.activeRows.map((row) => row.thread.thread_id)).toEqual([
    "archived-owner",
  ]);
  expect(anchored.unreadCount).toBe(0);
});

it("surfaces a restored read selected chat immediately when detail and tracker observe it in the same millisecond", () => {
  const restored = thread("restored", { archived: false, unread: false });
  const { observed } = reconcileNavigationRows(
    [],
    new Map([["restored", { thread: restored, observedAt: 100 }]]),
    included,
    restored,
    100,
    () => false,
  );
  expect(observed.get("restored")?.thread).toBe(restored);
});

it("caps only read history while retaining busy, unread and selected-owner rows", () => {
  const rows = Array.from({ length: 8 }, (_, index) => ({
    thread: thread(`recent-${index}`, {
      touched_at: new Date(Date.UTC(2026, 0, 8 - index)).toISOString(),
      role: index === 7 ? "coordinator" : "ordinary",
    }),
  }));
  const active = {
    thread: thread("running", { root_activity: { state: "running" } }),
  };
  const unread = { thread: thread("unread", { unread: true }) };
  const grouped = groupProjectNavigationRows(
    [...rows, active, unread],
    new Set(),
    new Map(),
    (id) => id === "unread",
  );
  const all = [
    ...grouped.activeRows,
    ...grouped.unreadRows,
    ...grouped.recentRows,
  ];
  const selected = thread("worker", {
    role: "worker",
    coordinator_thread_id: "recent-7",
  });
  expect(
    all
      .filter(projectRowVisibility(2, selected, false))
      .map((row) => row.thread.thread_id),
  ).toEqual([
    "running",
    "unread",
    "recent-0",
    "recent-1",
    "recent-2",
    "recent-3",
    "recent-4",
    "recent-7",
  ]);
  expect(all.filter(projectRowVisibility(2, selected, true))).toEqual(all);
});
