import { canConnect, pageLifecycle, pageVisible } from "../page-lifecycle";
import * as Y from "yjs";
import type { ReplyAnnotation } from "./reply-quote";
import type { Schema, Transport } from "../transport/client";
import type { LocalInput } from "./local-input";
import type { StopRequest } from "./stop-operation";
import {
  attachmentSelections,
  attachmentToken,
  inlinePattern,
  isReadyAttachment,
  orderedInput,
  type OrderedInputPart,
} from "./inline-attachments";

const remote = Symbol("server draft");
const captureClear = Symbol("accepted capture");
export function encode(bytes: Uint8Array): string {
  let value = "";
  for (const byte of bytes) value += String.fromCharCode(byte);
  return btoa(value);
}
export function decode(value: string): Uint8Array {
  return Uint8Array.from(atob(value), (character) => character.charCodeAt(0));
}
export function replica(update?: Uint8Array): Y.Doc {
  const doc = new Y.Doc();
  doc.getText("text");
  doc.getMap<string>("attachments");
  if (update) Y.applyUpdate(doc, update);
  return doc;
}
export function optionsReplica(update?: Uint8Array): Y.Doc {
  const doc = new Y.Doc();
  doc.getMap("options");
  if (update) Y.applyUpdate(doc, update);
  return doc;
}
export function composerOptions(doc: Y.Doc) {
  const options = doc.getMap("options");
  return {
    mode: (options.get("mode") ?? "normal") as "normal" | "goal" | "worktree",
  };
}
export function values(doc: Y.Doc) {
  return {
    prompt: doc.getText("text").toString().replace(inlinePattern, ""),
    attachment_ids: attachmentSelections(doc)
      .map(({ id }) => id)
      .filter(isReadyAttachment),
  };
}
// State vectors alone miss deletions. Compare the complete accepted snapshot,
// including deletion ranges, using Yjs public snapshot/update APIs.
export function covers(accepted: Y.Snapshot, local: Y.Snapshot): boolean {
  for (const [client, clock] of local.sv) {
    if ((accepted.sv.get(client) ?? 0) < clock) return false;
  }
  for (const [client, ranges] of local.ds.clients) {
    const received = accepted.ds.clients.get(client) ?? [];
    for (const range of ranges) {
      let end = range.clock;
      for (const item of received) {
        if (item.clock > end) break;
        end = Math.max(end, item.clock + item.len);
        if (end >= range.clock + range.len) break;
      }
      if (end < range.clock + range.len) return false;
    }
  }
  return true;
}
export type ComposerCapture = {
  doc: Y.Doc;
  optionsDoc: Y.Doc;
  options: ReturnType<typeof composerOptions>;
  draftId?: string;
  localDocument?: Y.Doc;
  input: ReturnType<typeof values>;
  parts: ReturnType<typeof orderedInput>;
};
type CaptureToClear = Pick<
  ComposerCapture,
  "doc" | "optionsDoc" | "draftId" | "localDocument"
>;
export const directOutcomeMessage =
  "Your message may already be sent. Open the chat and check before sending again.";

export type DraftCapture = ComposerCapture & {
  draftId: string;
  snapshot: Schema<"DraftCapture">;
};
export type Submission =
  | { kind: "idle" }
  | { kind: "pending"; action: "send" | "steer"; sourceId?: string }
  | {
      kind: "unknown";
      action: "send" | "steer";
      message: string;
      receipt?: string;
      sourceId?: string;
    }
  | {
      kind: "accepted";
      action?: "send" | "steer";
      receipt: string;
      retryParts?: OrderedInputPart[];
    }
  | { kind: "rejected"; message: string; raw?: boolean; skillCatalog?: true };

