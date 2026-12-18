import { canConnect, pageLifecycle, usePageState } from "../page-lifecycle";
import { useTranslation } from "../i18n";
import {
  lazy,
  Suspense,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { Button, ModalFrame } from "a13n-ui";
import { ArrowClockwise, Camera, HandArrowDown } from "@phosphor-icons/react";
import { useTransport } from "../transport/context";
import { isConnectionError, result, type Schema } from "../transport/client";
import { bindClipboard, waitForClipboardWrites } from "./clipboard";
import { bindKeyboard } from "./keyboard";
import { bindTextInput } from "./text-input";
import { connectWindowPreview } from "./window-preview";
import { MacCaptureSettings } from "./macos-setup";
import styles from "./panel.module.css";
import { ReturnToChat } from "../native/capture";

class CaptureMessage extends Error {}

const AnnotationEditor = lazy(() =>
  import("./annotation-editor").catch(() => ({
    default: ({ onClose }: { onClose: () => void }) => (
      <CaptureStatus onClose={onClose} failed />
    ),
  })),
);

function CaptureStatus({
  onClose,
  failed = false,
}: {
  onClose: () => void;
  failed?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <ModalFrame
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      finalFocus={false}
      title={
        failed
          ? t("Screenshot editor unavailable")
          : t("Loading screenshot editor…")
      }
      description={
        failed
          ? t("Reload the page and capture again.")
          : t("Preparing local editing tools.")
      }
      closeLabel={t("Close")}
      footer={
        <Button variant="outline" onClick={onClose}>
          {t("Cancel")}
        </Button>
      }
    />
  );
}

function connectWithViewerPassword(url: string, signal: AbortSignal) {
  return new Promise<{ socket: WebSocket; password: string }>(
    (resolve, reject) => {
      const socket = new WebSocket(url, ["binary"]);
      const fail = () => {
        socket.close();
        reject(new Error("Connection rejected"));
      };
      const events = new AbortController();
      const cancel = () => {
        events.abort();
        fail();
      };
      if (signal.aborted) {
        cancel();
        return;
      }
      signal.addEventListener("abort", cancel, { once: true });
      socket.addEventListener(
        "close",
        () => {
          events.abort();
          signal.removeEventListener("abort", cancel);
          reject(new Error("Disconnected"));
        },
        { once: true, signal: events.signal },
      );
      socket.addEventListener(
        "message",
        (event) => {
          try {
            if (typeof event.data !== "string") throw new Error();
            const data = JSON.parse(event.data);
            if (typeof data?.password !== "string") throw new Error();
            events.abort();
            // Leave the admission abort listener active until the component closes the channel.
            resolve({ socket, password: data.password });
          } catch {
            cancel();
          }
        },
        { once: true, signal: events.signal },
      );
    },
  );
}

export type BrowserScale = "fit" | "50" | "75" | "100" | "125" | "150" | "200";

export function Desktop({
  threadId,
  session,
  controlToken,
  busy,
  activity = "",
  onReconnectControl,
  onControlActivity,
  leaseStatus,
  leaseNotice,
  scale = "fit",
  panel,
  onControlPainted,
  actions,
}: {
  threadId: string;
  session: Schema<"BrowserState">;
  controlToken: string;
  busy: boolean;
  activity?: "take-control" | "handback" | "updating" | "";
  onReconnectControl?: () => void;
  onControlActivity?: () => void;
  leaseStatus?: string;
  leaseNotice?: ReactNode;
  scale?: BrowserScale;
  panel?: { current: HTMLDivElement | null };
  onControlPainted?: (painted: boolean) => void;
  actions?: ReactNode;
}) {
  const { t } = useTranslation();
  const { client, connectivity } = useTransport();
  const returnToChat = useContext(ReturnToChat);
  const captureButton = useRef<HTMLButtonElement>(null);
  const editing = useRef(false);
  const [capture, setCapture] = useState<{
    source: HTMLCanvasElement;
    ready: Promise<void>;
  } | null>(null);
  const closeCapture = (copied = false) => {
    editing.current = false;
    setCapture(null);
    clipboard.current?.resume();
    // Never focus the remote desktop after writing an image to the local clipboard.
    requestAnimationFrame(() => {
      if (copied) returnToChat();
      else captureButton.current?.focus();
    });
  };
  const host = useRef<HTMLDivElement>(null);
  const snapshot = useRef<HTMLCanvasElement>(null);
  const rfb = useRef<import("@novnc/novnc").default | null>(null);
  const [connectionState, setConnectionState] = useState({
    key: "",
    status: "Connecting…",
    retry: false,
  });
  const [clipboardError, setClipboardErrorState] = useState({
    message: "",
    external: false,
    canCopyRemote: false,
  });
  const setClipboardError = useCallback(
    (message: string, external = false, canCopyRemote = false) =>
      setClipboardErrorState({ message, external, canCopyRemote }),
    [],
  );
  const clipboard = useRef<ReturnType<typeof bindClipboard> | null>(null);
  const textInput = useRef<ReturnType<typeof bindTextInput> | null>(null);
  const inputAllowed = useRef(false);
  const [reconnect, setReconnect] = useState(0);
  const scope = JSON.stringify([threadId, session.session_id, controlToken]);
  const observerScope = useRef<string | undefined>(undefined);
  const recoveryNeeded = useRef<string | undefined>(undefined);
  const watchOnly = observerScope.current === scope;
  const ticketToken = watchOnly ? undefined : controlToken;
  useEffect(
    () =>
      connectivity?.onRecovery(() => {
        if (recoveryNeeded.current !== scope || !canConnect()) return;
        recoveryNeeded.current = undefined;
        observerScope.current = scope;
        setReconnect((value) => value + 1);
      }),
    [connectivity, scope],
  );
  const [canControl, setCanControl] = useState(false);
  const [readyConnection, setReadyConnection] = useState("");
  const connectionKey = JSON.stringify([
    threadId,
    session.session_id,
    session.control,
    controlToken,
    reconnect,
  ]);
  const connected = readyConnection === connectionKey;
  const [showControlHint, setShowControlHint] = useState(false);
  const [size, setSize] = useState({ width: 1280, height: 800 });
  const hintTimeout = useRef<ReturnType<typeof setTimeout> | null>(null);
  const showHint = useCallback(() => {
    if (hintTimeout.current !== null) clearTimeout(hintTimeout.current);
    setShowControlHint(true);
    hintTimeout.current = setTimeout(() => setShowControlHint(false), 3000);
  }, []);
  useEffect(
    () => () => {
      if (hintTimeout.current !== null) clearTimeout(hintTimeout.current);
    },
    [],
  );
  const nativePreview = session.features?.viewer === "jpeg";
  const clipboardAvailable = session.features?.clipboard !== "none";
  const zoom = scale === "fit" ? 1 : Number(scale) / 100;
  const interactive =
    connected &&
    canControl &&
    !!controlToken &&
    session.control === "human" &&
    !busy &&
    !capture;
  const controlPainted =
    connected && !!controlToken && !capture && (canControl || nativePreview);
  useEffect(() => {
    onControlPainted?.(controlPainted);
    return () => onControlPainted?.(false);
  }, [controlPainted, onControlPainted]);
  const initialStatus =
    ticketToken && !nativePreview ? "Connecting control…" : "Connecting…";
  const currentConnection = connectionState.key === connectionKey;
  const canReconnect = currentConnection && connectionState.retry;
  const activityLabel =
    activity === "take-control"
      ? t("Taking control…")
      : activity === "handback"
        ? t("Handing back…")
        : activity === "updating"
          ? t("Updating browser…")
          : "";
  const message =
    activityLabel ||
    t(currentConnection ? connectionState.status : initialStatus);
  inputAllowed.current = interactive && !!controlToken;
  const activityCallback = useRef(onControlActivity);
  activityCallback.current = onControlActivity;
  useEffect(() => {
    const root = host.current;
    if (!root) return;
    const activity = (event: Event) => {
      if (
        event.isTrusted &&
        inputAllowed.current &&
        !editing.current &&
        (event.type !== "pointermove" || (event as PointerEvent).buttons !== 0)
      ) {
        activityCallback.current?.();
      }
    };
    const types = [
      "pointerdown",
      "pointermove",
      "wheel",
      "keydown",
      "compositionend",
      "input",
    ];
    for (const type of types) root.addEventListener(type, activity, true);
    return () => {
      for (const type of types) root.removeEventListener(type, activity, true);
    };
  }, []);
  useEffect(() => {
    if (connected && canControl && controlToken && !busy && !editing.current) {
      textInput.current?.focus();
      clipboard.current?.sync();
    }
  }, [connected, canControl, controlToken, busy]);
  useEffect(() => {
    if (rfb.current) rfb.current.viewOnly = !interactive;
  }, [interactive]);
  const { generation } = usePageState();
  useEffect(() => {
    if (
      !canConnect() ||
      (recoveryNeeded.current === scope &&
        connectivity &&
        !connectivity.canSubmit())
    )
      return;
    let disposed = false;
    let failed = false;
    const admission = new AbortController();
    let connection: import("@novnc/novnc").default | undefined;
    let stopPreview: (() => void) | undefined;
    let previewCanvas: HTMLCanvasElement | undefined;
    let hasPreviewFrame = false;
    let bridge: ReturnType<typeof bindClipboard> | undefined;
    let keyboard: ReturnType<typeof bindKeyboard> | undefined;
    let input: ReturnType<typeof bindTextInput> | undefined;
    let frame = 0;
    const observeSize = () => {
      const canvas = host.current?.querySelector("canvas");
      if (canvas?.width && canvas.height)
        setSize((current) =>
          current.width === canvas.width && current.height === canvas.height
            ? current
            : { width: canvas.width, height: canvas.height },
        );
    };
    const observer = new MutationObserver(observeSize);
    if (host.current)
      observer.observe(host.current, {
        subtree: true,
        childList: true,
        attributes: true,
        attributeFilter: ["width", "height"],
      });
    const retain = () => {
      const saved = snapshot.current;
      if (!saved) return;
      try {
        if (hasPreviewFrame && previewCanvas?.width && previewCanvas.height) {
          saved.width = previewCanvas.width;
          saved.height = previewCanvas.height;
          saved.getContext("2d")?.drawImage(previewCanvas, 0, 0);
          saved.hidden = false;
          return;
        }
        const pixels = rfb.current?.getImageData?.();
        if (!pixels?.width || !pixels.height || pixels.data[3] !== 255) return;
        saved.width = pixels.width;
        saved.height = pixels.height;
        saved.getContext("2d")?.putImageData(pixels, 0, 0);
        saved.hidden = false;
      } catch {
        // A connection that never rendered has no frame to retain.
      }
    };
    const fail = (message: string, recoverable = false) => {
      if (disposed || failed) return;
      failed = true;
      recoveryNeeded.current = recoverable ? scope : undefined;
      if (recoverable) connectivity?.suspect();
      clearTimeout(timeout);
      admission.abort();
      retain();
      cancelAnimationFrame(frame);
      inputAllowed.current = false;
      bridge?.stop();
      keyboard?.stop();
      input?.stop();
      connection?.disconnect();
      stopPreview?.();
      setConnectionState({ key: connectionKey, status: message, retry: true });
      setReadyConnection("");
      setCanControl(false);
    };
    const timeout = setTimeout(
      () => fail("Connection timed out. Reconnect to try again.", true),
      15000,
    );
    setConnectionState({
      key: connectionKey,
      status: initialStatus,
      retry: false,
    });
    setReadyConnection("");
    setCanControl(false);
    setShowControlHint(false);
    setClipboardError("");
    void (async () => {
      try {
        const access = await result(
          client.POST("/api/threads/{thread_id}/browser/access", {
            params: { path: { thread_id: threadId } },
            signal: admission.signal,
            body: {
              session_id: session.session_id!,
              control_token: ticketToken,
            },
          }),
        );
        if (disposed || failed || !canConnect()) return;
        const url = new URL(
          `/api/threads/${encodeURIComponent(threadId)}/browser/connect`,
          window.location.origin,
        );
        url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
        url.searchParams.set("ticket", access.ticket);
        if (access.protocol === "jpeg") {
          previewCanvas = document.createElement("canvas");
          previewCanvas.className = styles.windowPreview;
          host.current!.append(previewCanvas);
          stopPreview = connectWindowPreview(
            url.toString(),
            previewCanvas,
            () => {
              if (disposed || failed) return;
              clearTimeout(timeout);
              hasPreviewFrame = true;
              if (snapshot.current) snapshot.current.hidden = true;
              setConnectionState({
                key: connectionKey,
                status: "",
                retry: false,
              });
              setReadyConnection(connectionKey);
            },
            (network) =>
              fail(
                network
                  ? "Disconnected"
                  : "Window preview unavailable. Unlock the Mac, keep the browser window visible, and check Screen Recording permission, then reconnect. If the window closed, reset the browser. Automation can continue without preview.",
                network,
              ),
          );
          return;
        }
        const { default: RFB } = await import("@novnc/novnc");
        if (disposed || failed) return;
        const deferred =
          access.password === null
            ? await connectWithViewerPassword(url.toString(), admission.signal)
            : undefined;
        if (disposed || failed) {
          deferred?.socket.close();
          return;
        }
        connection = new RFB(
          host.current!,
          deferred?.socket ?? url.toString(),
          {
            credentials: {
              password: deferred?.password ?? access.password ?? "",
            },
          },
        );
        rfb.current = connection;
        connection.viewOnly = true;
        connection.scaleViewport = true;
        connection.addEventListener("connect", () => {
          if (!disposed && !failed) {
            setShowControlHint(false);
            setConnectionState({
              key: connectionKey,
              status: "Waiting for the first frame…",
              retry: false,
            });
            const reveal = () => {
              if (disposed || failed) return;
              const saved = snapshot.current;
              const canvas = host.current?.querySelector("canvas");
              // Keep the last frame until noVNC paints the replacement connection.
              if (
                !canvas?.width ||
                !canvas.height ||
                canvas.getContext("2d")?.getImageData(0, 0, 1, 1).data[3] !==
                  255
              ) {
                frame = requestAnimationFrame(reveal);
                return;
              }
              if (saved) {
                saved.hidden = true;
                saved.width = saved.height = 0;
              }
              clearTimeout(timeout);
              setConnectionState({
                key: connectionKey,
                status: "",
                retry: false,
              });
              setReadyConnection(connectionKey);
              setCanControl(!!ticketToken && access.control);
            };
            reveal();
            if (ticketToken && access.control) {
              const active = () =>
                inputAllowed.current && rfb.current === connection;
              keyboard = bindKeyboard({
                root: host.current!,
                active,
                connection: connection!,
              });
              if (clipboardAvailable) {
                input = bindTextInput({
                  root: host.current!,
                  active,
                  connection: connection!,
                  commit: (text) => bridge?.pasteText(text),
                });
                textInput.current = input;
                bridge = bindClipboard({
                  root: host.current!,
                  active,
                  connection: connection!,
                  shortcut: keyboard.shortcut,
                  notice: setClipboardError,
                });
                clipboard.current = bridge;
                if (editing.current) void bridge.suspend();
              }
            }
          }
        });
        connection.addEventListener("disconnect", () =>
          fail("Disconnected", true),
        );
        connection.addEventListener("securityfailure", () =>
          fail("Connection rejected"),
        );
        deferred?.socket.send("ready");
      } catch (cause) {
        fail(
          cause instanceof Error ? cause.message : String(cause),
          isConnectionError(cause),
        );
      }
    })();
    const dispose = () => {
      if (disposed) return;
      retain();
      disposed = true;
      clearTimeout(timeout);
      admission.abort();
      stopPreview?.();
      previewCanvas?.remove();
      observer.disconnect();
      cancelAnimationFrame(frame);
      inputAllowed.current = false;
      bridge?.stop();
      keyboard?.stop();
      input?.stop();
      if (clipboard.current === bridge) clipboard.current = null;
      if (textInput.current === input) textInput.current = null;
      rfb.current?.disconnect();
      rfb.current = null;
    };
    const unsubscribe = pageLifecycle.subscribe((page) => {
      if (!page.online) {
        recoveryNeeded.current = scope;
        observerScope.current = scope;
      }
      if (!canConnect()) dispose();
    });
    return () => {
      unsubscribe();
      dispose();
    };
  }, [
    generation,
    client,
    threadId,
    session.session_id,
    nativePreview,
    clipboardAvailable,
    session.control,
    ticketToken,
    reconnect,
    connectionKey,
    connectivity,
    scope,
    nativePreview,
    initialStatus,
  ]);
  const captureFrame = () => {
    try {
      const canvas = host.current?.querySelector("canvas");
      const pixels =
        nativePreview && canvas?.width && canvas.height
          ? canvas
              .getContext("2d")
              ?.getImageData(0, 0, canvas.width, canvas.height)
          : rfb.current?.getImageData();
      if (
        !connected ||
        !pixels?.width ||
        !pixels.height ||
        pixels.data[3] !== 255
      )
        throw new CaptureMessage("Wait for a browser frame before capturing.");
      const source = document.createElement("canvas");
      source.width = pixels.width;
      source.height = pixels.height;
      const context = source.getContext("2d");
      if (!context)
        throw new CaptureMessage(
          "Screenshot capture is unavailable in this browser.",
        );
      context.putImageData(pixels, 0, 0);
      editing.current = true;
      inputAllowed.current = false;
      if (rfb.current) rfb.current.viewOnly = true;
      const ready = clipboard.current?.suspend() ?? waitForClipboardWrites();
      setClipboardError("");
      setCapture({ source, ready });
    } catch (error) {
      setClipboardError(
        error instanceof Error
          ? error.message
          : "Could not capture the browser.",
        error instanceof Error && !(error instanceof CaptureMessage),
      );
    }
  };
  return (
    <>
      <div className={styles.toolbar}>
        <span
          className={styles.connectionState}
          role={!message && leaseStatus ? "timer" : "status"}
        >
          {message ||
            leaseStatus ||
            (interactive
              ? t("You have control")
              : session.control === "human"
                ? t("Automation paused")
                : t("Watching"))}
        </span>
        <Button
          ref={captureButton}
          size="icon"
          variant="ghost"
          aria-label={t("Capture and annotate screenshot")}
          disabled={!connected || busy || !!capture}
          onClick={captureFrame}
        >
          <Camera />
        </Button>
        {connected &&
          watchOnly &&
          controlToken &&
          !nativePreview &&
          onReconnectControl && (
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={onReconnectControl}
            >
              {t("Reconnect control")}
            </Button>
          )}
        {actions}
      </div>
      {capture && (
        <Suspense fallback={<CaptureStatus onClose={() => closeCapture()} />}>
          <AnnotationEditor
            source={capture.source}
            clipboardReady={capture.ready}
            onClose={() => closeCapture()}
            onCopied={() => closeCapture(true)}
          />
        </Suspense>
      )}
      <div
        ref={panel}
        className={`${styles.desktop} ${scale === "fit" ? styles.desktopFit : ""}`}
        aria-label={
          nativePreview
            ? t("Read-only browser window preview")
            : t("Remote browser desktop")
        }
        aria-busy={!connected || busy}
      >
        <div className={styles.desktopViewport}>
          <div
            className={styles.desktopSurface}
            style={
              scale === "fit"
                ? undefined
                : { width: size.width * zoom, height: size.height * zoom }
            }
          >
            <div
              ref={host}
              data-browser-screen
              className={styles.screen}
              style={
                scale === "fit"
                  ? undefined
                  : { width: size.width * zoom, height: size.height * zoom }
              }
              inert={!interactive}
            />
            {!nativePreview && !interactive && (
              <button
                type="button"
                className={styles.readOnlyGuard}
                aria-label={t("Read-only browser")}
                onPointerDown={showHint}
                onClick={showHint}
                onContextMenu={(event) => {
                  event.preventDefault();
                  showHint();
                }}
              />
            )}
          </div>
        </div>
        <canvas
          ref={snapshot}
          className={styles.snapshot}
          data-browser-frame="retained"
          aria-hidden="true"
          hidden
        />
        {!nativePreview && showControlHint && !interactive && !message && (
          <div className={styles.controlOverlay}>
            <div className={styles.controlHint} role="status">
              <HandArrowDown size={28} aria-hidden="true" />
              <strong>
                {busy ? t("Updating browser…") : t("Take control to interact")}
              </strong>
              <span>
                {busy ? (
                  t("Please wait.")
                ) : controlToken ? (
                  t("Wait for the connection or reconnect.")
                ) : session.control === "human" ? (
                  <>
                    <HandArrowDown aria-hidden="true" />
                    {t(
                      "Click Take control here to move control to this browser. Agent tools stay paused.",
                    )}
                  </>
                ) : (
                  <>
                    <HandArrowDown aria-hidden="true" />
                    {t("Click Take control in the toolbar.")}
                  </>
                )}
              </span>
            </div>
          </div>
        )}
        {!!message && (
          <div className={styles.streamStatus}>
            <div className={styles.controlHint}>
              <strong>{message}</strong>
              {activity === "take-control" && (
                <span>
                  {t("Waiting for current browser operations to finish.")}
                </span>
              )}
              {!activity && controlToken && !nativePreview && (
                <span>
                  {t("Automation stays paused. You can hand back at any time.")}
                </span>
              )}
              {nativePreview && canReconnect && <MacCaptureSettings />}
              {canReconnect && !busy && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    if (controlToken && !nativePreview && onReconnectControl)
                      onReconnectControl();
                    else setReconnect((value) => value + 1);
                  }}
                >
                  <ArrowClockwise />
                  {controlToken && !nativePreview
                    ? t("Reconnect control")
                    : t("Reconnect")}
                </Button>
              )}
            </div>
          </div>
        )}
        <div className={styles.bottomNotices}>
          {leaseNotice}
          {!!clipboardError.message &&
            (interactive || !clipboardError.canCopyRemote) && (
              <div className={styles.inputNotice}>
                <span role="status">
                  {clipboardError.external
                    ? clipboardError.message
                    : t(clipboardError.message)}
                </span>
                {clipboardError.canCopyRemote && (
                  <Button
                    variant="outline"
                    size="xs"
                    onClick={() => void clipboard.current?.copyRemote()}
                  >
                    {t("Copy remote text")}
                  </Button>
                )}
              </div>
            )}
        </div>
      </div>
    </>
  );
}
