import {
  useEffect,
  useId,
  useMemo,
  useState,
  useSyncExternalStore,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Gear, Microphone, Monitor, SpeakerHigh } from "@phosphor-icons/react";
import { Button, DesktopOverlay, StatusPill } from "a13n-ui";
import { Link, NavLink } from "react-router";
import { COMPUTER_THREAD_ID, useComputerStatus } from "./computer-status";
import { ComputerSession, type Mode, type Selection } from "./computer-session";
import {
  DesktopRuntimeReadiness,
  desktopReadiness,
} from "./configuration/desktop-runtime-readiness";
import { useEnvdStatus } from "./configuration/envd-fields";
import { Composer, useDraft } from "./conversations/composer";
import { Conversation } from "./conversations/conversation";
import { useTranslation } from "./i18n";
import type { Profile } from "./shell/presence";
import { ErrorNotice, PageHeader } from "./shell/ui";
import { useTransport } from "./transport/context";
import row from "./shell/navigation-row.module.css";
import styles from "./computer.module.css";

export function ComputerNavigation() {
  const { t } = useTranslation();
  const status = useComputerStatus();
  if (!status.data?.configuration.enabled) return null;
  return (
    <NavLink to="/computer" end className={row.row}>
      <Monitor size={17} aria-hidden="true" />
      <span>{t("Computer")}</span>
    </NavLink>
  );
}