export class ThreadDraft {
  doc = replica();
  optionsDoc = optionsReplica();
  undo = new Y.UndoManager(this.doc.getText("text"));
  // Retained IDs are a registry, not undoable editor content. In particular,
  // finishing an asynchronous upload must not revive a pending upload on undo.
  uploads = new Map<
    string,
    { file: File; status: "staged" | "pending" | "failed" }
  >();
  draftId: string | undefined;
  participantId: string | undefined;
  participants: Schema<"DraftFrame">["participants"] = {};
  status = "Disconnected";
  error = "";
  errorRaw = false;
  submission: Submission = { kind: "idle" };
  dismissedPrediction?: string;
  private guestPrediction?: Schema<"CachedInputPrediction"> | null;
  get prediction() {
    return this.sharedOptions
      ? (this.optionsDoc.getMap("options").get("prediction") as
          Schema<"CachedInputPrediction"> | undefined)
      : this.guestPrediction;
  }
  // Private cancellation feedback, never serialized into the shared document.
  stop: StopRequest | undefined;
  // Private presentation only. This is neither shared input nor an execution queue.
  localInputs: LocalInput[] = [];
  // Unsent quotations belong to this participant, not the shared text replica.
  annotations: ReplyAnnotation[] = [];
  private annotationKey?: string;
  bindAnnotations(threadId: string, shareId?: string) {
    const key =
      "a13n-harness-ui.annotations:" +
      JSON.stringify([shareId ?? null, threadId]);
    if (this.annotationKey === key) return;
    this.annotationKey = key;
    this.annotations = [];
    try {
      const raw = sessionStorage.getItem(key);
      if (raw) {
        const notes = JSON.parse(raw);
        if (Array.isArray(notes))
          this.annotations = notes.filter(
            (note) =>
              note &&
              typeof note.id === "string" &&
              typeof note.source === "string" &&
              Number.isInteger(note.start) &&
              note.start >= 0 &&
              typeof note.text === "string" &&
              typeof note.raw === "string" &&
              typeof note.comment === "string",
          );
      }
    } catch {
      /* Storage can be unavailable in private browsing. */
    }
  }
  getAnnotations = () => this.annotations;
  setAnnotations(notes: ReplyAnnotation[]) {
    this.annotations = notes;
    if (this.annotationKey) {
      try {
        if (notes.length)
          sessionStorage.setItem(this.annotationKey, JSON.stringify(notes));
        else sessionStorage.removeItem(this.annotationKey);
      } catch {
        /* Keep annotations usable in memory if storage is unavailable. */
      }
    }
    this.notify();
  }
  get mode() {
    return composerOptions(this.optionsDoc).mode;
  }
  set mode(value: "normal" | "goal" | "worktree") {
    this.setOption("mode", value);
  }
  private setOption(key: string, value: unknown) {
    const options = this.optionsDoc.getMap("options");
    if (value === undefined) options.delete(key);
    else options.set(key, value);
  }
  // Private intent: establish the durable Coordinator role before the next Send.
  coordinator?: boolean;
  private uncertainLocalCapture?: CaptureToClear;

  get localCaptureUnderReview() {
    return this.uncertainLocalCapture;
  }

  holdUncertainLocalCapture(capture: CaptureToClear) {
    this.uncertainLocalCapture = capture;
  }

  private resolveUncertainCapture(consume: boolean) {
    const captured = this.uncertainLocalCapture;
    this.uncertainLocalCapture = undefined;
    if (!captured) return;
    if (consume) this.clear(captured, true);
    captured.doc.destroy();
    captured.optionsDoc.destroy();
    this.send?.();
  }

  allowNewSubmission() {
    this.submission = { kind: "idle" };
    this.resolveUncertainCapture(false);
    this.notify();
  }

