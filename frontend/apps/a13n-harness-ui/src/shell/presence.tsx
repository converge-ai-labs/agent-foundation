import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import {
  replaceEqualDeep,
  useQueryClient,
  type Query,
} from "@tanstack/react-query";
import { useLocation } from "react-router";
import { useSources, useTransport } from "../transport/context";
import { watchSummary } from "../transport/events";
import {
  scheduleRefresh,
  scheduleRefreshes,
  threadRefresh,
  toolExecutionRefresh,
  type RefreshRequest,
} from "../conversations/refresh";
import { refreshActivity } from "../conversations/activity-updates";
import type { Schema } from "../transport/client";
import { useNotifications } from "./notifications";
import { useResultTracker } from "../conversations/results";
import {
  canConnect,
  pageLifecycle,
  pageVisible,
  usePageVisible,
  type PageState,
} from "../page-lifecycle";
import { SummaryReconcile } from "./summary-reconcile";

const finePointer = () =>
  window.matchMedia?.("(any-hover: hover) and (any-pointer: fine)")?.matches ===
  true;

export type Profile = { display_name: string; color: string };
export function pageFocus(
  path: string,
  source?: Schema<"ConfigurationSourceInfo">,
): Schema<"PageFocus"> {
  const parts = path.split("/").filter(Boolean);
  if (source?.resource_ids.length === 1) {
    const id = source.resource_ids[0];
    if (source.resource_kind === "project")
      return { target: { kind: "project", project_id: id } };
    const kinds = [
      "model",
      "agent",
      "subagent",
      "harness_plugin",
      "environment_profile",
      "environment_run_extension",
      "mcp_server",
      "content_plugin",
    ] as const;
    const kind = kinds.find((kind) => kind === source.resource_kind);
    if (kind)
      return {
        target: { kind: "resource", resource_kind: kind, resource_id: id },
      };
  }
  if (path === "/bot")
    return {
      root_thread_id: "thread_bot",
      target: { kind: "conversation", thread_id: "thread_bot" },
    };
  if (parts[0] === "threads" && parts[1])
    return {
      root_thread_id: parts[1],
      target: { kind: "conversation", thread_id: parts[1] },
    };
  if (parts[0] === "projects" && parts[1])
    return { target: { kind: "project", project_id: parts[1] } };
  return {
    target: {
      kind: "workbench",
      section:
        path === "/settings/catalog" || path === "/settings/capabilities"
          ? "catalog"
          : parts[0] === "settings" || parts[0] === "setup"
            ? "settings"
            : "home",
    },
  };
}

function createPresenceStore() {
  type Snapshot = {
    presence: Schema<"PresenceFrame"> | null;
    presenceState: string;
  };
  let snapshot: Snapshot = { presence: null, presenceState: "Connecting" };
  const subscribers = new Set<() => void>();
  return {
    getSnapshot: () => snapshot,
    subscribe(listener: () => void) {
      subscribers.add(listener);
      return () => {
        subscribers.delete(listener);
      };
    },
    update(presence: Snapshot["presence"], presenceState: string) {
      const next = replaceEqualDeep(snapshot, { presence, presenceState });
      if (next === snapshot) return;
      snapshot = next;
      subscribers.forEach((listener) => listener());
    },
  };
}

export type PresenceStore = ReturnType<typeof createPresenceStore>;

export function usePresence(store: PresenceStore) {
  return useSyncExternalStore(store.subscribe, store.getSnapshot);
}