export function ComputerPage({
  profile,
  unauthorized,
}: {
  profile: Profile;
  unauthorized: () => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const { key } = useTransport();
  const queries = useQueryClient();
  const status = useComputerStatus(true);
  const { data: runtime } = useEnvdStatus();
  const { observe, input, targets } = desktopReadiness(runtime);
  const configuration = status.data?.configuration;
  const [selectedTarget, setSelectedTarget] = useState("");
  const [mode, setMode] = useState<Mode>();
  const [native, setNative] = useState<boolean>();
  const [micDevice, setMicDevice] = useState("");
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [composeError, setComposeError] = useState("");
  const session = useMemo(
    () =>
      new ComputerSession(key, () => {
        void queries.invalidateQueries({ queryKey: ["computer"] });
        void queries.invalidateQueries({
          queryKey: ["thread", COMPUTER_THREAD_ID],
        });
      }),
    [key, queries],
  );
  const live = useSyncExternalStore(session.subscribe, session.getSnapshot);
  const active = live.phase === "active";
  const busy = live.phase === "starting" || live.phase === "stopping";
  const selection: Selection = {
    target_id:
      live.state?.target_id ??
      targets.find((target) => target.target_id === selectedTarget)
        ?.target_id ??
      targets[0]?.target_id ??
      "",
    mode:
      live.state?.mode ??
      mode ??
      (configuration?.default_mode === "control" && input
        ? "control"
        : "guide"),
    native_overlay:
      live.state?.native_requested ??
      native ??
      !!status.data?.native_overlay_available,
  };
  const selectedModel = status.data?.models?.find(
    (model) => model.id === configuration?.model,
  );
  const enabled = configuration?.enabled;
  const runtimeUnavailable = status.data?.harness_available === false;
  const otherOwner = status.data?.active && !active && !busy;
  const canStart =
    !runtimeUnavailable &&
    enabled &&
    selectedModel &&
    observe &&
    selection.target_id &&
    (selection.mode !== "control" || input) &&
    !otherOwner;
  const showReadiness =
    !runtimeUnavailable && !!enabled && (!observe || !targets.length || !input);
  const draft = useDraft(COMPUTER_THREAD_ID);
  useEffect(() => session.release, [session]);
  useEffect(() => {
    if (!live.mic) return;
    let cancelled = false;
    void navigator.mediaDevices
      .enumerateDevices()
      .then((found) => {
        if (!cancelled)
          setDevices(
            found.filter(
              (device) => device.kind === "audioinput" && device.deviceId,
            ),
          );
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [live.mic]);
  useEffect(() => {
    if (live.error?.code === "unauthorized") unauthorized();
  }, [live.error, unauthorized]);
  const start = () => {
    if (canStart) session.start(selection);
  };
  const apply = (change: Partial<Selection>) => {
    if (active) session.switch(change);
    if (change.target_id !== undefined) setSelectedTarget(change.target_id);
    if (change.mode !== undefined) setMode(change.mode);
    if (change.native_overlay !== undefined) setNative(change.native_overlay);
  };
  const submit = () => {
    if (!active && (busy || !canStart)) return;
    const capture = draft.captureLocal();
    let opening = false;
    const complete = (sent: boolean) => {
      try {
        if (sent) {
          draft.clear(capture, true);
          setComposeError("");
        }
      } finally {
        capture.doc.destroy();
        capture.optionsDoc.destroy();
      }
    };
    let sent = false;
    try {
      const text = capture.input.prompt.trim();
      if (!text) return;
      if (text.length > 16_384) {
        setComposeError(
          t("Computer instructions must be 16,384 characters or fewer."),
        );
        return;
      }
      if (active) sent = session.text(text);
      else opening = session.start(selection, { text, complete });
    } finally {
      if (!opening) complete(sent);
    }
  };
  const { frame, overlay } = live;
  const nativeStatus =
    active && live.state?.native_requested ? live.state.native_overlay : null;
  const composerReady = active || (!busy && !!canStart);
  return (
    <section className={styles.page}>
      <div className={styles.controlsArea}>
        <PageHeader
          title={t("Computer")}
          description={selectedModel?.name}
          actions={
            <Button
              size="sm"
              variant="ghost"
              render={<Link to="/settings/computer" />}
            >
              <Gear />
              {t("Computer settings")}
            </Button>
          }
        />
        {enabled && (
          <div
            className={styles.toolbar}
            aria-label={t("Desktop controls")}
            role="group"
          >
            <div className={styles.cluster}>
              <label htmlFor={`${id}-display`}>{t("Display")}</label>
              <select
                id={`${id}-display`}
                value={selection.target_id}
                disabled={!targets.length || busy}
                onChange={(event) => apply({ target_id: event.target.value })}
              >
                {!targets.length && (
                  <option value="">{t("No display available")}</option>
                )}
                {targets.map((target) => (
                  <option key={target.target_id} value={target.target_id}>
                    {target.name}
                  </option>
                ))}
              </select>
            </div>
            <div
              className={styles.segment}
              role="group"
              aria-label={t("Desktop mode")}
            >
              <Button
                variant={selection.mode === "guide" ? "secondary" : "ghost"}
                size="sm"
                aria-pressed={selection.mode === "guide"}
                disabled={busy}
                onClick={() => apply({ mode: "guide" })}
              >
                {t("Guide")}
              </Button>
              <Button
                variant={selection.mode === "control" ? "secondary" : "ghost"}
                size="sm"
                aria-pressed={selection.mode === "control"}
                disabled={!input || busy}
                onClick={() => apply({ mode: "control" })}
              >
                {t("Control")}
              </Button>
            </div>
            {live.state?.yielded && (
              <StatusPill variant="warning">{t("Yielded")}</StatusPill>
            )}
            <div className={styles.audio}>
              <Button
                variant={live.mic ? "secondary" : "ghost"}
                size="sm"
                aria-pressed={live.mic}
                disabled={!active || !navigator.mediaDevices?.getUserMedia}
                onClick={() =>
                  live.mic
                    ? session.stopMic()
                    : void session.startMic(micDevice)
                }
              >
                <Microphone />
                {t("Mic")}
              </Button>
              {devices.length > 0 && (
                <select
                  aria-label={t("Microphone device")}
                  disabled={!active}
                  value={micDevice}
                  onChange={(event) => {
                    setMicDevice(event.target.value);
                    if (live.mic) void session.startMic(event.target.value);
                  }}
                >
                  <option value="">{t("System default")}</option>
                  {devices.map((device, index) => (
                    <option key={device.deviceId} value={device.deviceId}>
                      {device.label ||
                        t("Microphone {{number}}", { number: index + 1 })}
                    </option>
                  ))}
                </select>
              )}
              <Button
                variant={live.speaker ? "secondary" : "ghost"}
                size="sm"
                aria-pressed={live.speaker}
                disabled={!active || !live.state?.audio_output}
                onClick={() =>
                  live.speaker
                    ? session.stopSpeaker()
                    : void session.startSpeaker()
                }
              >
                <SpeakerHigh />
                {t("Speaker")}
              </Button>
            </div>
            {(status.data?.native_overlay_available ||
              live.state?.native_requested) && (
              <div className={styles.cluster}>
                <Button
                  size="sm"
                  variant={selection.native_overlay ? "secondary" : "ghost"}
                  aria-pressed={selection.native_overlay}
                  aria-describedby={
                    nativeStatus !== null ? `${id}-native` : undefined
                  }
                  disabled={busy}
                  onClick={() =>
                    apply({ native_overlay: !selection.native_overlay })
                  }
                >
                  {t("Native overlay")}
                </Button>
                {nativeStatus !== null && (
                  <span id={`${id}-native`}>
                    <StatusPill variant={nativeStatus ? "success" : "warning"}>
                      {nativeStatus ? t("Active") : t("Unavailable")}
                    </StatusPill>
                  </span>
                )}
              </div>
            )}
            <div className={styles.actions}>
              {active && selection.mode === "control" && (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => session.yield()}
                >
                  {t("Yield control")}
                </Button>
              )}
              {active || busy ? (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={live.phase === "stopping"}
                  onClick={() => session.stop()}
                >
                  {t("Stop")}
                </Button>
              ) : (
                <Button size="sm" disabled={!canStart} onClick={start}>
                  {t("Start")}
                </Button>
              )}
            </div>
          </div>
        )}
        <ErrorNotice error={status.error} retry={() => void status.refetch()} />
        {live.error && (
          <p role="alert" className={styles.note}>
            {live.error.code ? live.error.message : t(live.error.message)}
          </p>
        )}
        {busy && (
          <p role="status" className={styles.note}>
            {live.phase === "starting"
              ? t("Starting Live Computer…")
              : t("Stopping Live Computer…")}
          </p>
        )}
        {otherOwner && (
          <p role="status" className={styles.note}>
            {t("Live Computer is active in another tab.")}
          </p>
        )}
        {runtimeUnavailable && (
          <p role="status" className={styles.note}>
            {t("Live Computer requires an updated a13n-harness runtime.")}
          </p>
        )}
        {!runtimeUnavailable && status.isSuccess && !enabled && (
          <p className={styles.note}>
            {t("Enable Live Computer in Computer settings to start a session.")}
          </p>
        )}
        {!runtimeUnavailable && enabled && !selectedModel && (
          <p className={styles.note}>
            {t("Choose a realtime model in Computer settings to start.")}
          </p>
        )}
        {showReadiness && <DesktopRuntimeReadiness />}
        {!runtimeUnavailable && enabled && observe && (
          <details className={styles.preview} open>
            <summary>{t("Desktop preview")}</summary>
            <div className={styles.stage}>
              {frame ? (
                <div
                  className={styles.frame}
                  style={{ aspectRatio: `${frame.width} / ${frame.height}` }}
                >
                  <img
                    alt={t("Live desktop frame")}
                    src={`data:image/jpeg;base64,${frame.jpeg}`}
                    width={frame.width}
                    height={frame.height}
                  />
                  <DesktopOverlay snapshot={overlay} />
                </div>
              ) : (
                <div className={styles.noFrame}>
                  <Monitor size={22} aria-hidden="true" />
                  {active
                    ? t("Waiting for the desktop frame…")
                    : t("Start a session to preview your desktop.")}
                </div>
              )}
            </div>
          </details>
        )}
      </div>
      <div className={styles.conversation}>
        <Conversation
          threadId={COMPUTER_THREAD_ID}
          profile={profile}
          unauthorized={unauthorized}
          publication={{
            threadAvailable: !!status.data?.has_thread,
            ready: status.isSuccess || status.isError,
            revision: live.blocks
              .map(
                (block) =>
                  `${block.id}:${block.text.length}:${block.result?.length ?? 0}`,
              )
              .join("|"),
            completionVersion: 0,
            messages: [],
            liveBlocks: live.blocks,
            status: null,
            composer: (
              <Composer
                threadId={COMPUTER_THREAD_ID}
                local
                preThread={false}
                textOnly
                activity={{ state: "inactive" }}
                runBlock={
                  composerReady || busy
                    ? null
                    : {
                        kind: "action_required",
                        message: t(
                          "Live Computer is not ready to send instructions.",
                        ),
                      }
                }
                queuedInput={{ pending: busy, locked: !composerReady, submit }}
                profile={profile}
                unauthorized={unauthorized}
                reconcile={() => void status.refetch()}
                controls={() =>
                  active && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => session.interrupt()}
                    >
                      {t("Interrupt")}
                    </Button>
                  )
                }
                feedback={composeError && <p role="alert">{composeError}</p>}
              />
            ),
          }}
        />
      </div>
    </section>
  );
}