  // A live or saved source can arrive while its HTTP acknowledgement is pending.
  observedSteer?: string;
  confirmSubmission(sources: ReadonlySet<string | undefined>) {
    const submission = this.submission;
    if (
      submission.kind === "pending" &&
      submission.action === "steer" &&
      submission.sourceId &&
      sources.has(submission.sourceId)
    )
      this.observedSteer = submission.sourceId;
    const retained = this.localInputs.filter(
      (input) => !input.steerReceipt || !sources.has(input.id),
    );
    if (retained.length !== this.localInputs.length) {
      this.localInputs = retained;
      this.notify();
    }
    if (
      submission.kind !== "unknown" ||
      !submission.sourceId ||
      !sources.has(submission.sourceId)
    )
      return;
    const input = this.localInputs.find(
      (input) => input.id === submission.sourceId,
    );
    if (input) input.state = "accepted";
    // The room already consumes shared captures. Local captures are ours.
    this.submission = { kind: "idle" };
    this.resolveUncertainCapture(true);
    this.notify();
  }

  finishSteers(activeReceipt: string | null | undefined) {
    let changed = false;
    for (const input of this.localInputs) {
      if (
        input.steerReceipt &&
        input.state === "accepted" &&
        input.steerReceipt !== activeReceipt
      ) {
        input.state = "unconfirmed";
        changed = true;
      }
    }
    if (changed) this.notify();
  }

