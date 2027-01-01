import { pageLifecycle, pageVisible } from "../page-lifecycle";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { Button, Tooltip, TooltipPopup, TooltipTrigger } from "a13n-ui";
import {
  ArrowClockwise,
  Check,
  CircleNotch,
  Microphone,
  Stop,
  X,
} from "@phosphor-icons/react";
import { useTranslation } from "../i18n";
import { useTransport } from "../transport/context";
import { result, type Schema } from "../transport/client";
import {
  dictationSnapshot,
  type DictationDraft,
  type DictationTarget,
} from "./dictation-context";
import type { ReplyQuote } from "./reply-quote";
import {
  recordAudio,
  recordChunkedAudio,
  encodeAudio,
} from "./dictation-audio";
import { dictationChunks, type ChunkPreview } from "./dictation-chunks";
import styles from "./dictation.module.css";

const barWeights = [0.5, 0.85, 1, 0.85, 0.5];
const quietRms = barWeights.map(() => 0);

function equalizerHeight(rms: number, latest: number, weight: number) {
  return 3 + Math.round(10 * weight * (0.65 * latest + 0.35 * rms));
}

type DraftCapture = {
  draft: DictationDraft;
  insert: (text: string, restoreFocus: boolean) => void;
};

export function Dictation({
  target,
  quote,
  disabled,
  onActive,
  captureDraft,
  readFocusNames,
}: {
  target: DictationTarget;
  quote?: ReplyQuote;
  disabled?: boolean;
  onActive: (active: boolean) => void;
  captureDraft: () => DraftCapture | undefined;
  readFocusNames?: () => readonly string[];
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const [phase, setPhase] = useState<
    | "idle"
    | "requesting"
    | "recording"
    | "transcribing"
    | "polishing"
    | "failed"
  >("idle");
  const [recentRms, setRecentRms] = useState(quietRms);
  const [elapsed, setElapsed] = useState(0);
  const bar = useRef<HTMLDivElement>(null);
  const statusBadgeRef = useCallback((el: HTMLSpanElement | null) => {
    if (!el) return;
    return () => {
      if (document.activeElement === el) {
        bar.current?.focus({ preventScroll: true });
      }
    };
  }, []);
  const previewScroll = useRef<HTMLDivElement>(null);
  const stickPreviewBottom = useRef(true);
  const [preview, setPreview] = useState<ChunkPreview>();
  const [bufferFull, setBufferFull] = useState(false);
  useLayoutEffect(() => {
    const reader = previewScroll.current;
    if (reader && stickPreviewBottom.current)
      reader.scrollTop = reader.scrollHeight;
  }, [preview?.text]);
  useLayoutEffect(() => {
    if (phase === "requesting") bar.current?.focus({ preventScroll: true });
  }, [phase]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const controller = useRef<AbortController | null>(null);
  const finish = useRef<() => Promise<void>>(undefined);
  const pending = useRef<{
    body: Schema<"DictationInput">;
    insert: DraftCapture["insert"];
  }>(undefined);
  const sending = useRef(false);
  const stoppingCapture = useRef(false);
  const captureStopped = useRef(false);
  const audioLimitReached = useRef(false);
  const retryChunks = useRef<() => void>(undefined);
  const useRaw = useRef<() => void>(undefined);
  useEffect(
    () => () => {
      if (controller.current) {
        controller.current.abort();
        onActive(false);
      }
    },
    [onActive],
  );
  useEffect(
    () =>
      pageLifecycle.subscribe(() => {
        if (!pageVisible() && controller.current && !stoppingCapture.current)
          reset();
      }),
    [onActive],
  );
  async function transcribe() {
    const ctl = controller.current;
    if (!ctl || !pending.current || sending.current) return;
    const { body, insert } = pending.current;
    sending.current = true;
    setPhase("transcribing");
    setError("");
    try {
      const response = await result(
        client.POST("/api/dictation", { body, signal: ctl.signal }),
      );
      if (ctl.signal.aborted) return;
      if (!response.text.trim()) throw new Error(t("No speech detected."));
      deliver(insert, response.text, response.warning);
    } catch (e) {
      if (!ctl.signal.aborted) {
        setError(e instanceof Error ? e.message : t("Voice input failed."));
        setPhase("failed");
      }
    } finally {
      if (controller.current === ctl) sending.current = false;
    }
  }
  function deliver(
    insert: DraftCapture["insert"],
    text: string,
    warning?: "cleanup_failed" | null,
  ) {
    const restoreFocus = !!bar.current?.contains(document.activeElement);
    const messages = [
      audioLimitReached.current &&
        t("Recording stopped: too much audio was waiting to be transcribed."),
      warning && t("Cleanup unavailable; using the original transcript."),
    ];
    reset();
    insert(text, restoreFocus);
    setNotice(messages.filter(Boolean).join(" "));
  }
  function reset() {
    controller.current?.abort();
    controller.current = null;
    pending.current = undefined;
    sending.current = false;
    stoppingCapture.current = false;
    captureStopped.current = false;
    audioLimitReached.current = false;
    setBufferFull(false);
    retryChunks.current = undefined;
    useRaw.current = undefined;
    stickPreviewBottom.current = true;
    setPreview(undefined);
    setError("");
    setNotice("");
    finish.current = undefined;
    setPhase("idle");
    onActive(false);
  }
  async function start() {
    if (controller.current || !pageVisible()) return;
    const capture = captureDraft();
    if (!capture) return;
    const { draft, insert } = capture;
    const ctl = new AbortController();
    controller.current = ctl;
    const fail = (e: unknown) => {
      if (ctl.signal.aborted) return;
      reset();
      setError(
        e instanceof Error && e.name === "NotAllowedError"
          ? t("Microphone permission denied.")
          : e instanceof Error
            ? t(e.message)
            : t("Voice input failed."),
      );
    };
    setError("");
    setNotice("");
    setRecentRms(quietRms);
    setElapsed(0);
    onActive(true);
    setPhase("requesting");
    try {
      const context = dictationSnapshot(
        target,
        quote,
        draft,
        target.words ? readFocusNames?.() : undefined,
      );
      const reference = {
        title: target.title ?? "",
        thread_id: target.threadId,
        project_id: target.words ? target.projectId : undefined,
        ...context,
      };
      let startedAt: number | undefined;
      let smoothedRms = 0;
      const level = (value: number) => {
        if (startedAt === undefined || stoppingCapture.current) return;
        // Gate and smooth the display only; capture retains its own speech detection.
        const rms = value < 0.04 ? 0 : value;
        smoothedRms += (rms - smoothedRms) * 0.6;
        const sample = smoothedRms;
        setRecentRms((history) => [...history.slice(1), sample]);
        setElapsed(Math.floor((performance.now() - startedAt) / 1000));
      };
      let finalizing = false;
      async function finalize({ text, busy, failed }: ChunkPreview) {
        if (
          ctl.signal.aborted ||
          !captureStopped.current ||
          busy ||
          failed ||
          finalizing
        )
          return;
        finalizing = true;
        if (!text) {
          fail(new Error("No speech detected."));
          return;
        }
        useRaw.current = () => deliver(insert, text);
        setPhase("polishing");
        try {
          const response = await result(
            client.POST("/api/dictation/finalize", {
              body: { ...reference, transcript: text },
              signal: ctl.signal,
            }),
          );
          if (ctl.signal.aborted) return;
          if (response.warning || !response.text.trim())
            deliver(insert, text, "cleanup_failed");
          else deliver(insert, response.text);
        } catch {
          if (!ctl.signal.aborted) deliver(insert, text, "cleanup_failed");
        }
      }
      const chunks = target.streaming
        ? dictationChunks(
            ctl.signal,
            async (wav, attemptSignal) => {
              const audio = await encodeAudio(wav);
              attemptSignal.throwIfAborted();
              const response = await result(
                client.POST("/api/dictation/chunk", {
                  body: { audio },
                  signal: attemptSignal,
                }),
              );
              return response.text;
            },
            (next) => {
              setPreview(next);
              void finalize(next);
            },
          )
        : undefined;
      if (chunks) retryChunks.current = chunks.retry;
      const stop = chunks
        ? await recordChunkedAudio(ctl.signal, level, fail, (event) => {
            if (
              ctl.signal.aborted ||
              audioLimitReached.current ||
              chunks.update(event)
            )
              return;
            // Keep the admitted clips and their Retry actions. No further audio enters the queue.
            audioLimitReached.current = true;
            setBufferFull(true);
            void finish.current?.();
          })
        : await recordAudio(ctl.signal, level, fail);
      if (ctl.signal.aborted) return;
      if (!pageVisible()) {
        reset();
        return;
      }
      startedAt = performance.now();
      setPhase("recording");
      finish.current = async () => {
        finish.current = undefined;
        stoppingCapture.current = true;
        setPhase("transcribing");
        try {
          const wav = await stop();
          ctl.signal.throwIfAborted();
          if (!wav) {
            captureStopped.current = true;
            chunks?.drain();
            if (chunks) await finalize(chunks.snapshot());
            return;
          }
          const audio = await encodeAudio(wav);
          ctl.signal.throwIfAborted();
          captureStopped.current = true;
          pending.current = { body: { audio, ...reference }, insert };
          await transcribe();
        } catch (e) {
          fail(e);
        }
      };
    } catch (e) {
      fail(e);
    }
  }
  if (phase === "idle")
    return (
      <>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          data-dictation-mic
          disabled={disabled}
          onMouseDown={(e) => e.preventDefault()}
          onClick={start}
          title={t("Voice input")}
          aria-label={t("Voice input")}
        >
          <Microphone />
        </Button>
        {error && (
          <span role="alert" className={styles.error}>
            {error}
          </span>
        )}
        {notice && (
          <span role="status" className={styles.failed}>
            {notice}
          </span>
        )}
      </>
    );
  const recording = phase === "recording";
  const hasTranscript = !!preview?.text;
  const hasPreview =
    hasTranscript || preview?.busy || preview?.failed || bufferFull;
  const transcribing =
    phase === "transcribing" && (!preview?.failed || preview.busy);
  const processing =
    phase === "requesting" || transcribing || phase === "polishing";
  const statusLabel =
    phase === "requesting" ? t("Opening microphone…") : t("Transcribing…");
  const placeholder = hasTranscript
    ? undefined
    : phase === "requesting"
      ? t("Opening microphone…")
      : transcribing || (recording && preview?.busy)
        ? t("Transcribing…")
        : recording
          ? t("Listening…")
          : undefined;
  const latest = recentRms[recentRms.length - 1];
  const stopRecording = () => {
    // Keep a focus target after Stop disappears.
    bar.current?.focus({ preventScroll: true });
    void finish.current?.();
  };
  return (
    <div
      ref={bar}
      tabIndex={-1}
      className={styles.panel}
      data-dictation-active
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          e.stopPropagation();
          reset();
        } else if (
          e.key === "Enter" &&
          phase === "recording" &&
          !e.nativeEvent.isComposing &&
          !(e.target instanceof Element && e.target.closest("button"))
        ) {
          e.preventDefault();
          e.stopPropagation();
          stopRecording();
        }
      }}
    >
      <div className={styles.preview}>
        <div
          ref={previewScroll}
          className={styles.transcript}
          role={hasPreview ? "log" : undefined}
          aria-label={hasPreview ? t("Live transcript") : undefined}
          tabIndex={hasTranscript ? 0 : undefined}
          dir="auto"
          onScroll={(e) => {
            const el = e.currentTarget;
            stickPreviewBottom.current =
              el.scrollHeight - el.scrollTop - el.clientHeight <= 24;
          }}
        >
          {preview?.text}
          {recording && preview?.busy && hasTranscript && (
            <span
              className={styles.activity}
              role="status"
              aria-label={t("Transcribing…")}
            />
          )}
        </div>
        {placeholder && (
          <div className={styles.placeholder} role="status">
            {placeholder}
          </div>
        )}
        {phase === "failed" && (
          <div role="alert" className={styles.placeholder} title={error}>
            {t("Transcription failed.")}
          </div>
        )}
        {bufferFull && (
          <div className={styles.chunkError} role="alert">
            {t(
              "Recording stopped: too much audio was waiting to be transcribed.",
            )}
          </div>
        )}
        {preview?.failed && (
          <div className={styles.chunkError} role="alert">
            {t("Some audio could not be transcribed.")}
          </div>
        )}
      </div>
      <div className={styles.bar}>
        {recording && hasTranscript && !preview?.busy && (
          <span role="status" className="sr-only">
            {t("Recording")}
          </span>
        )}
        <div className={styles.actions}>
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            className={styles.cancel}
            aria-label={t("Cancel voice input")}
            onClick={reset}
          >
            <X />
          </Button>
          {phase === "polishing" && (
            <Button
              type="button"
              size="icon-sm"
              variant="ghost"
              className={styles.selectedAction}
              aria-label={t("Use raw")}
              onClick={() => useRaw.current?.()}
            >
              <Check weight="bold" />
            </Button>
          )}
          {(preview?.failed || phase === "failed") && (
            <Button
              type="button"
              size="icon-sm"
              variant="ghost"
              className={styles.selectedAction}
              aria-label={t("Retry")}
              onClick={() => {
                bar.current?.focus({ preventScroll: true });
                if (preview?.failed) retryChunks.current?.();
                else void transcribe();
              }}
            >
              <ArrowClockwise />
            </Button>
          )}
          {recording ? (
            <Button
              type="button"
              size="sm"
              tooltip
              className={styles.recording}
              aria-label={t("Stop recording")}
              onClick={stopRecording}
            >
              <span className={styles.equalizer} aria-hidden="true">
                {barWeights.map((weight, index) => {
                  const height = equalizerHeight(
                    recentRms[index],
                    latest,
                    weight,
                  );
                  return (
                    <i
                      key={index}
                      data-active={height > 3 || undefined}
                      style={{ height }}
                    />
                  );
                })}
              </span>
              <span className={styles.timer} aria-hidden="true">
                {Math.floor(elapsed / 60)}:
                {String(elapsed % 60).padStart(2, "0")}
              </span>
              <Stop aria-hidden weight="fill" className={styles.stopIcon} />
            </Button>
          ) : (
            processing && (
              <Tooltip
                onOpenChange={(_open, details) => {
                  if (details.reason === "escape-key")
                    details.allowPropagation();
                }}
              >
                <TooltipTrigger
                  delay={120}
                  render={
                    <span
                      ref={statusBadgeRef}
                      role={placeholder ? undefined : "status"}
                      tabIndex={0}
                      className={styles.statusBadge}
                      aria-label={statusLabel}
                    />
                  }
                >
                  <CircleNotch aria-hidden className={styles.spin} />
                </TooltipTrigger>
                <TooltipPopup>{statusLabel}</TooltipPopup>
              </Tooltip>
            )
          )}
        </div>
      </div>
    </div>
  );
}