export function useLiveWorkbench(
  profile: Profile,
  enabled: boolean,
  unauthorized: () => void,
  nativeFocus: Schema<"PageTarget"> | null = null,
) {
  const transport = useTransport();
  const queries = useQueryClient();
  const notify = useNotifications()?.receive;
  const notifyRef = useRef(notify);
  notifyRef.current = notify;
  const visible = usePageVisible();
  const results = useResultTracker();
  const location = useLocation();
  const sources = useSources();
  const sourcePath = new URLSearchParams(location.search).get("path");
  const focusedSource =
    location.pathname === "/settings/source"
      ? sources.data?.sources.find(
          (source) => source.relative_path === sourcePath,
        )
      : undefined;
  const [summary, setSummary] = useState("Connecting");
  const summarySubscription = useRef<ReturnType<typeof watchSummary> | null>(
    null,
  );
  const [presenceStore] = useState(createPresenceStore);
  const socket = useRef<WebSocket | null>(null);
  const report = useRef<Schema<"PresenceReport">>({});
  report.current = {
    kind: "presence",
    ...profile,
    focus: nativeFocus
      ? {
          target: nativeFocus,
          root_thread_id:
            location.pathname === "/bot"
              ? "thread_bot"
              : location.pathname.startsWith("/threads/")
                ? location.pathname.split("/")[2]
                : null,
        }
      : transport.shareId && !location.pathname.startsWith("/threads/")
        ? null
        : pageFocus(location.pathname, focusedSource),
    foreground: pageVisible() && document.hasFocus(),
    pointer_enabled: finePointer(),
  };

  useEffect(() => {
    if (transport.shareId) return;
    let summaryOpened = false;
    const reconcile = new SummaryReconcile((events) => {
      const resetAfterOpen = summaryOpened;
      summaryOpened = true;
      const requests: RefreshRequest[] = [];
      const dirtyActivity = new Map<string, boolean>();
      const acpInvalidations: ((query: Query) => boolean)[] = [];
      const refresh = (matches: (query: Query) => boolean) =>
        requests.push({ matches, delayMs: 200 });
      const reconcileEvent = (event?: Schema<"SummaryInvalidation">) => {
        if (
          event?.root_thread_id === "thread_bot" ||
          event?.thread_id === "thread_bot"
        )
          refresh((query) => query.queryKey[0] === "bot");
        if (!event || event.kind === "configuration") {
          results?.invalidate();
          refresh((query) =>
            ["connectors", "computer", "envd-runtime"].includes(
              String(query.queryKey[0]),
            ),
          );
        }
        if (
          !event ||
          event.kind === "thread" ||
          event.kind === "root_operation" ||
          event.kind === "child_execution"
        )
          refresh((query) => query.queryKey[0] === "host-activity");
        if (!event || event.kind === "inbox")
          refresh((query) => query.queryKey[0] === "inbox");
        if (!event || event.kind === "schedule")
          refresh((query) => query.queryKey[0] === "schedules");
        if (event?.kind === "inbox" || event?.kind === "schedule") return;
        if (event?.kind === "draft") {
          refresh(
            (query) =>
              query.queryKey[0] === "unsent-drafts" ||
              query.queryKey[0] === "new-drafts" ||
              (!!event.draft_id &&
                query.queryKey[0] === "new-draft" &&
                query.queryKey[1] === event.draft_id),
          );
          return;
        }
        if (
          event?.kind === "acp_commands" ||
          event?.kind === "connector_offers"
        ) {
          refresh((query) => {
            const [kind, id, section] = query.queryKey;
            return event.kind === "acp_commands"
              ? kind === "thread" &&
                  id === event.thread_id &&
                  section === "acp-commands"
              : kind === "connectors" &&
                  id === "offers" &&
                  section === event.thread_id;
          });
          return;
        }
        if (
          event?.kind === "acp_options" ||
          event?.kind === "acp_catalog_reset"
        ) {
          acpInvalidations.push((query) => {
            const [kind, id, section] = query.queryKey;
            const preview =
              kind === "acp-agent-options" || kind === "new-acp-options";
            const options = kind === "thread" && section === "acp-options";
            if (event.kind === "acp_catalog_reset") return preview || options;
            return event.thread_id
              ? options && id === event.thread_id
              : preview;
          });
          if (event.kind === "acp_options" && event.thread_id) {
            refresh((query) => {
              const [kind, id, section] = query.queryKey;
              return (
                kind === "thread" &&
                id === event.thread_id &&
                section === "detail"
              );
            });
          }
          return;
        }
        if (event?.kind === "tool_execution") {
          const owner = event.thread_id;
          if (owner) requests.push(toolExecutionRefresh(owner));
          return;
        }
        if (event?.kind === "thread_links") {
          refresh(
            (query) =>
              query.queryKey[0] === "thread-links" &&
              query.queryKey[1] === event.thread_id,
          );
          if (event.thread_id && !dirtyActivity.has(event.thread_id))
            dirtyActivity.set(event.thread_id, false);
          return;
        }
        if (event?.kind === "thread_work") {
          refresh((query) =>
            ["bot-note", "bot-notes"].includes(String(query.queryKey[0])),
          );
          const id = event.root_thread_id ?? event.thread_id;
          if (id) requests.push(threadRefresh(id, "work"));
        } else if (
          event &&
          ["thread", "root_operation", "child_execution"].includes(event.kind)
        ) {
          const id = event.root_thread_id ?? event.thread_id;
          if (id) {
            dirtyActivity.set(
              id,
              event.kind !== "child_execution" ||
                dirtyActivity.get(id) === true,
            );
            requests.push(
              threadRefresh(
                id,
                event.kind === "child_execution"
                  ? "children"
                  : event.kind === "thread"
                    ? "checkpoint"
                    : "lifecycle",
                event.execution_id,
              ),
            );
          } else {
            if (event.kind !== "child_execution") results?.invalidate();
            refresh(
              (query) =>
                [
                  "bot",
                  "thread",
                  "threads",
                  "unsent-drafts",
                  "new-drafts",
                ].includes(String(query.queryKey[0])) &&
                query.queryKey[2] !== "acp-options",
            );
          }
        } else {
          // Open/reset reconcile all observations. Configuration changes do not
          // invalidate native files, and routine execution never reaches here.
          if (event) {
            refresh((query) => query.queryKey[0] !== "native");
          } else {
            refresh(
              (query) =>
                query.queryKey[2] !== "acp-options" &&
                query.queryKey[0] !== "acp-agent-options" &&
                query.queryKey[0] !== "new-acp-options",
            );
            if (resetAfterOpen) {
              acpInvalidations.push((query) => {
                const [kind, , section] = query.queryKey;
                const isAcp =
                  (kind === "thread" && section === "acp-options") ||
                  kind === "acp-agent-options" ||
                  kind === "new-acp-options";
                return isAcp && query.state.status === "success";
              });
            }
          }
        }
      };
      if (events) events.forEach(reconcileEvent);
      else reconcileEvent();
      if (acpInvalidations.length) {
        const filter = {
          predicate: (query: Query) =>
            acpInvalidations.some((matches) => matches(query)),
        };
        // Invalidating alone can reuse an in-flight first read (no cached data).
        void queries
          .cancelQueries(filter)
          .then(() => queries.invalidateQueries(filter));
      }
      for (const [id, trackResult] of dirtyActivity)
        refreshActivity(
          queries,
          transport,
          id,
          trackResult ? results : null,
          "observation",
        );
      scheduleRefreshes(queries, requests, "observation");
    });
    const close = watchSummary(
      transport,
      (event) => {
        if (event) notifyRef.current?.(event);
        reconcile.receive(event);
      },
      setSummary,
    );
    summarySubscription.current = close;
    return () => {
      close();
      reconcile.close();
      summarySubscription.current = null;
    };
  }, [transport, queries, results]);

  useEffect(() => {
    if (!visible || summary === "Live") return;
    const timer = setInterval(() => {
      if (!canConnect()) return;
      results?.invalidate();
      scheduleRefresh(
        queries,
        (query) =>
          [
            "bot",
            "thread",
            "threads",
            "unsent-drafts",
            "new-drafts",
            "host-activity",
          ].includes(String(query.queryKey[0])),
        200,
        "observation",
      );
    }, 15000);
    return () => clearInterval(timer);
  }, [visible, summary, queries, results]);

  useEffect(() => {
    if (!enabled) {
      presenceStore.update(null, "Unavailable");
      return;
    }
    let retry: ReturnType<typeof setTimeout> | undefined;
    let heartbeat: ReturnType<typeof setInterval> | undefined;
    let stale: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;
    const send = () => {
      report.current.foreground = pageVisible() && document.hasFocus();
      report.current.pointer_enabled = finePointer();
      if (socket.current?.readyState === WebSocket.OPEN)
        socket.current.send(JSON.stringify(report.current));
    };
    const reportVisible = () => {
      if (canConnect()) send();
    };
    const beat = () => {
      clearInterval(heartbeat);
      heartbeat = setInterval(reportVisible, 20000);
    };
    const watchStale = (ws: WebSocket) => {
      clearTimeout(stale);
      stale = setTimeout(() => {
        if (socket.current === ws && canConnect())
          ws.close(4000, "Presence updates timed out");
      }, 45000);
    };
    const disconnect = () => {
      clearInterval(heartbeat);
      clearTimeout(stale);
      clearTimeout(retry);
      retry = undefined;
      const ws = socket.current;
      socket.current = null;
      ws?.close();
    };
    function connect() {
      if (!canConnect() || socket.current) return;
      presenceStore.update(null, "Connecting");
      const generation = pageLifecycle.getSnapshot().generation;
      const ws = new WebSocket(transport.socketUrl("/api/presence/connect"));
      socket.current = ws;
      ws.onopen = () => {
        if (socket.current !== ws) return;
        if (
          !canConnect() ||
          generation !== pageLifecycle.getSnapshot().generation
        ) {
          disconnect();
          return;
        }
        ws.send(
          JSON.stringify({
            api_key: transport.key,
          } satisfies Schema<"InteractiveAuthentication">),
        );
        send();
        beat();
        watchStale(ws);
      };
      ws.onmessage = (event) => {
        if (socket.current !== ws) return;
        try {
          const frame: unknown = JSON.parse(String(event.data));
          if (typeof frame === "object" && frame !== null && "kind" in frame) {
            // The pointer overlay subscribes to its own frames.
            if (frame.kind === "pointers") return;
            if (frame.kind === "ping") {
              if (pageVisible()) watchStale(ws);
              return;
            }
          }
          if (
            typeof frame !== "object" ||
            frame === null ||
            !("kind" in frame) ||
            frame.kind !== "presence" ||
            !("participants" in frame) ||
            !Array.isArray(frame.participants)
          )
            throw new Error("Invalid presence frame.");
          if (pageVisible()) watchStale(ws);
          presenceStore.update(frame as Schema<"PresenceFrame">, "Live");
          failures = 0;
        } catch {
          ws.close(1002, "Invalid presence frame");
        }
      };
      ws.onclose = (event) => {
        if (socket.current !== ws) return;
        socket.current = null;
        clearInterval(heartbeat);
        clearTimeout(stale);
        presenceStore.update(null, "Reconnecting");
        if (!canConnect()) return;
        const current = pageLifecycle.getSnapshot().generation;
        if (event.code === 4401) {
          unauthorized();
          if (!transport.shareId) return;
        }
        retry = setTimeout(
          () => {
            retry = undefined;
            if (current === pageLifecycle.getSnapshot().generation) connect();
          },
          Math.min(1000 * 2 ** failures++, 15000),
        );
      };
    }
    const transition = (next: PageState, previous: PageState) => {
      clearTimeout(retry);
      retry = undefined;
      if (previous.phase === "visible" && next.phase !== "visible") {
        send();
        clearInterval(heartbeat);
        clearTimeout(stale);
      }
      if (
        next.phase === "quiesced" ||
        !next.online ||
        (next.phase === "grace" &&
          socket.current?.readyState !== WebSocket.OPEN)
      ) {
        disconnect();
        presenceStore.update(null, "Reconnecting");
      } else if (next.phase === "visible") {
        failures = 0;
        if (socket.current?.readyState === WebSocket.OPEN) {
          send();
          beat();
          watchStale(socket.current);
        } else connect();
      }
    };
    const wake = () => {
      if (socket.current?.readyState === WebSocket.OPEN || !canConnect())
        return;
      clearTimeout(retry);
      retry = undefined;
      if (socket.current) disconnect();
      failures = 0;
      connect();
    };
    const offWake = transport.connectivity?.onWake(wake);
    const offRecovery = transport.connectivity?.onRecovery(wake);
    const unsubscribe = pageLifecycle.subscribe(transition);
    connect();
    window.addEventListener("focus", reportVisible);
    window.addEventListener("blur", reportVisible);
    return () => {
      unsubscribe();
      offWake?.();
      offRecovery?.();
      window.removeEventListener("focus", reportVisible);
      window.removeEventListener("blur", reportVisible);
      disconnect();
    };
  }, [transport, enabled, unauthorized, presenceStore]);

  useEffect(() => {
    if (canConnect() && socket.current?.readyState === WebSocket.OPEN)
      socket.current.send(JSON.stringify(report.current));
  }, [profile, location.pathname, location.search, focusedSource, nativeFocus]);
  return {
    summary,
    retrySummary: () => summarySubscription.current?.retry(),
    presenceStore,
    socket,
    focus: report.current.focus,
  };
}