  coordinatorUncertain = false;
  convertedThreadId: string | undefined;
  replacement: Schema<"DraftFrame"> | undefined;
  private accepted: Y.Snapshot | undefined;
  private acceptedUpdate: string | undefined;
  private acceptedOptions: Y.Snapshot | undefined;
  private acceptedOptionsUpdate: string | undefined;
  private sharedOptions = false;
  private listeners = new Set<() => void>();
  private version = 0;
  private send: (() => void) | undefined;
  private documentChanged = (_update: Uint8Array, origin: unknown) => {
    if (origin !== remote) {
      this.error = "";
      this.errorRaw = false;
      this.send?.();
    }
    this.notify();
  };
  constructor() {
    this.doc.on("update", this.documentChanged);
    this.optionsDoc.on("update", this.documentChanged);
  }
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
  getSnapshot = () => this.version;
  // CodeMirror owns the text and selection. React needs only the input states
  // used by controls, not an update on each local edit and server echo.
  private composerSnapshot: unknown[] = [];
  private composerVersion = -1;
  getComposerSnapshot = () => {
    if (this.version === this.composerVersion) return this.composerSnapshot;
    this.composerVersion = this.version;
    const text = this.doc.getText("text").toString();
    const next = [
      this.doc,
      this.draftId,
      this.status,
      this.error,
      this.errorRaw,
      this.replacement,
      this.mode,
      this.coordinator,
      this.coordinatorUncertain,
      this.submission,
      this.stop,
      this.stop?.phase,
      this.stop?.outcome,
      this.annotations,
      this.prediction?.continuation_id,
      this.prediction?.text,
      this.dismissedPrediction,
      !text.length,
      !!text.replace(inlinePattern, "").trim(),
      text.startsWith("/") ? text.split(/\s/, 1)[0] : null,
      ...this.getAttachmentSnapshot(),
    ];
    if (
      next.length !== this.composerSnapshot.length ||
      next.some((value, i) => value !== this.composerSnapshot[i])
    )
      this.composerSnapshot = next;
    return this.composerSnapshot;
  };
  private attachmentSnapshot: unknown[] = [];
  private attachmentVersion = -1;
  getAttachmentSnapshot = () => {
    if (this.version === this.attachmentVersion) return this.attachmentSnapshot;
    this.attachmentVersion = this.version;
    const next = attachmentSelections(this.doc).flatMap(({ key, id }) => {
      const upload = this.uploads.get(key);
      return [key, id, upload?.file, upload?.status];
    });
    if (
      next.length !== this.attachmentSnapshot.length ||
      next.some((value, i) => value !== this.attachmentSnapshot[i])
    )
      this.attachmentSnapshot = next;
    return this.attachmentSnapshot;
  };
  private historySnapshot = {
    submission: this.submission,
    inputs: [] as LocalInput[],
  };
  // Input preparation mutates its private LocalInput in place. Compare the small
  // presentation list, never the CRDT document or the saved transcript.
  getHistorySnapshot = () => {
    const previous = this.historySnapshot;
    if (
      previous.submission !== this.submission ||
      previous.inputs.length !== this.localInputs.length ||
      this.localInputs.some((input, index) => {
        const old = previous.inputs[index];
        return (
          old?.id !== input.id ||
          old.action !== input.action ||
          old.state !== input.state ||
          old.parts !== input.parts
        );
      })
    ) {
      this.historySnapshot = {
        submission: this.submission,
        inputs: this.localInputs.map((input) => ({ ...input })),
      };
    }
    return this.historySnapshot;
  };
  notify() {
    this.version++;
    this.listeners.forEach((listener) => listener());
  }
  get hasUnsentInput() {
    return (
      this.annotations.length > 0 ||
      !!values(this.doc).prompt.trim() ||
      attachmentSelections(this.doc).length > 0
    );
  }
  get hasUnacknowledgedEdits() {
    return this.accepted
      ? !covers(this.accepted, Y.snapshot(this.doc))
      : this.hasUnsentInput;
  }
  hasUnrecoverableInput(savedInBrowser: boolean) {
    return (
      // Quotations are tab-scoped; draft saves also omit local file bytes.
      this.annotations.length > 0 ||
      attachmentSelections(this.doc).some(({ key }) => this.uploads.has(key)) ||
      (!savedInBrowser &&
        (this.submission.kind === "pending" ||
          this.submission.kind === "unknown" ||
          (this.hasUnsentInput &&
            (!!this.replacement || this.hasUnacknowledgedEdits))))
    );
  }
  get synchronized() {
    return (
      this.status === "Connected" &&
      !this.replacement &&
      !this.error &&
      !!this.accepted &&
      covers(this.accepted, Y.snapshot(this.doc)) &&
      (!this.sharedOptions ||
        (!!this.acceptedOptions &&
          covers(this.acceptedOptions, Y.snapshot(this.optionsDoc))))
    );
  }
  capture(): DraftCapture {
    if (!this.synchronized || !this.draftId)
      throw new Error("Synchronize your edits before sending.");
    const captured = this.captureInput();
    return {
      ...captured,
      draftId: this.draftId,
      snapshot: {
        draft_id: this.draftId,
        update_base64: encode(Y.encodeStateAsUpdate(captured.doc)),
        ...(this.sharedOptions
          ? {
              options_update_base64: encode(
                Y.encodeStateAsUpdate(captured.optionsDoc),
              ),
            }
          : {}),
      },
    };
  }
  captureLocal(): ComposerCapture {
    if (
      this.draftId ||
      this.replacement ||
      attachmentSelections(this.doc).length
    )
      throw new Error("Synchronize your edits before sending.");
    return { ...this.captureInput(), localDocument: this.doc };
  }
  private captureInput(): ComposerCapture {
    const doc = replica(Y.encodeStateAsUpdate(this.doc));
    const optionsDoc = optionsReplica(Y.encodeStateAsUpdate(this.optionsDoc));
    try {
      return {
        doc,
        optionsDoc,
        options: composerOptions(optionsDoc),
        input: values(doc),
        parts: orderedInput(doc),
      };
    } catch (error) {
      doc.destroy();
      optionsDoc.destroy();
      throw error;
    }
  }
  clear(captured: CaptureToClear, resetMode = false) {
    // Never apply an old incarnation's deletion to a replacement draft.
    if (
      this.replacement ||
      (captured.localDocument
        ? captured.localDocument !== this.doc
        : captured.draftId !== this.draftId)
    )
      return;
    captured.doc.transact(() => {
      captured.doc
        .getText("text")
        .delete(0, captured.doc.getText("text").length);
      // Keep registry identities: uncaptured paste, undo and late peer inserts
      // can still reference tokens outside this accepted capture.
    });
    this.undo.stopCapturing();
    Y.applyUpdate(this.doc, Y.encodeStateAsUpdate(captured.doc), captureClear);
    if (resetMode) {
      captured.optionsDoc.getMap("options").delete("mode");
      Y.applyUpdate(
        this.optionsDoc,
        Y.encodeStateAsUpdate(captured.optionsDoc),
        captureClear,
      );
    }
    this.undo.clear();
    for (const key of this.uploads.keys())
      if (!this.doc.getMap("attachments").has(key)) this.uploads.delete(key);
  }
  mergeLocalInputFrom(source: ThreadDraft) {
    if (source === this || source.draftId) return;
    if (source.uncertainLocalCapture && source.submission.kind === "unknown") {
      this.uncertainLocalCapture = {
        ...source.uncertainLocalCapture,
        localDocument: this.doc,
      };
      source.uncertainLocalCapture = undefined;
      this.submission = source.submission;
    }
    for (const [key, upload] of source.uploads) this.uploads.set(key, upload);
    const known = new Set(this.localInputs.map((input) => input.id));
    this.localInputs = [
      ...this.localInputs,
      ...source.localInputs.filter((input) => !known.has(input.id)),
    ];
    Y.applyUpdate(this.doc, Y.encodeStateAsUpdate(source.doc));
    Y.applyUpdate(this.optionsDoc, Y.encodeStateAsUpdate(source.optionsDoc));
    this.notify();
  }

