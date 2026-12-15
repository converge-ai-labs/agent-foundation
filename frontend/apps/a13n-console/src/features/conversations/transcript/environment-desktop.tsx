import {
  Button,
  ChoiceField,
  DesktopOverlay,
  type DesktopOverlaySnapshot,
} from "a13n-ui";
import { MonitorIcon, XIcon } from "@phosphor-icons/react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  useEffect,
  useEffectEvent,
  useRef,
  useState,
  type RefObject,
} from "react";
import { useTranslation } from "react-i18next";
import type RFB from "@novnc/novnc/lib/rfb";
import { revalidateSession, useAuth, useClient } from "../../../auth/context";
import { useWorkspace } from "../../../layout/workspace";
import {
  data,
  ifMatch,
  representation,
  type Schema,
} from "../../../shared/api";
import { ErrorNotice, Loading, Timestamp } from "../../../shared/feedback";
import { isRecord, type SessionEvent } from "../../../service-client";
import { conversationQueries, isActiveRun } from "../api";
import { useSessionStream } from "../session-stream";
import { useDesktopLeaseActivity } from "./use-desktop-lease-activity";
import styles from "./environment-desktop.module.css";

type LiveRun = Pick<Schema["RunView"], "id" | "environment_mounts">;

/** The panel belongs to the Thread, independently of Run status. */
export function ThreadDesktopPanel({
  threadId,
  realtimeRun,
  preferredMount,
  onClose,
}: {
  threadId: string;
  realtimeRun?: LiveRun;
  preferredMount?: string;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <div className="flex h-12 shrink-0 items-center gap-2 border-b border-border px-4">
        <MonitorIcon size={16} aria-hidden="true" />
        <h2 className="flex-1 text-sm font-medium">{t("Desktop")}</h2>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label={t("Close desktop panel")}
          onClick={onClose}
        >
          <XIcon size={16} />
        </Button>
      </div>
      <div className="a13n-scrollbar min-h-0 flex-1 overflow-y-auto p-4">
        <DesktopMounts
          threadId={threadId}
          realtimeRun={realtimeRun}
          preferredMount={preferredMount}
        />
      </div>
    </div>
  );
}

function DesktopMounts({
  threadId,
  realtimeRun,
  preferredMount,
}: {
  threadId: string;
  realtimeRun?: LiveRun;
  preferredMount?: string;
}) {
  const client = useClient(),
    { workspace } = useWorkspace(),
    { t } = useTranslation();
  const actorId = useAuth().data?.user.value.id;
  const mounts = useQuery({
    ...conversationQueries(client, workspace.id).environments(threadId),
    refetchInterval: 3000,
  });
  const [selected, setSelected] = useState<string>();
  const candidates = mounts.data?.filter((item) => item.desktop_enabled) ?? [];
  const mount =
    candidates.find((item) => item.name === (selected ?? preferredMount)) ??
    candidates[0];
  const overlayRun =
    mount &&
    realtimeRun?.environment_mounts.some(
      (frozen) =>
        frozen.name === mount.name &&
        frozen.environment_id === mount.environment_id,
    )
      ? realtimeRun.id
      : undefined;
  return (
    <div className={styles.panel}>
      <ErrorNotice error={mounts.error} retry={() => void mounts.refetch()} />
      {mounts.isPending ? (
        <Loading variant="form" />
      ) : !mount ? (
        !mounts.isError && (
          <p>{t("No desktop-enabled environments mounted.")}</p>
        )
      ) : (
        <>
          <ChoiceField
            label={t("Environment mount")}
            value={mount.name}
            options={candidates.map((item) => ({
              value: item.name,
              label: item.name,
            }))}
            onValueChange={setSelected}
          />
          {actorId && !mounts.isError && (
            <EnvironmentDesktop
              key={`${workspace.id}:${threadId}:${mount.name}:${mount.environment_id}:${actorId}`}
              environmentId={mount.environment_id}
              mountName={mount.name}
              realtimeRunId={overlayRun}
              threadId={threadId}
              actorId={actorId}
            />
          )}
        </>
      )}
    </div>
  );
}

type Control = Schema["Control"];
type Viewer = Schema["DesktopViewer"];

export function permitsViewer(
  control: Control,
  viewer: Viewer,
  actorId: string,
  now = Date.now(),
) {
  return (
    viewer.generation === control.generation &&
    viewer.episode === control.episode &&
    Date.parse(viewer.expires_at) > now &&
    (viewer.mode === "view" ||
      (control.control === "human" &&
        control.controller_id === actorId &&
        !!control.expires_at &&
        Date.parse(control.expires_at) > now))
  );
}

