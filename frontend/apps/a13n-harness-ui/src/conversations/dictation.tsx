import { pageLifecycle, pageVisible } from "../page-lifecycle";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Button } from "a13n-ui";
import { Microphone, Stop, X, CircleNotch } from "@phosphor-icons/react";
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

// Six CSS pixels per 64 ms of captured audio.
const pixelsPerMs = 6 / 64;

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
  const [levels, setLevels] = useState<{ id: number; value: number }[]>([]);
  const bar = useRef<HTMLDivElement>(null);
  const rail = useRef<HTMLDivElement>(null);
  const previewScroll = useRef<HTMLDivElement>(null);
  const [preview, setPreview] = useState<ChunkPreview>();
  const [bufferFull, setBufferFull] = useState(false);
  useLayoutEffect(() => {
    const reader = previewScroll.current;
    if (reader) reader.scrollTop = reader.scrollHeight;
  }, [preview?.text]);
  useLayoutEffect(() => {
    if (phase === "requesting") bar.current?.focus({ preventScroll: true });
  }, [phase]);
  const firstSampleAt = useRef<number | undefined>(undefined);
  const drawing = useRef(0);
  // Move the whole strip at display cadence. Audio callbacks only append bars.
  useLayoutEffect(() => {
    const strip = rail.current;
    if (phase !== "recording" || !strip) return;
    const draw = () => {
      if (!pageVisible()) return;
      if (firstSampleAt.current !== undefined) {
        const x = (performance.now() - firstSampleAt.current) * pixelsPerMs;
        strip.style.transform = `translate3d(${-x}px, 0, 0)`;
      }
      drawing.current = requestAnimationFrame(draw);
    };
    draw();
    return () => cancelAnimationFrame(drawing.current);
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
    cancelAnimationFrame(drawing.current);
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
    setLevels([]);
    firstSampleAt.current = undefined;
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
      let sequence = 0;
      let smoothedLevel = 0;
      const level = (value: number) => {
        firstSampleAt.current ??= performance.now();
        smoothedLevel += (value - smoothedLevel) * 0.6;
        const sample = { id: sequence++, value: smoothedLevel };
        setLevels((history) => [...history.slice(-511), sample]);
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
            async (wav) => {
              const audio = await encodeAudio(wav);
              ctl.signal.throwIfAborted();
              const response = await result(
                client.POST("/api/dictation/chunk", {
                  body: { audio },
                  signal: ctl.signal,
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
        ? await recordChunkedAudio(ctl.signal, level, fail, (wav) => {
            if (
              ctl.signal.aborted ||
              audioLimitReached.current ||
              chunks.add(wav)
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
      {preview &&
        (preview.text || preview.busy || preview.failed || bufferFull) && (
          <div className={styles.preview}>
            <div
              ref={previewScroll}
              className={styles.transcript}
              role="log"
              aria-label={t("Live transcript")}
              tabIndex={preview.text ? 0 : undefined}
              dir="auto"
            >
              {preview.text}
              {preview.busy && preview.text && (
                <span
                  className={styles.activity}
                  role="status"
                  aria-label={t("Transcribing…")}
                />
              )}
            </div>
            {preview.busy && !preview.text && (
              <span className={styles.previewStatus} role="status">
                <span className={styles.activity} aria-hidden="true" />
                {t("Transcribing…")}
              </span>
            )}
            {bufferFull && (
              <span className={styles.chunkError} role="alert">
                {t(
                  "Recording stopped: too much audio was waiting to be transcribed.",
                )}
              </span>
            )}
            {preview.failed && (
              <span className={styles.chunkError} role="alert">
                {t("Some audio could not be transcribed.")}
              </span>
            )}
          </div>
        )}
      <div className={styles.bar}>
        <Button
          type="button"
          size="icon-sm"
          variant="ghost"
          aria-label={t("Cancel voice input")}
          onClick={reset}
        >
          <X />
        </Button>
        {phase === "polishing" ? (
          <span role="status" className={styles.polishing}>
            <CircleNotch aria-hidden className={styles.spin} />
            {t("Polishing…")}
          </span>
        ) : phase === "failed" ? (
          <span role="alert" className={styles.failed} title={error}>
            {t("Transcription failed.")}
          </span>
        ) : (
          <div className={styles.wave} aria-hidden="true">
            <div ref={rail} className={styles.samples}>
              {levels.map(({ id, value }) => (
                <i key={id} style={{ left: id * 6, height: 3 + 15 * value }} />
              ))}
            </div>
          </div>
        )}
        {phase !== "failed" && phase !== "polishing" && (
          <span role="status" className="sr-only">
            {phase === "recording"
              ? t("Recording")
              : phase === "requesting"
                ? t("Opening microphone…")
                : preview?.failed
                  ? ""
                  : t("Transcribing…")}
          </span>
        )}
        {preview?.failed && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => {
              bar.current?.focus({ preventScroll: true });
              retryChunks.current?.();
            }}
          >
            {t("Retry")}
          </Button>
        )}
        {phase === "polishing" ? (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={() => useRaw.current?.()}
          >
            {t("Use raw")}
          </Button>
        ) : phase === "failed" ? (
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => {
              bar.current?.focus({ preventScroll: true });
              void transcribe();
            }}
          >
            {t("Retry")}
          </Button>
        ) : phase === "recording" ? (
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            aria-label={t("Stop recording")}
            onClick={stopRecording}
          >
            <Stop weight="fill" />
          </Button>
        ) : (
          (!preview?.failed || preview.busy) && (
            <CircleNotch aria-hidden className={styles.spin} />
          )
        )}
      </div>
    </div>
  );
}