  mergeUnacknowledgedFrom(source: ThreadDraft) {
    if (this === source || !this.draftId || this.draftId !== source.draftId)
      return;
    const unsentOptions =
      source.acceptedOptions &&
      !covers(source.acceptedOptions, Y.snapshot(source.optionsDoc));
    if (!source.hasUnacknowledgedEdits && !unsentOptions) return;
    Y.applyUpdate(this.doc, Y.encodeStateAsUpdate(source.doc));
    Y.applyUpdate(this.optionsDoc, Y.encodeStateAsUpdate(source.optionsDoc));
  }
  receive(frame: Schema<"DraftFrame">, acceptsConversion = false) {
    if (this.draftId && this.draftId !== frame.draft_id) {
      this.replacement = frame;
      this.status = "Server restarted";
      this.notify();
      return;
    }
    this.draftId = frame.draft_id;
    this.participantId = frame.participant_id;
    this.participants = frame.participants;
    if (acceptsConversion && frame.converted_thread_id)
      this.convertedThreadId = frame.converted_thread_id;
    if (frame.update_base64 !== this.acceptedUpdate) {
      const update = decode(frame.update_base64);
      const server = replica(update);
      this.accepted = Y.snapshot(server);
      server.destroy();
      Y.applyUpdate(this.doc, update, remote);
      this.acceptedUpdate = frame.update_base64;
    }
    this.sharedOptions = frame.options_update_base64 != null;
    this.guestPrediction = frame.prediction;
    if (
      frame.options_update_base64 != null &&
      frame.options_update_base64 !== this.acceptedOptionsUpdate
    ) {
      const update = decode(frame.options_update_base64);
      const server = optionsReplica(update);
      this.acceptedOptions = Y.snapshot(server);
      server.destroy();
      Y.applyUpdate(this.optionsDoc, update, remote);
      this.acceptedOptionsUpdate = frame.options_update_base64;
    }
    this.status = frame.closed ? "Disconnected" : "Connected";
    this.notify();
  }
  joinReplacement(restore: boolean) {
    const frame = this.replacement;
    if (!frame) return;
    const oldText = this.doc.getText("text").toString();
    const oldOptions = this.optionsDoc.getMap("options").toJSON();
    delete oldOptions.prediction;
    const oldAttachments = [
      ...this.doc.getMap<string>("attachments").entries(),
    ];
    if (restore) {
      for (const { key, id } of attachmentSelections(this.doc)) {
        const upload = this.uploads.get(key);
        if (id === "pending" && upload?.status === "pending") {
          // Upload completion targets the old document. Keep the bytes retryable.
          upload.status = "failed";
        }
      }
    } else {
      this.uploads.clear();
    }
    this.doc.off("update", this.documentChanged);
    this.undo.destroy();
    this.doc.destroy();
    this.optionsDoc.off("update", this.documentChanged);
    this.optionsDoc.destroy();
    this.optionsDoc = optionsReplica();
    this.optionsDoc.on("update", this.documentChanged);
    this.acceptedOptions = undefined;
    this.acceptedOptionsUpdate = undefined;
    this.doc = replica();
    this.undo = new Y.UndoManager(this.doc.getText("text"));
    this.doc.on("update", this.documentChanged);
    this.draftId = undefined;
    this.acceptedUpdate = undefined;
    this.accepted = undefined;
    this.replacement = undefined;
    this.error = "";
    this.errorRaw = false;
    this.receive(frame);
    if (restore)
      this.doc.transact(() => {
        this.doc
          .getText("text")
          .insert(this.doc.getText("text").length, oldText);
        for (const [key, id] of oldAttachments)
          this.doc
            .getMap("attachments")
            .set(
              key,
              id === "pending" && this.uploads.get(key)?.status === "failed"
                ? "failed"
                : id,
            );
      });
    if (restore && this.sharedOptions)
      this.optionsDoc.transact(() => {
        for (const [key, value] of Object.entries(oldOptions))
          this.optionsDoc.getMap("options").set(key, value);
      });
    this.send?.();
    this.notify();
  }
  addAttachment(id: string, at = this.doc.getText("text").length) {
    if (attachmentSelections(this.doc).length >= 8)
      throw new Error("Select up to eight attachments.");
    const key = `inline-${crypto.randomUUID()}`;
    this.undo.stopCapturing();
    this.doc.transact(() => {
      this.doc.getMap("attachments").set(key, id);
      this.doc.getText("text").insert(at, attachmentToken(key));
    });
    this.undo.stopCapturing();
    return key;
  }
  removeAttachment(key: string, at?: number) {
    const selection = attachmentSelections(this.doc).find(
      (item) => item.key === key && (at === undefined || item.from === at),
    );
    if (!selection) return;
    this.undo.stopCapturing();
    this.doc
      .getText("text")
      .delete(selection.from, selection.to - selection.from);
    this.undo.stopCapturing();
  }
  connect(
    transport: Transport,
    threadId: string,
    unauthorized: () => void,
    composerProtected = () => false,
  ) {
    this.convertedThreadId = undefined;
    const preThread = threadId.startsWith("draft_");
    let stopped = false;
    let socket: WebSocket | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let handshake: ReturnType<typeof setTimeout> | undefined;
    let presenceExpiry: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;
    let joined = false;
    // Keep one complete update in flight. Edits remain in the local CRDT and
    // the next accepted snapshot flushes their latest merged state, not a queue
    // of obsolete full documents. Deletions participate in acknowledgement.
    let inFlight: { input: Y.Snapshot; options?: Y.Snapshot } | undefined;
    let latestPresence: Schema<"DraftPresence"> | undefined;
    let presenceUpdated = 0;
    const sendPresence = () => {
      if (
        latestPresence &&
        joined &&
        !this.replacement &&
        this.draftId &&
        socket?.readyState === WebSocket.OPEN
      )
        socket.send(
          JSON.stringify({
            kind: "presence",
            draft_id: this.draftId,
            presence:
              Date.now() - presenceUpdated < 30000
                ? latestPresence
                : { ...latestPresence, anchor: null, head: null },
          } satisfies Schema<"DraftCommand">),
        );
    };
    const watchPresenceExpiry = () => {
      clearTimeout(presenceExpiry);
      presenceExpiry = setTimeout(() => {
        this.participants = {};
        this.notify();
      }, 30000);
    };
    this.send = () => {
      if (
        !canConnect() ||
        !joined ||
        inFlight ||
        this.status !== "Connected" ||
        this.synchronized ||
        this.replacement ||
        this.uncertainLocalCapture ||
        !this.draftId ||
        socket?.readyState !== WebSocket.OPEN
      )
        return;
      const update = Y.encodeStateAsUpdate(this.doc);
      const optionsUpdate = this.sharedOptions
        ? Y.encodeStateAsUpdate(this.optionsDoc)
        : undefined;
      if (update.length + (optionsUpdate?.length ?? 0) > 512 * 1024) {
        this.errorRaw = false;
        this.error =
          "This draft is over the 512 KiB limit. Copy your text before joining a new draft.";
        this.notify();
        return;
      }
      inFlight = {
        input: Y.snapshot(this.doc),
        options: optionsUpdate ? Y.snapshot(this.optionsDoc) : undefined,
      };
      socket.send(
        JSON.stringify({
          kind: "sync",
          draft_id: this.draftId,
          update_base64: encode(update),
          ...(optionsUpdate
            ? { options_update_base64: encode(optionsUpdate) }
            : {}),
        } satisfies Schema<"DraftCommand">),
      );
    };
    const disconnect = (closeSocket = true) => {
      const current = socket;
      clearTimeout(handshake);
      socket = undefined;
      joined = false;
      inFlight = undefined;
      clearTimeout(presenceExpiry);
      this.participants = {};
      this.status = "Disconnected";
      if (closeSocket) current?.close();
      this.notify();
    };
    const reconsider = () => {
      // Once the admitted sync settles, unsent tail edits and sync errors are
      // local to this replica. Keep them in memory and reconcile on rejoin.
      if (
        pageLifecycle.getSnapshot().phase === "quiesced" &&
        socket &&
        joined &&
        !inFlight &&
        !this.replacement &&
        this.submission.kind !== "pending" &&
        this.submission.kind !== "unknown" &&
        ![...this.uploads.values()].some(({ status }) => status !== "failed") &&
        !composerProtected()
      )
        disconnect();
    };
    const scheduleRetry = () => {
      const generation = pageLifecycle.getSnapshot().generation;
      retry = setTimeout(
        () => {
          if (pageLifecycle.getSnapshot().generation === generation) connect();
        },
        Math.min(1000 * 2 ** failures++, 15000),
      );
    };
    const connect = () => {
      if (stopped || socket || !canConnect()) return;
      const generation = pageLifecycle.getSnapshot().generation;
      joined = false;
      inFlight = undefined;
      this.status = "Connecting";
      this.notify();
      const url = transport.socketUrl(
        preThread
          ? `/api/new-drafts/${encodeURIComponent(threadId)}/connect`
          : `/api/threads/${encodeURIComponent(threadId)}/draft/connect`,
      );
      const ws = new WebSocket(url);
      socket = ws;
      handshake = setTimeout(() => {
        if (socket !== ws || ws.readyState !== WebSocket.CONNECTING) return;
        disconnect();
        if (canConnect()) scheduleRetry();
      }, 10000);
      ws.onopen = () => {
        if (socket !== ws) return;
        clearTimeout(handshake);
        if (
          !canConnect() ||
          generation !== pageLifecycle.getSnapshot().generation
        )
          return disconnect();
        ws.send(JSON.stringify({ api_key: transport.key }));
      };
      ws.onmessage = (event) => {
        if (socket !== ws) return;
        try {
          const frame: unknown = JSON.parse(String(event.data));
          if (typeof frame !== "object" || frame === null)
            throw new Error("Invalid draft frame.");
          if ("error" in frame) {
            // Do not retry a rejected update automatically. A subsequent local
            // correction may send again, or reconnect may reconcile the room.
            inFlight = undefined;
            const error = frame.error;
            this.errorRaw =
              typeof error === "object" && error !== null && "message" in error;
            this.error =
              typeof error === "object" && error !== null && "message" in error
                ? String(error.message)
                : "Draft synchronization rejected.";
            this.notify();
            return;
          }
          if (
            !("kind" in frame) ||
            frame.kind !== "draft" ||
            !("draft_id" in frame) ||
            typeof frame.draft_id !== "string" ||
            !("update_base64" in frame) ||
            typeof frame.update_base64 !== "string" ||
            !("participants" in frame) ||
            typeof frame.participants !== "object"
          )
            throw new Error("Invalid draft frame.");
          const first = !joined;
          joined = true;
          if (frame.draft_id !== this.draftId) inFlight = undefined;
          this.receive(frame as Schema<"DraftFrame">, preThread);
          if (socket !== ws) return;
          if (
            inFlight &&
            this.accepted &&
            covers(this.accepted, inFlight.input) &&
            (!inFlight.options ||
              (this.acceptedOptions &&
                covers(this.acceptedOptions, inFlight.options)))
          ) {
            inFlight = undefined;
            if (!this.error) this.send?.();
          }
          clearTimeout(presenceExpiry);
          // A half-open receiver must not leave peer carets painted indefinitely.
          if (pageVisible()) watchPresenceExpiry();
          failures = 0;
          if (first) {
            if (!this.synchronized) this.send?.();
            if (pageVisible()) sendPresence();
          }
          reconsider();
        } catch (error) {
          this.errorRaw = false;
          this.error =
            error instanceof Error
              ? error.message
              : "Draft synchronization failed.";
          this.notify();
          ws.close(1002, "Invalid draft frame");
        }
      };
      ws.onclose = (event) => {
        if (socket !== ws) return;
        if (latestPresence)
          latestPresence = { ...latestPresence, anchor: null, head: null };
        disconnect(false);
        if (!canConnect()) return;
        if (event.code === 4401 || (transport.shareId && event.code === 4403)) {
          unauthorized();
          return;
        }
        if (preThread && (this.convertedThreadId || event.code === 4404))
          return;
        scheduleRetry();
      };
    };
    const unsubscribe = pageLifecycle.subscribe((state, previous) => {
      clearTimeout(retry);
      if (canConnect()) {
        failures = 0;
        if (socket) {
          if (joined) watchPresenceExpiry();
          this.send?.();
        } else connect();
      } else {
        clearTimeout(presenceExpiry);
        if (socket && (!state.online || socket.readyState !== WebSocket.OPEN))
          disconnect();
        else if (state.phase === "quiesced") reconsider();
        if (latestPresence) {
          const hadSelection =
            latestPresence.anchor != null || latestPresence.head != null;
          latestPresence = { ...latestPresence, anchor: null, head: null };
          // A retained draft room must not advertise a hidden caret until TTL.
          if (hadSelection && state.online && previous.phase === "visible")
            sendPresence();
        }
      }
    });
    const wake = () => {
      if (socket?.readyState === WebSocket.OPEN || !canConnect()) return;
      clearTimeout(retry);
      if (socket) disconnect();
      failures = 0;
      connect();
    };
    const offWake = transport.connectivity?.onWake(wake);
    const offRecovery = transport.connectivity?.onRecovery(wake);
    const unsubscribeDraft = this.subscribe(() => {
      if (pageLifecycle.getSnapshot().phase === "quiesced") reconsider();
    });
    connect();
    return {
      presence: (presence: Schema<"DraftPresence">) => {
        latestPresence = presence;
        presenceUpdated = Date.now();
        if (canConnect()) sendPresence();
      },
      close: () => {
        stopped = true;
        this.send = undefined;
        unsubscribe();
        unsubscribeDraft();
        offWake?.();
        offRecovery?.();
        clearTimeout(retry);
        disconnect();
      },
    };
  }
}
