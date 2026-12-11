import { canConnect, pageLifecycle, usePageState } from "../page-lifecycle";
import { useTranslation } from "../i18n";
import { errorMessage } from "../i18n/error-message";
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Button,
  MenuItem,
  Menu,
  MenuTrigger,
  MenuPopup,
  BrowserDisplay,
  type DisplaySize,
  type ResizeMode,
} from "a13n-ui";
import {
  ArrowClockwise,
  DotsThree,
  HandArrowDown,
  HandArrowUp,
  LockSimple,
  Monitor,
  Pause,
  Play,
  X,
} from "@phosphor-icons/react";
import { useTransport } from "../transport/context";
import { result, type Schema } from "../transport/client";
import { Desktop, type BrowserScale } from "./desktop";
import { Link } from "react-router";
import styles from "./panel.module.css";

export function BrowserPanel({
  threadId,
  fullControl,
}: {
  threadId?: string;
  fullControl: boolean;
}) {
  const { t } = useTranslation();
  const { client, realtime } = useTransport();
  const queries = useQueryClient();
  const [pending, setPending] = useState("");
  const busy = !!pending;
  const displayPanel = useRef<HTMLDivElement>(null);
  const [displayPainted, setDisplayPainted] = useState(false);
  const [scale, setScale] = useState<BrowserScale>("fit");
  const [now, setNow] = useState(() => Date.now());
  const lastRenewal = useRef(0);
  const page = usePageState();
  const foreground = page.phase === "visible" && page.online;
  useEffect(() => {
    if (!foreground) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [foreground]);
  const [error, setError] = useState<{ cause: unknown } | null>(null);
  const [authority, setAuthority] = useState<{
    threadId: string;
    binding: string;
    token: string;
    episode?: number;
    runtime?: string;
  } | null>(null);
  const state = useQuery({
    queryKey: ["browser", threadId],
    enabled: foreground && !!threadId && fullControl && !busy,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/threads/{thread_id}/browser", {
          params: { path: { thread_id: threadId! } },
          signal,
        }),
      ),
    staleTime: Infinity,
    retry: false,
  });
  useEffect(() => {
    if (!foreground || !threadId || !fullControl || !realtime) return;
    return realtime.subscribe({
      stream: "browser",
      root: threadId,
      cursor: () => undefined,
      state: () => {},
      receive: (value) => {
        const frame = value as Schema<"BrowserStateFrame">;
        if (frame.kind !== "browser_state") return;
        void queries.cancelQueries({ queryKey: ["browser", threadId] });
        queries.setQueryData<Schema<"BrowserState">>(
          ["browser", threadId],
          (current) =>
            current &&
            current.session_id === frame.state.session_id &&
            ((current.control_episode ?? 0) >
              (frame.state.control_episode ?? 0) ||
              (current.geometry_revision ?? 0) >
                (frame.state.geometry_revision ?? 0))
              ? current
              : frame.state,
        );
      },
    });
  }, [foreground, fullControl, queries, realtime, threadId]);
  const session = state.data;
  const controlToken =
    foreground &&
    authority &&
    authority.threadId === threadId &&
    authority.binding === session?.session_id &&
    authority.episode === session.control_episode &&
    authority.runtime === session.runtime_generation
      ? authority.token
      : "";
  const refresh = () => queries.invalidateQueries({ queryKey: ["browser"] });
  const renewControl = () => {
    if (!canConnect() || !threadId || !session?.session_id || !controlToken)
      return;
    const generation = pageLifecycle.getSnapshot().generation;
    const now = Date.now();
    if (now - lastRenewal.current < 10000) return;
    lastRenewal.current = now;
    void result(
      client.POST("/api/threads/{thread_id}/browser/renew-control", {
        params: { path: { thread_id: threadId } },
        body: { session_id: session.session_id, control_token: controlToken },
      }),
    ).then(
      () => {
        if (generation === pageLifecycle.getSnapshot().generation)
          void refresh();
      },
      () => {
        if (generation === pageLifecycle.getSnapshot().generation)
          void refresh();
      },
    );
  };
  const command = async (
    kind: "start" | "reset" | "close" | "take-control" | "handback",
  ) => {
    if (!canConnect() || !threadId || busy) return;
    const generation = pageLifecycle.getSnapshot().generation;
    setPending(kind);
    setError(null);
    await queries.cancelQueries({ queryKey: ["browser", threadId] });
    try {
      const path = {
        params: { path: { thread_id: threadId } },
        body: { session_id: session?.session_id ?? "" },
      };
      if (kind === "start") {
        const value = await result(
          client.POST("/api/threads/{thread_id}/browser/start", {
            params: path.params,
          }),
        );
        queries.setQueryData(["browser", threadId], value);
      }
      if (kind === "reset") {
        const value = await result(
          client.POST("/api/threads/{thread_id}/browser/reset", path),
        );
        queries.setQueryData(["browser", threadId], value);
        setAuthority(null);
      }
      if (kind === "close") {
        const value = await result(
          client.POST("/api/threads/{thread_id}/browser/close", path),
        );
        queries.setQueryData(["browser", threadId], value);
        setAuthority(null);
      }
      if (kind === "take-control") {
        if (generation !== pageLifecycle.getSnapshot().generation) return;
        const value = await result(
          client.POST("/api/threads/{thread_id}/browser/take-control", path),
        );
        queries.setQueryData(["browser", threadId], value.state);
        if (
          generation === pageLifecycle.getSnapshot().generation &&
          canConnect()
        )
          setAuthority({
            threadId,
            binding: value.state.session_id!,
            token: value.control_token,
            episode: value.state.control_episode,
            runtime: value.state.runtime_generation,
          });
      }
      if (kind === "handback") {
        const value = await result(
          client.POST("/api/threads/{thread_id}/browser/handback", {
            ...path,
            body: {
              ...path.body,
              control_episode: session?.control_episode ?? 0,
            },
          }),
        );
        queries.setQueryData(["browser", threadId], value.state);
        setAuthority(null);
      }
    } catch (cause) {
      setError({ cause });
      void refresh();
    } finally {
      setPending("");
    }
  };
  const changeGeometry = async (mode: ResizeMode, size: DisplaySize) => {
    if (
      !canConnect() ||
      !threadId ||
      !session?.session_id ||
      !session.runtime_generation ||
      !controlToken
    )
      throw new Error(t("Take control to resize the page"));
    const value = await result(
      client.POST("/api/threads/{thread_id}/browser/geometry", {
        params: { path: { thread_id: threadId } },
        body: {
          mode,
          size,
          session_id: session.session_id,
          control_token: controlToken,
          control_episode: session.control_episode ?? 0,
          runtime_generation: session.runtime_generation,
        },
      }),
    );
    queries.setQueryData<Schema<"BrowserState">>(
      ["browser", threadId],
      (current) =>
        current?.control_episode !== session.control_episode ||
        current?.runtime_generation !== session.runtime_generation ||
        (current?.geometry_revision ?? 0) > (value.state.geometry_revision ?? 0)
          ? current
          : value.state,
    );
    return value.result;
  };
  useEffect(
    () =>
      pageLifecycle.subscribe(() => {
        if (canConnect()) return;
        setAuthority(null);
        lastRenewal.current = 0;
        void queries.cancelQueries({ queryKey: ["browser", threadId] });
      }),
    [queries, threadId],
  );
  useEffect(() => {
    if (session?.control !== "human") setAuthority(null);
  }, [session?.control]);
  useEffect(() => {
    setAuthority(null);
  }, [threadId, session?.session_id]);
  if (!threadId)
    return (
      <div className={styles.empty}>
        <Monitor size={28} />
        <strong>{t("Start a conversation first")}</strong>
        <p>
          {t(
            "Send a message to start this conversation. Your Agent can browse when needed.",
          )}
        </p>
      </div>
    );
  if (!fullControl)
    return (
      <div className={styles.empty}>
        <LockSimple size={28} />
        <strong>{t("Browser unavailable")}</strong>
        <p>{t("Use a Full Control conversation.")}</p>
      </div>
    );
  const controlsOnly = session?.features?.viewer === "none";
  const ready =
    session?.status === "ready" && (!!session.page_count || controlsOnly);
  const preparing = busy || state.isLoading || session?.status === "starting";
  const disabled = session?.status === "disabled";
  const needsHelp =
    !ready &&
    !busy &&
    !!(error || session?.error || session?.status === "failed");
  const human = session?.control === "human";
  const remaining = session?.control_remaining_seconds;
  const seconds =
    remaining == null
      ? null
      : Math.max(0, Math.ceil(remaining - (now - state.dataUpdatedAt) / 1000));
  const leaseLabel =
    seconds === null
      ? ""
      : seconds === 0
        ? t("Returning control…")
        : t("Auto handback in {{time}}", {
            time: `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`,
          });
  const nativePreview = session?.features?.viewer === "jpeg";
  const pauseOnly = session?.features?.human_control === "pause";
  const transfer = human && !pauseOnly && !controlToken;
  const handback = human && !transfer;
  const controlLabel = t(
    pauseOnly
      ? human
        ? "Resume automation"
        : "Pause automation"
      : transfer
        ? "Take control here"
        : human
          ? "Hand back to Agent"
          : "Take control",
  );
  const activeDisplayEpisode =
    human && controlToken && !busy && seconds !== 0
      ? `${session.runtime_generation}:${session.control_episode}:${controlToken}`
      : undefined;
  const actions = ready ? (
    <>
      <Button
        size="sm"
        aria-label={controlLabel}
        variant={human ? "default" : "outline"}
        title={
          transfer
            ? t("Move control to this browser while keeping Agent tools paused")
            : human
              ? t("Resume browser tools in all conversations")
              : t("Pause browser tools in all conversations")
        }
        disabled={busy}
        onClick={() => void command(handback ? "handback" : "take-control")}
      >
        {pauseOnly ? (
          human ? (
            <Play />
          ) : (
            <Pause />
          )
        ) : handback ? (
          <HandArrowUp />
        ) : (
          <HandArrowDown />
        )}
        {pending === "take-control"
          ? pauseOnly
            ? t("Pausing…")
            : t("Taking control…")
          : pending === "handback"
            ? t("Handing back…")
            : handback && !pauseOnly
              ? t("Hand back")
              : controlLabel}
      </Button>
      {transfer && (
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={t("Hand back to Agent")}
          title={t("Resume browser tools in all conversations")}
          disabled={busy}
          onClick={() => void command("handback")}
        >
          <HandArrowUp />
        </Button>
      )}
      <Button
        size="icon-sm"
        variant="ghost"
        aria-label={t("Reset browser")}
        title={t("Reset this conversation’s browser window")}
        disabled={busy}
        onClick={() => void command("reset")}
      >
        <ArrowClockwise />
      </Button>
      {!controlsOnly && (
        <BrowserDisplay
          t={t}
          panel={displayPanel}
          episode={activeDisplayEpisode}
          painted={displayPainted}
          desktop={session.display_size}
          viewport={session.page_viewport}
          canResizeDesktop={!!session.features?.desktop_resize}
          canResizeViewport={
            session.features?.viewport_resize !== "unsupported" &&
            !!session.page_count
          }
          scale={scale}
          onScale={setScale}
          onResize={changeGeometry}
          describeError={(cause) => errorMessage(cause, t)}
        />
      )}
      <Menu>
        <MenuTrigger
          render={<Button size="icon-sm" variant="ghost" />}
          aria-label={t("Browser options")}
          title={t("Browser options")}
        >
          <DotsThree />
        </MenuTrigger>
        <MenuPopup align="end" className={styles.optionsMenu}>
          <MenuItem disabled={busy} onClick={() => void command("close")}>
            <X />
            {t("Close conversation tabs")}
          </MenuItem>
        </MenuPopup>
      </Menu>
    </>
  ) : null;
  return (
    <section className={styles.panel} aria-label={t("Host browser")}>
      {!needsHelp && (error || state.error || session?.error) && (
        <p className={styles.notice} role="alert">
          {error
            ? errorMessage(error.cause, t)
            : state.error
              ? errorMessage(state.error, t)
              : session?.error}
        </p>
      )}
      {ready ? (
        <>
          {human && leaseLabel && (
            <p className={styles.notice} role="status">
              {leaseLabel}
            </p>
          )}
          {nativePreview && (
            <p className={styles.notice}>
              {human
                ? t(
                    "Automation paused. Native Mac input does not renew the timer; resume here when finished.",
                  )
                : t(
                    "Read-only window preview. Pause automation before operating this browser on the Mac.",
                  )}
            </p>
          )}
          {controlsOnly ? (
            <div className={styles.empty}>
              <Monitor size={28} aria-hidden="true" />
              <strong>
                {t(human ? "Browser automation paused" : "CDP browser ready")}
              </strong>
              <p>
                {t("Conversation tabs: {{count}}", {
                  count: session.page_count ?? 0,
                })}
              </p>
              <p>
                {t(
                  "This connection provides automation controls without a live viewer.",
                )}
              </p>
              <div className="flex flex-wrap justify-center gap-2">
                {actions}
              </div>
            </div>
          ) : (
            <Desktop
              key={session.session_id}
              threadId={threadId}
              session={session}
              controlToken={human ? controlToken : ""}
              busy={busy}
              activity={
                pending === "take-control"
                  ? "take-control"
                  : pending === "handback"
                    ? "handback"
                    : busy
                      ? "updating"
                      : ""
              }
              onReconnectControl={() => void command("take-control")}
              onControlActivity={renewControl}
              panel={displayPanel}
              onControlPainted={setDisplayPainted}
              scale={scale}
              actions={actions}
            />
          )}
        </>
      ) : human && session?.session_id ? (
        <div className={styles.empty}>
          <Pause size={28} />
          <strong>{t("Browser automation paused")}</strong>
          <p>{t("Hand back to resume browser tools in all conversations.")}</p>
          <Button
            aria-label={
              pauseOnly ? t("Resume automation") : t("Hand back to Agent")
            }
            disabled={busy}
            onClick={() => void command("handback")}
          >
            {pauseOnly ? <Play /> : <HandArrowUp />}
            {pending === "handback"
              ? t("Handing back…")
              : pauseOnly
                ? t("Resume automation")
                : t("Hand back")}
          </Button>
        </div>
      ) : needsHelp ? (
        <div className={styles.empty}>
          <Monitor size={28} />
          <strong>{t("Browser needs attention")}</strong>
          <p role="alert">
            {error ? errorMessage(error.cause, t) : session?.error}
          </p>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => void command("start")}
          >
            <Monitor />
            {t("Open browser")}
          </Button>
          <Link to="/settings/environments?tab=browser">
            {t("Browser settings")}
          </Link>
        </div>
      ) : state.isError ? (
        <div className={styles.empty}>
          <Button variant="outline" onClick={() => void state.refetch()}>
            {t("Try again")}
          </Button>
        </div>
      ) : (
        <div className={styles.empty}>
          <Monitor size={28} />
          <strong>
            {preparing
              ? t("Preparing browser…")
              : disabled
                ? t("Browser disabled")
                : t("Ready when you need it")}
          </strong>
          <p>
            {preparing
              ? t("Preparing the shared Host browser.")
              : disabled
                ? t("Enable automatic browsing in browser settings.")
                : controlsOnly
                  ? t(
                      "Your Agent opens tabs as needed. Open a tab here to start or manage automation.",
                    )
                  : t(
                      "Your Agent opens pages as needed. You can also open a window to sign in. Login sessions are shared across conversations.",
                    )}
          </p>
          {disabled ? (
            <Link to="/settings/environments?tab=browser">
              {t("Browser settings")}
            </Link>
          ) : (
            !preparing && (
              <Button
                variant="outline"
                disabled={!state.isSuccess}
                onClick={() => void command("start")}
              >
                <Monitor />
                {t("Open browser")}
              </Button>
            )
          )}
        </div>
      )}
    </section>
  );
}