function useDesktopOverlay(
  threadId: string,
  runId: string | undefined,
  mountName: string | undefined,
  control?: Control,
) {
  const stream = useSessionStream(),
    subscribe = stream?.onEvent;
  const scope =
    runId && mountName && control?.control === "automation"
      ? `${runId}:${mountName}:${control.generation}:${control.episode}`
      : undefined;
  const [overlay, setOverlay] = useState<{
    scope: string;
    snapshot: DesktopOverlaySnapshot;
  }>();
  const highWater = useRef(
    new Map<
      string,
      { epoch: number; revision: number; targetId: string | null }
    >(),
  );
  useEffect(() => highWater.current.clear(), [runId]);
  useEffect(() => setOverlay(undefined), [scope]);
  useEffect(() => {
    if (!scope || !subscribe) return;
    let expiration: ReturnType<typeof setTimeout> | undefined;
    const clear = () => {
      clearTimeout(expiration);
      setOverlay(undefined);
    };
    const receive = (event: SessionEvent) => {
      if (
        event.type === "connection" ||
        (event.type === "gap" && event.data.run_id === runId) ||
        (event.type === "items" &&
          event.data.run_id === runId &&
          event.data.complete) ||
        (event.type === "thread" &&
          event.data.thread.id === threadId &&
          (event.data.current_run?.id !== runId ||
            !isActiveRun(event.data.current_run?.status)))
      ) {
        clear();
        return;
      }
      if (
        event.type !== "delta" ||
        event.data.thread_id !== threadId ||
        event.data.run_id !== runId
      )
        return;
      const raw = event.data.event;
      if (raw.type === "RUN_FINISHED" || raw.type === "RUN_ERROR") {
        clear();
        return;
      }
      if (
        raw.type !== "CUSTOM" ||
        raw.name !== "a13n.desktop.overlay" ||
        !isRecord(raw.value)
      )
        return;
      // Capability events include the source envelope; only its payload is overlay state.
      const payload = isRecord(raw.value.event)
        ? raw.value.event.payload
        : undefined;
      if (!isRecord(payload) || !Array.isArray(payload.items)) return;
      if (!isRecord(payload.target) || payload.target.mount !== mountName)
        return;
      const { share_epoch: epoch, target_id: targetId } = payload.target;
      const { revision } = payload;
      if (
        typeof epoch !== "number" ||
        !Number.isSafeInteger(epoch) ||
        typeof revision !== "number" ||
        !Number.isSafeInteger(revision) ||
        (typeof targetId !== "string" && targetId !== null)
      )
        return;
      const previous = highWater.current.get(scope);
      if (
        previous &&
        (epoch < previous.epoch ||
          (epoch === previous.epoch &&
            (revision <= previous.revision ||
              (previous.targetId !== null && targetId !== previous.targetId))))
      )
        return;
      highWater.current.set(scope, { epoch, revision, targetId });
      const snapshot = payload as DesktopOverlaySnapshot;
      clear();
      if (
        (!snapshot.items.length && !snapshot.virtual_cursor) ||
        snapshot.ttl_ms === 0
      )
        return;
      setOverlay({
        scope,
        snapshot: {
          items: snapshot.items,
          virtual_cursor: snapshot.virtual_cursor,
        },
      });
      if (snapshot.ttl_ms != null)
        expiration = setTimeout(
          clear,
          Math.min(snapshot.ttl_ms, 2_147_483_647),
        );
    };
    const unsubscribe = subscribe(receive);
    return () => {
      unsubscribe();
      clearTimeout(expiration);
    };
  }, [subscribe, threadId, runId, mountName, scope]);
  return stream?.state === "live" && overlay?.scope === scope
    ? overlay?.snapshot
    : undefined;
}

function useCanvasRect(
  screen: RefObject<HTMLDivElement | null>,
  connected: boolean,
) {
  const [rect, setRect] = useState<{
    left: number;
    top: number;
    width: number;
    height: number;
  }>();
  useEffect(() => {
    const host = screen.current,
      canvas = host?.querySelector("canvas");
    if (!connected || !host || !canvas) {
      setRect(undefined);
      return;
    }
    const measure = () => {
      const outer = host.getBoundingClientRect(),
        inner = canvas.getBoundingClientRect();
      setRect({
        left: inner.left - outer.left,
        top: inner.top - outer.top,
        width: inner.width,
        height: inner.height,
      });
    };
    const observer = new ResizeObserver(measure);
    observer.observe(host);
    observer.observe(canvas);
    measure();
    return () => observer.disconnect();
  }, [screen, connected]);
  return connected && rect?.width && rect.height ? rect : undefined;
}

