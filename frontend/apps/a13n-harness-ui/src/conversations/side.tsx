import {
  ArrowLeft,
  ArrowUp,
  Check,
  CopySimple,
  Plus,
  Square,
  X,
} from "@phosphor-icons/react";
import { Button } from "a13n-ui";
import {
  createContext,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { useTranslation } from "../i18n";
import {
  ApiError,
  responseError,
  result,
  type Schema,
} from "../transport/client";
import { useTransport } from "../transport/context";
import { MessageText } from "./message-text";
import styles from "./side.module.css";

type SideFrame = Schema<"SideFrame">;
type SideEvent = SideFrame | Schema<"SideDelta">;
type ParentStatus = "approval" | "input" | "running" | "finished";

export const OpenSideQuestion = createContext<
  | ((threadId: string, question: string, fresh?: boolean) => Promise<void>)
  | undefined
>(undefined);

export function sideCommand(text: string): string | undefined {
  return (
    /^\/btw(?:\s+([\s\S]*))?$/.exec(text)?.[1]?.trim() ??
    (text === "/btw" ? "" : undefined)
  );
}

export function sideParentStatus(
  detail?: Schema<"ThreadDetail">,
  liveInputs: readonly Pick<Schema<"McpInputRequestView">, "mode">[] = [],
): ParentStatus {
  const requests = detail?.deferred_requests ?? [];
  if (
    requests.some((request) => request.kind === "approval") ||
    liveInputs.some((request) => request.mode === "permission")
  )
    return "approval";
  if (liveInputs.length || requests.length) return "input";
  return detail?.thread.root_activity?.state !== undefined &&
    detail.thread.root_activity.state !== "inactive"
    ? "running"
    : "finished";
}

export function applySideEvent(
  current: SideFrame | undefined,
  event: SideEvent,
): SideFrame | undefined {
  if (event.kind === "side")
    return !current ||
      current.epoch !== event.epoch ||
      event.revision >= current.revision
      ? event
      : current;
  const side = current?.side;
  if (
    !side ||
    current.epoch !== event.epoch ||
    current.revision !== event.base_revision ||
    side.side_id !== event.side_id ||
    side.turn_id !== event.turn_id
  )
    return current;
  const last = side.messages.at(-1);
  if (!last) return current;
  return {
    kind: "side",
    epoch: event.epoch,
    revision: event.revision,
    side: {
      ...side,
      messages: [
        ...side.messages.slice(0, -1),
        { ...last, text: last.text + event.text },
      ],
    },
  };
}

export function useSideWorkspace(root?: string) {
  const transport = useTransport();
  const { client, realtime } = transport;
  const [observation, setObservation] = useState<{
    root: string;
    frame: SideFrame;
  }>();
  const [hidden, setHidden] = useState<string>();
  const [focus, setFocus] = useState<string>();
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const activeRoot = useRef(root);
  activeRoot.current = root;
  const current = observation?.root === root ? observation?.frame : undefined;
  const remember = (threadId: string, next: SideFrame) => {
    if (activeRoot.current !== threadId) return;
    setObservation((previous) => {
      const frame = applySideEvent(
        previous?.root === threadId ? previous.frame : undefined,
        next,
      )!;
      return { root: threadId, frame };
    });
  };
  useEffect(() => {
    setError("");
    setConflict(false);
    setFocus(undefined);
    setHidden(undefined);
    if (!root || transport.shareId || !realtime) return;
    const close = realtime.subscribe({
      stream: "side",
      root,
      cursor: () => undefined,
      state: () => {},
      receive: (raw) => {
        if (activeRoot.current !== root) return;
        if (!raw || typeof raw !== "object" || !("kind" in raw)) return;
        if (raw.kind === "reset") return;
        if (raw.kind !== "side" && raw.kind !== "side_delta") return;
        const event = raw as SideEvent;
        setObservation((previous) => {
          // A coalesced snapshot replaces any missing deltas; subscribe sends one first.
          const frame = applySideEvent(
            previous?.root === root ? previous.frame : undefined,
            event,
          );
          return frame ? { root, frame } : previous;
        });
      },
    });
    return close;
  }, [root, realtime, transport.shareId]);
  const open = async (
    threadId: string,
    question: string,
    fresh = !!question,
  ) => {
    if (transport.shareId || root !== threadId)
      throw new Error("Open an ordinary chat first.");
    const origin = document.activeElement;
    try {
      const next = await result(
        client.POST("/api/threads/{thread_id}/side", {
          params: { path: { thread_id: threadId } },
          body: { question: question || null, fresh },
        }),
      );
      if (!next.side)
        throw new Error("The side conversation closed. Try again.");
      remember(threadId, next);
      if (activeRoot.current !== threadId) return;
      setHidden(undefined);
      if (
        document.activeElement === origin ||
        (fresh &&
          !origin?.isConnected &&
          document.activeElement === document.body)
      )
        setFocus(next.side.side_id);
      setError("");
      setConflict(false);
    } catch (cause) {
      if (
        activeRoot.current === threadId &&
        cause instanceof ApiError &&
        cause.code === "side_turn_conflict"
      ) {
        setHidden(undefined);
        setConflict(true);
      }
      throw cause;
    }
  };
  return {
    side: current?.side?.side_id === hidden ? undefined : current?.side,
    hasActiveSide: !!current?.side,
    conflict: conflict && !!current?.side?.turn_id,
    focus,
    setFocus,
    open,
    remember,
    hide: setHidden,
    error,
    setError,
  };
}

export function SidePane({
  side,
  threadId,
  parent,
  mainUpdated = false,
  startFresh,
  conflict = false,
  narrow,
  titlebarDrag = false,
  focus,
  clearFocus,
  remember,
  back,
}: {
  side: Schema<"SideView">;
  threadId: string;
  parent: ParentStatus;
  mainUpdated?: boolean;
  startFresh?: () => Promise<void>;
  conflict?: boolean;
  narrow: boolean;
  titlebarDrag?: boolean;
  focus: boolean;
  clearFocus: () => void;
  remember: (threadId: string, frame: SideFrame) => void;
  back: () => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const title = useId();
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState<number>();
  const copyTimer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(copyTimer.current), []);
  const copy = async (index: number, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      clearTimeout(copyTimer.current);
      setCopied(index);
      copyTimer.current = setTimeout(() => setCopied(undefined), 1600);
    } catch {
      setError(t("Could not copy the message."));
    }
  };
  const editor = useRef<HTMLTextAreaElement>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const composing = useRef(false);
  const live = !!side.turn_id;
  const path = { thread_id: threadId, side_id: side.side_id };
  useLayoutEffect(() => {
    if (focus) {
      editor.current?.focus();
      clearFocus();
    }
  }, [focus, clearFocus]);
  useLayoutEffect(() => {
    if (transcript.current && follow.current)
      transcript.current.scrollTop = transcript.current.scrollHeight;
  }, [side.messages]);
  const act = async (operation: () => Promise<void>) => {
    if (pending) return;
    setPending(true);
    setError("");
    try {
      await operation();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : t("The side action failed."),
      );
    } finally {
      setPending(false);
    }
  };
  const send = () => {
    if (!draft.trim() || live || composing.current) return;
    const text = draft;
    void act(async () => {
      remember(
        threadId,
        await result(
          client.POST("/api/threads/{thread_id}/side/{side_id}/turns", {
            params: { path },
            body: { question: text.trim() },
          }),
        ),
      );
      setDraft((value) => (value === text ? "" : value));
      follow.current = true;
    });
  };
  const close = () =>
    void act(async () => {
      try {
        const { response, error } = await client.DELETE(
          "/api/threads/{thread_id}/side/{side_id}",
          { params: { path } },
        );
        if (!response.ok && response.status !== 404)
          throw await responseError(response, undefined, error);
      } catch (cause) {
        if (
          !(cause instanceof ApiError) ||
          (cause.status !== 404 && cause.code !== "side_session_stale")
        )
          throw cause;
      }
      back();
    });
  const stop = () => {
    const turn = side.turn_id;
    if (!turn) return;
    void act(async () => {
      remember(
        threadId,
        await result(
          client.POST("/api/threads/{thread_id}/side/{side_id}/cancel", {
            params: { path },
            body: { turn_id: turn },
          }),
        ),
      );
    });
  };
  const reset = () => {
    if (!live && startFresh) void act(startFresh);
  };
  const label = mainUpdated
    ? t("Main updated")
    : {
        approval: t("Main needs approval"),
        input: t("Main needs input"),
        running: t("Main running"),
        finished: t("Main finished"),
      }[parent];
  return (
    <section
      aria-labelledby={title}
      className={styles.side}
      data-sheet={narrow || undefined}
      onKeyDown={(event) => {
        if (
          event.defaultPrevented ||
          event.nativeEvent.isComposing ||
          composing.current
        )
          return;
        if (event.key === "Escape") {
          event.stopPropagation();
          event.preventDefault();
          if (live) stop();
          else close();
        }
      }}
    >
      <header
        className={styles.header}
        data-window-drag={!narrow && titlebarDrag ? "" : undefined}
      >
        <div
          className={styles.heading}
          data-window-drag={!narrow && titlebarDrag ? "" : undefined}
        >
          <h2
            id={title}
            data-window-drag={!narrow && titlebarDrag ? "" : undefined}
          >
            {t("Side conversation")}
          </h2>
          <span
            className={styles.badge}
            data-window-drag={!narrow && titlebarDrag ? "" : undefined}
          >
            {t("Temporary")}
          </span>
        </div>
        <div className={styles.headerActions}>
          {startFresh && (side.messages.length > 0 || mainUpdated) && (
            <Button
              size="icon"
              variant="ghost"
              type="button"
              className={styles.headerAction}
              aria-label={t("New side conversation")}
              title={t("New side conversation")}
              disabled={live || pending}
              onClick={reset}
            >
              <Plus />
            </Button>
          )}
          <Button
            size="icon"
            variant="ghost"
            type="button"
            className={styles.headerAction}
            aria-label={t("Close side conversation")}
            title={t("Close side conversation")}
            onClick={close}
            disabled={pending}
          >
            <X />
          </Button>
        </div>
      </header>
      <div className={styles.parent}>
        <div className={styles.parentStatus}>
          <span role="status" data-status={mainUpdated ? "updated" : parent}>
            {label}
          </span>
          {mainUpdated && startFresh && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className={styles.startFresh}
              disabled={live || pending}
              onClick={reset}
            >
              {t("Start fresh")}
            </Button>
          )}
        </div>
        {narrow && (
          <Button
            size="sm"
            variant="ghost"
            type="button"
            className={styles.back}
            onClick={back}
          >
            <ArrowLeft />
            {t("Back to main")}
          </Button>
        )}
      </div>
      <div
        className={`${styles.transcript} a13n-scrollbar`}
        ref={transcript}
        onScroll={(event) => {
          const node = event.currentTarget;
          follow.current =
            node.scrollHeight - node.clientHeight - node.scrollTop < 32;
        }}
      >
        {!side.messages.length && (
          <p className={styles.empty}>
            {t("Ask about the main chat without interrupting it.")}
          </p>
        )}
        {side.messages.map((message, index) => (
          <article
            key={index}
            data-role={message.role}
            className={styles.message}
            aria-label={message.role === "user" ? t("You") : t("Assistant")}
          >
            {message.text ? (
              message.role === "assistant" ? (
                <MessageText text={message.text} />
              ) : (
                <p className={styles.bubble}>{message.text}</p>
              )
            ) : live ? (
              <p className={styles.answering} role="status">
                {t("Answering…")}
              </p>
            ) : null}
            {message.text && (
              <div
                className={styles.messageActions}
                data-copied={copied === index || undefined}
              >
                <Button
                  size="icon"
                  variant="ghost"
                  type="button"
                  className={styles.copy}
                  aria-label={
                    copied === index ? t("Copied") : t("Copy message")
                  }
                  title={copied === index ? t("Copied") : t("Copy message")}
                  onClick={() => void copy(index, message.text)}
                >
                  {copied === index ? <Check /> : <CopySimple />}
                </Button>
              </div>
            )}
          </article>
        ))}
      </div>
      <form
        className={styles.form}
        onSubmit={(event) => {
          event.preventDefault();
          send();
        }}
      >
        {(error || conflict || side.error) && (
          <p role="alert">
            {error ||
              (conflict
                ? t("This side question is still running.")
                : side.error)}
          </p>
        )}
        <div className={styles.input}>
          <textarea
            ref={editor}
            rows={2}
            maxLength={32000}
            aria-label={t("Side question")}
            value={draft}
            placeholder={t("Ask a side question…")}
            onChange={(event) => setDraft(event.target.value)}
            onCompositionStart={() => {
              composing.current = true;
            }}
            onCompositionEnd={() => {
              composing.current = false;
            }}
            onKeyDown={(event) => {
              if (
                event.key === "Enter" &&
                !event.shiftKey &&
                !event.nativeEvent.isComposing &&
                !composing.current
              ) {
                event.preventDefault();
                send();
              }
            }}
          />
          {live ? (
            <Button
              size="icon"
              variant="outline"
              type="button"
              className={styles.turnControl}
              aria-label={t("Stop side turn")}
              disabled={pending}
              onClick={stop}
            >
              <Square />
            </Button>
          ) : (
            <Button
              size="icon"
              type="submit"
              className={styles.turnControl}
              aria-label={t("Send side question")}
              disabled={pending || !draft.trim()}
            >
              <ArrowUp />
            </Button>
          )}
        </div>
      </form>
    </section>
  );
}