/** Only control metadata is cached. Viewer credentials and connections die with this panel. */
export function EnvironmentDesktop({
  environmentId,
  threadId,
  actorId,
  mountName,
  realtimeRunId,
}: {
  environmentId: string;
  threadId: string;
  actorId: string;
  mountName?: string;
  realtimeRunId?: string;
}) {
  const { t } = useTranslation(),
    client = useClient(),
    { workspace } = useWorkspace();
  const cache = useQueryClient();
  const api = client.workspace(workspace.id);
  const key = ["desktop-control", workspace.id, environmentId];
  const path = { environment_id: environmentId };
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const [viewer, setViewer] = useState<Viewer | null>(null);
  const [connected, setConnected] = useState(false);
  const [opening, setOpening] = useState(false);
  const controlIntent = useRef<{ generation: number; episode: number } | null>(
    null,
  );
  const openingAuthority = useRef<{
    control: Control;
    mode: Viewer["mode"];
  } | null>(null);
  const screen = useRef<HTMLDivElement>(null),
    rfb = useRef<RFB | null>(null);
  const epoch = useRef(0),
    alive = useRef(false);
  const query = useQuery({
    queryKey: key,
    queryFn: async ({ signal }) =>
      representation(
        await api.GET("/api/v1/environments/{environment_id}/desktop-control", {
          params: { path },
          signal,
        }),
      ),
    refetchInterval: 2000,
    enabled: !busy,
    staleTime: 0,
  });
  const control = query.data?.value;
  const overlay = useDesktopOverlay(
    threadId,
    realtimeRunId,
    mountName,
    !busy && !query.isError ? control : undefined,
  );
  const canvasRect = useCanvasRect(screen, connected && !!realtimeRunId);
  const authority = useRef(control);
  authority.current = query.isError ? undefined : control;
  const currentViewer = useRef(viewer);
  currentViewer.current = viewer;
  const actions = useRef({
    close: () => {},
    open: async (_mode: Viewer["mode"]) => {},
  });
  function closeLocal() {
    epoch.current++;
    openingAuthority.current = null;
    controlIntent.current = null;
    setOpening(false);
    const instance = rfb.current;
    rfb.current = null;
    if (instance) {
      instance.viewOnly = true;
      instance.disconnect();
    }
    currentViewer.current = null;
    setViewer(null);
    setConnected(false);
  }
  function fail(cause: unknown) {
    closeLocal();
    setError(cause);
    revalidateSession(cause);
  }
  const connectionFailed = useEffectEvent(
    (reason: "disconnected" | "refused" | "expired") => {
      fail(
        new Error(
          t(
            reason === "disconnected"
              ? "Desktop disconnected. Open it again to reconnect."
              : reason === "refused"
                ? "Desktop connection was refused."
                : "Desktop access expired. Open it again to reconnect.",
          ),
        ),
      );
    },
  );
  async function openViewer(mode: Viewer["mode"]) {
    const initial = authority.current;
    if (openingAuthority.current || !initial) return;
    openingAuthority.current = { control: initial, mode };
    setOpening(true);
    const ticket = epoch.current;
    try {
      const grant = data(
        await api.POST("/api/v1/environments/{environment_id}/desktop-viewer", {
          params: { path },
          body: {
            mode,
            generation: initial.generation,
            episode: initial.episode,
            viewer_id:
              mode === "view" ? currentViewer.current?.viewer_id : undefined,
          },
        }),
      );
      if (!alive.current || ticket !== epoch.current) return;
      if (
        !authority.current ||
        !permitsViewer(initial, grant, actorId) ||
        !permitsViewer(authority.current, grant, actorId)
      )
        throw new Error(
          t("Desktop authority changed. Refresh before reconnecting."),
        );
      setViewer(grant);
    } catch (cause) {
      if (alive.current && ticket === epoch.current) fail(cause);
    } finally {
      if (alive.current && ticket === epoch.current) {
        openingAuthority.current = null;
        setOpening(false);
      }
    }
  }
  actions.current = { close: closeLocal, open: openViewer };
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      actions.current.close();
    };
  }, []);

  // Invalidate pending Connect intent too, including return/retake in another tab.
  useEffect(() => {
    const intent = controlIntent.current;
    if (
      intent &&
      (!control ||
        query.isError ||
        control.generation !== intent.generation ||
        control.episode !== intent.episode ||
        control.controller_id !== actorId ||
        !["draining", "human"].includes(control.control))
    )
      controlIntent.current = null;
    const pending = openingAuthority.current;
    const pendingChanged =
      pending &&
      (!control ||
        control.generation !== pending.control.generation ||
        control.episode !== pending.control.episode ||
        (pending.mode === "control" &&
          (control.control !== "human" || control.controller_id !== actorId)));
    if (
      query.isError ||
      pendingChanged ||
      (viewer && (!control || !permitsViewer(control, viewer, actorId)))
    )
      actions.current.close();
  }, [control, viewer, actorId, query.isError]);

  // Opening the panel starts observation. Only this panel's explicit Take control
  // intent may automatically upgrade a connection after authorization completes.
  useEffect(() => {
    if (!control || busy || query.isError || error || openingAuthority.current)
      return;
    const intent = controlIntent.current;
    const controlling =
      intent &&
      control.control === "human" &&
      control.controller_id === actorId &&
      !!control.expires_at &&
      Date.parse(control.expires_at) > Date.now();
    if (controlling && viewer?.mode !== "control") {
      actions.current.close();
      void actions.current.open("control");
    } else if (!viewer && !(intent && control.control === "draining")) {
      void actions.current.open("view");
    }
  }, [control, busy, query.isError, error, viewer, actorId]);

  const url = viewer?.websocket_url,
    password = viewer?.password;
  const generation = viewer?.generation,
    episode = viewer?.episode,
    mode = viewer?.mode;
  useEffect(() => {
    if (!url || !password) return;
    let active = true;
    let instance: RFB | undefined;
    setConnected(false);
    void import("@novnc/novnc/lib/rfb")
      .then(({ default: imported }) => {
        const value: unknown = imported;
        const ViewerClass = (
          typeof value === "function"
            ? value
            : (value as { default: typeof RFB }).default
        ) as typeof RFB;
        if (!active || !screen.current) return;
        instance = new ViewerClass(screen.current, url, {
          credentials: { password },
          shared: true,
        });
        rfb.current = instance;
        instance.viewOnly = true;
        instance.scaleViewport = true;
        instance.addEventListener("connect", () => {
          if (!active || !instance) return;
          const current = authority.current;
          const grant = currentViewer.current;
          if (!current || !grant || !permitsViewer(current, grant, actorId)) {
            actions.current.close();
            return;
          }
          instance.viewOnly = mode !== "control";
          setConnected(true);
        });
        const refused = () => {
          if (!active || rfb.current !== instance) return;
          active = false;
          connectionFailed("disconnected");
        };
        instance.addEventListener("disconnect", refused);
        instance.addEventListener("securityfailure", refused);
      })
      .catch(() => {
        if (!active) return;
        connectionFailed("refused");
      });
    return () => {
      active = false;
      if (instance) {
        instance.viewOnly = true;
        instance.disconnect();
        if (rfb.current === instance) rfb.current = null;
      }
    };
  }, [url, password, generation, episode, mode, actorId]);

  useEffect(() => {
    if (!viewer) return;
    const deadline = Math.min(
      Date.parse(viewer.expires_at),
      viewer.mode === "control" && control?.expires_at
        ? Date.parse(control.expires_at)
        : Infinity,
    );
    const expiry = setTimeout(
      () => connectionFailed("expired"),
      Math.max(0, deadline - Date.now()),
    );
    // Refresh the short viewer grant separately from the user's explicit control lease.
    // A grant capped by the human lease cannot gain time until explicit renewal.
    const refresh =
      viewer.mode === "control" &&
      control?.expires_at &&
      Date.parse(viewer.expires_at) >= Date.parse(control.expires_at)
        ? undefined
        : setTimeout(
            () => void actions.current.open(viewer.mode),
            Math.max(1000, deadline - Date.now() - 15000),
          );
    return () => {
      clearTimeout(expiry);
      clearTimeout(refresh);
    };
  }, [viewer, control?.expires_at]);

  async function command(kind: "takeover" | "renew" | "handback") {
    if (busy || !query.data) return;
    if (kind !== "renew") closeLocal();
    setBusy(true);
    setError(undefined);
    await cache.cancelQueries({ queryKey: key });
    try {
      const params = { path, header: ifMatch(query.data.etag) };
      const result =
        kind === "takeover"
          ? await api.POST(
              "/api/v1/environments/{environment_id}/desktop-control/takeover",
              { params, body: { thread_id: threadId } },
            )
          : kind === "handback"
            ? await api.POST(
                "/api/v1/environments/{environment_id}/desktop-control/handback",
                { params },
              )
            : await api.POST(
                "/api/v1/environments/{environment_id}/desktop-control/renew",
                {
                  params: { path },
                  body: {
                    generation: query.data.value.generation,
                    episode: query.data.value.episode,
                  },
                },
              );
      const updated = representation(result);
      if (!alive.current) return;
      if (kind === "takeover")
        controlIntent.current = {
          generation: updated.value.generation,
          episode: updated.value.episode,
        };
      cache.setQueryData(key, updated);
    } catch (cause) {
      if (alive.current) fail(cause);
    } finally {
      if (alive.current) {
        setBusy(false);
        void query.refetch();
      }
    }
  }
  const mine = control?.controller_id === actorId;
  const human =
    mine &&
    control?.control === "human" &&
    !!control.expires_at &&
    Date.parse(control.expires_at) > Date.now();
  const expiring = useDesktopLeaseActivity({
    screen,
    expiresAt:
      human && connected && mode === "control" ? control.expires_at : null,
    generation,
    episode,
    renew: () => {
      const current = authority.current;
      const grant = currentViewer.current;
      if (
        busy ||
        !current ||
        !grant ||
        grant.mode !== "control" ||
        !rfb.current ||
        rfb.current.viewOnly ||
        !permitsViewer(current, grant, actorId)
      )
        return;
      void command("renew");
    },
  });
  return (
    <div className={styles.panel}>
      <ErrorNotice
        error={error ?? query.error}
        retry={() => {
          setError(undefined);
          void query.refetch();
        }}
      />
      {!control ? (
        query.isPending && <Loading variant="form" />
      ) : (
        <>
          <div className={styles.status} role="status">
            <strong>
              {t(
                control.control === "automation"
                  ? "Agent controls Computer"
                  : control.control === "draining"
                    ? "Authorizing Computer control"
                    : control.control === "returning"
                      ? "Returning Computer control"
                      : mine
                        ? "You control Computer"
                        : "Another user controls Computer",
              )}
            </strong>
            {control.expires_at && (
              <span>
                {t("Control expires")} <Timestamp value={control.expires_at} />
              </span>
            )}
          </div>
          {control.failure && (
            <p role="alert">
              {t(
                control.control === "automation"
                  ? "Could not take control. You can try again."
                  : "Desktop control failed. Returning control automatically.",
              )}
            </p>
          )}
          {expiring && (
            <p role="status" className={styles.hint}>
              {t(
                "Desktop control expires soon. Use the desktop or renew control to continue.",
              )}
            </p>
          )}
          <div className={styles.actions}>
            {control.control === "automation" && (
              <Button
                size="sm"
                disabled={busy || query.isError}
                loading={busy}
                onClick={() => void command("takeover")}
              >
                {t("Take control")}
              </Button>
            )}
            {human && (
              <>
                {viewer?.mode !== "control" && (
                  <Button
                    size="sm"
                    disabled={busy || opening || query.isError}
                    onClick={() => {
                      closeLocal();
                      controlIntent.current = {
                        generation: control.generation,
                        episode: control.episode,
                      };
                      setError(undefined);
                      void openViewer("control");
                    }}
                  >
                    {t("Take control")}
                  </Button>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy || query.isError}
                  onClick={() => void command("renew")}
                >
                  {t("Renew control")}
                </Button>
              </>
            )}
            {mine && control.control !== "automation" && (
              <Button
                size="sm"
                variant="outline"
                disabled={busy || query.isError}
                loading={busy}
                onClick={() => void command("handback")}
              >
                {t("Return control")}
              </Button>
            )}
          </div>
          <p className={styles.hint}>
            {t(
              "The Agent can continue other work. Closing this panel does not return control.",
            )}
          </p>
        </>
      )}
      <div className={styles.screenFrame} hidden={!viewer}>
        <div
          ref={screen}
          className={styles.screen}
          aria-label={t("Live desktop")}
        />
        {overlay && canvasRect && (
          <div className={styles.overlay} style={canvasRect} aria-hidden="true">
            <DesktopOverlay snapshot={overlay} />
          </div>
        )}
      </div>
      {viewer && (
        <span className={styles.hint}>
          {t(
            !connected
              ? "Connecting…"
              : viewer.mode === "control"
                ? "Input enabled"
                : "Read-only viewer",
          )}
        </span>
      )}
    </div>
  );
}
