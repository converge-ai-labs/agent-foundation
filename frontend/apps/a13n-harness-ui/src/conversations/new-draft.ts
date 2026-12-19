import * as Y from "yjs";
import type { Schema } from "../transport/client";
import {
  decode,
  directOutcomeMessage,
  encode,
  optionsReplica,
  replica,
  ThreadDraft,
  values,
} from "./draft";
import { attachmentToken } from "./inline-attachments";

const LEGACY_STORAGE_KEY = "a13n-harness-ui.new-draft";
const offlinePrefix = (scope: string) =>
  `a13n-harness-ui.offline-draft.${scope}.`;

type LegacyModel = Schema<"ModelControlSelection"> & {
  model_id?: string;
  agent?: string;
  effective_model?: string;
};

export function migrateLegacyModel(
  choice: LegacyModel,
  defaults: Schema<"NewThreadDefaults">,
  agent?: Pick<Schema<"AgentSummary">, "agent_id" | "model_id">,
  models?: readonly Pick<Schema<"ModelSummary">, "model_id">[],
): Schema<"NewThreadDefaults"> {
  const model =
    "default_model_id" in defaults
      ? defaults.default_model_id
      : choice.model_id;
  if (
    (choice.agent && choice.agent !== agent?.agent_id) ||
    (choice.effective_model &&
      choice.effective_model !== (model ?? agent?.model_id)) ||
    (model && models && !models.some(({ model_id }) => model_id === model))
  )
    return {};
  const { thinking, fast, reasoning_mode } = choice;
  return {
    ...(!("default_model_id" in defaults) && choice.model_id
      ? { default_model_id: choice.model_id }
      : {}),
    ...(!("model_controls" in defaults) &&
    (thinking != null || fast != null || reasoning_mode != null)
      ? { model_controls: { thinking, fast, reasoning_mode } }
      : {}),
  };
}

export function newDraftId(): string {
  return `draft_${crypto.randomUUID().replaceAll("-", "")}`;
}

export function threadIdForNewDraft(draftId: string): string {
  return `thread_${draftId.slice("draft_".length)}`;
}

export function deriveLegacyDraftId(legacyThreadId: string): string {
  const hex = legacyThreadId.replace(/^thread[-_]/, "");
  return /^[0-9a-f]{32}$/.test(hex) ? `draft_${hex}` : newDraftId();
}

export type LegacyDraftImport = {
  draftId: string;
  defaults: Schema<"NewThreadDefaults">;
  coordinator: boolean;
  coordinatorThreadId?: string;
  acpOptions?: Schema<"AcpOptionSelection">;
  updateBase64: string;
  optionsUpdateBase64?: string;
};

export type LegacyDraftSlot =
  | { kind: "empty_or_invalid"; raw: string }
  | { kind: "importable"; raw: string; draft: LegacyDraftImport }
  | {
      kind: "needs_reconcile";
      raw: string;
      threadId: string;
      draft: LegacyDraftImport | null;
    };

export function readLegacyDraftStorage(): string | null {
  try {
    return localStorage.getItem(LEGACY_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function readLegacyDraftSlot(
  raw = readLegacyDraftStorage(),
): LegacyDraftSlot | null {
  if (raw === null) return null;
  try {
    const saved = JSON.parse(raw);
    if (
      saved?.version === 1 &&
      typeof saved.threadId === "string" &&
      /^thread[-_][0-9a-f]{32}$/.test(saved.threadId)
    ) {
      const draft = parseLegacyInput(saved);
      if (
        saved.created ||
        saved.attempted ||
        saved.submission === "pending" ||
        saved.submission === "unknown"
      )
        return {
          kind: "needs_reconcile",
          raw,
          threadId: saved.threadId,
          draft,
        };
      if (draft) return { kind: "importable", raw, draft };
    }
  } catch {
    // An unreadable slot can still be downloaded as a backup.
  }
  return { kind: "empty_or_invalid", raw };
}

function parseLegacyInput(saved: {
  threadId: string;
  [key: string]: any;
}): LegacyDraftImport | null {
  try {
    if (typeof saved.update !== "string") return null;
    const doc = new Y.Doc();
    const optionsDoc = new Y.Doc();
    try {
      Y.applyUpdate(doc, decode(saved.update));
      if (typeof saved.optionsUpdate === "string")
        Y.applyUpdate(optionsDoc, decode(saved.optionsUpdate));
      // The legacy slot has no portable file bytes or draft attachment IDs.
      const registry = doc.getMap<string>("attachments");
      const text = doc.getText("text");
      for (const oldKey of [...registry.keys()]
        .filter((key) => !key.startsWith("inline-"))
        .sort()) {
        const key = `inline-${crypto.randomUUID()}`;
        registry.set(key, "failed");
        text.insert(text.length, attachmentToken(key));
        registry.delete(oldKey);
      }
      for (const [key, val] of registry.entries()) {
        if (val !== "failed") registry.set(key, "failed");
      }
      if (!values(doc).prompt.trim()) return null;
      const defaults: Schema<"NewThreadDefaults"> = {};
      if (saved.defaults && typeof saved.defaults === "object") {
        for (const key of [
          "project_id",
          "agent_id",
          "default_model_id",
          "default_environment",
          "environment_profile_id",
        ] as const) {
          const v = saved.defaults[key];
          if (v === null || typeof v === "string") defaults[key] = v;
        }
        if (
          saved.defaults.model_controls &&
          typeof saved.defaults.model_controls === "object" &&
          !Array.isArray(saved.defaults.model_controls)
        )
          defaults.model_controls = saved.defaults.model_controls;
      }
      const options = optionsDoc.getMap("options");
      const environment =
        saved.defaults ?? options.get("environment") ?? saved.environment;
      for (const key of ["local_roots", "environment_bindings"] as const) {
        if (Array.isArray(environment?.[key]))
          Object.assign(defaults, { [key]: environment[key] });
      }
      const rawModel = saved.legacyModel ?? options.get("model");
      if (rawModel || typeof saved.modelId === "string") {
        const choice: LegacyModel = {
          ...rawModel,
          model_id: rawModel?.model_id ?? saved.modelId,
        };
        const agent =
          defaults.agent_id && defaults.default_model_id
            ? {
                agent_id: defaults.agent_id,
                model_id: defaults.default_model_id,
              }
            : undefined;
        Object.assign(defaults, migrateLegacyModel(choice, defaults, agent));
      }
      options.delete("environment");
      options.delete("model");
      options.delete("prediction");
      if (!saved.optionsUpdate && saved.mode === "goal")
        options.set("mode", "goal");
      const acp = saved.acp?.selection;
      const acpOptions =
        typeof acp?.scope === "string" &&
        acp.values &&
        typeof acp.values === "object" &&
        !Array.isArray(acp.values) &&
        Object.values(acp.values).every(
          (v) => typeof v === "string" || typeof v === "boolean",
        )
          ? {
              scope: acp.scope,
              values: acp.values,
              labels: acp.labels,
              roles: acp.roles,
            }
          : undefined;
      const coordinatorThreadId =
        typeof saved.coordinatorThreadId === "string" &&
        saved.coordinatorThreadId
          ? saved.coordinatorThreadId
          : undefined;
      return {
        draftId: deriveLegacyDraftId(saved.threadId),
        defaults,
        coordinator: !coordinatorThreadId && saved.coordinator === true,
        coordinatorThreadId,
        acpOptions,
        updateBase64: encode(Y.encodeStateAsUpdate(doc)),
        optionsUpdateBase64: encode(Y.encodeStateAsUpdate(optionsDoc)),
      };
    } finally {
      doc.destroy();
      optionsDoc.destroy();
    }
  } catch {
    return null;
  }
}

export function clearLegacyDraftStorage(raw: string): void {
  // Preserve an observable replacement; localStorage has no compare-and-remove.
  try {
    if (localStorage.getItem(LEGACY_STORAGE_KEY) === raw)
      localStorage.removeItem(LEGACY_STORAGE_KEY);
  } catch {
    /* Storage may be unavailable. */
  }
}

export type OfflineDraftSnapshot = {
  draftId: string;
  defaults: Schema<"NewThreadDefaults">;
  coordinator: boolean;
  coordinatorThreadId?: string;
  acpOptions?: Schema<"AcpOptionSelection">;
  updateBase64: string;
  optionsUpdateBase64: string;
  materialized?: boolean;
  createAttempt?: "draft" | "thread";
  directReview?: DirectSubmissionReview;
  configDirty?: boolean;
  configVersion?: number;
};

type DirectSubmissionReview = {
  sourceId: string;
  updateBase64: string;
  optionsUpdateBase64: string;
};

export function directSubmissionReview(
  composer: ThreadDraft,
): DirectSubmissionReview | undefined {
  const captured = composer.localCaptureUnderReview;
  const submission = composer.submission;
  if (captured && submission.kind === "unknown" && submission.sourceId) {
    return {
      sourceId: submission.sourceId,
      updateBase64: encode(Y.encodeStateAsUpdate(captured.doc)),
      optionsUpdateBase64: encode(Y.encodeStateAsUpdate(captured.optionsDoc)),
    };
  }
}

export function restoreDirectSubmission(
  composer: ThreadDraft,
  saved: OfflineDraftSnapshot,
) {
  const review = saved.directReview;
  if (!review || composer.localCaptureUnderReview) return;
  composer.holdUncertainLocalCapture({
    doc: replica(decode(review.updateBase64)),
    optionsDoc: optionsReplica(decode(review.optionsUpdateBase64)),
    localDocument: composer.doc,
  });
  composer.submission = {
    kind: "unknown",
    action: "send",
    sourceId: review.sourceId,
    message: directOutcomeMessage,
  };
  Y.applyUpdate(composer.doc, decode(saved.updateBase64), "restore");
  Y.applyUpdate(
    composer.optionsDoc,
    decode(saved.optionsUpdateBase64),
    "restore",
  );
  composer.notify();
}

export function saveOfflineDraft(
  scope: string | undefined,
  draft: OfflineDraftSnapshot,
  entryKey?: string,
): boolean {
  if (!scope) return false;
  const prefix = offlinePrefix(scope);
  try {
    sessionStorage.setItem(`${prefix}${draft.draftId}`, JSON.stringify(draft));
    if (entryKey)
      sessionStorage.setItem(`${prefix}entry.${entryKey}`, draft.draftId);
    return true;
  } catch {
    return false;
  }
}

export function clearOfflineDraft(
  scope: string | undefined,
  draftId: string,
): void {
  if (!scope) return;
  const prefix = offlinePrefix(scope);
  try {
    const key = `${prefix}${draftId}`;
    if (sessionStorage.getItem(key) === null) return;
    sessionStorage.removeItem(key);
    for (let i = sessionStorage.length - 1; i >= 0; i--) {
      const entry = sessionStorage.key(i);
      if (
        entry?.startsWith(`${prefix}entry.`) &&
        sessionStorage.getItem(entry) === draftId
      )
        sessionStorage.removeItem(entry);
    }
  } catch {
    /* Storage may be unavailable. */
  }
}

export function readOfflineDraft(
  scope: string | undefined,
  draftId: string,
): OfflineDraftSnapshot | null {
  if (!scope) return null;
  const prefix = offlinePrefix(scope);
  try {
    const raw = sessionStorage.getItem(`${prefix}${draftId}`);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (
      parsed?.draftId !== draftId ||
      !parsed.defaults ||
      typeof parsed.defaults !== "object" ||
      typeof parsed.updateBase64 !== "string" ||
      typeof parsed.optionsUpdateBase64 !== "string"
    )
      return null;
    return parsed as OfflineDraftSnapshot;
  } catch {
    return null;
  }
}

export function offlineDrafts(scope: string): OfflineDraftSnapshot[] {
  const prefix = offlinePrefix(scope);
  try {
    const drafts: OfflineDraftSnapshot[] = [];
    for (let i = 0; i < sessionStorage.length; i++) {
      const key = sessionStorage.key(i);
      if (!key?.startsWith(`${prefix}draft_`)) continue;
      const draft = readOfflineDraft(scope, key.slice(prefix.length));
      if (draft) drafts.push(draft);
    }
    return drafts;
  } catch {
    return [];
  }
}

export function restoreOfflineDraft(
  scope: string | undefined,
  draftId: string,
  composers: Map<string, ThreadDraft>,
) {
  const saved = readOfflineDraft(scope, draftId);
  if (!saved || composers.has(draftId)) return saved;
  const composer = new ThreadDraft();
  try {
    if (saved.directReview) restoreDirectSubmission(composer, saved);
    else {
      Y.applyUpdate(composer.doc, decode(saved.updateBase64), "restore");
      Y.applyUpdate(
        composer.optionsDoc,
        decode(saved.optionsUpdateBase64),
        "restore",
      );
    }
    composers.set(draftId, composer);
    return saved;
  } catch {
    composer.undo.destroy();
    composer.doc.destroy();
    composer.optionsDoc.destroy();
    clearOfflineDraft(scope, draftId);
    return null;
  }
}

export function offlineDraftForEntry(
  scope: string | undefined,
  entryKey: string,
): string | undefined {
  if (!scope) return;
  const prefix = offlinePrefix(scope);
  try {
    const id = sessionStorage.getItem(`${prefix}entry.${entryKey}`);
    return id && readOfflineDraft(scope, id) ? id : undefined;
  } catch {
    return undefined;
  }
}

export type ActiveNewDraft = {
  draftId: string;
  materialized: boolean;
  savedOffline: boolean;
  composer: ThreadDraft;
};

/** Tab-local registry of active pre-Thread drafts for unload protection and session continuity. */
export class NewDraftStore {
  private active = new Map<string, ActiveNewDraft>();
  private editing = new Set<string>();
  private listeners = new Set<() => void>();

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private notify() {
    for (const listener of this.listeners) listener();
  }

  register(entry: ActiveNewDraft) {
    this.active.set(entry.draftId, entry);
    this.notify();
  }

  unregister(draftId: string) {
    if (this.active.delete(draftId)) this.notify();
  }

  get(draftId: string): ActiveNewDraft | undefined {
    return this.active.get(draftId);
  }

  attach(draftId: string) {
    this.editing.add(draftId);
    return () => {
      this.editing.delete(draftId);
    };
  }

  isEditing(draftId: string) {
    return this.editing.has(draftId);
  }

  /** Whether this composer is backed by per-tab offline sessionStorage (only while unmaterialized). */
  isSavedLocally(composer: ThreadDraft): boolean {
    for (const entry of this.active.values()) {
      if (entry.composer === composer) {
        return entry.savedOffline;
      }
    }
    return false;
  }

  composers(): ThreadDraft[] {
    return [...this.active.values()].map((entry) => entry.composer);
  }

  dispose() {
    this.active.clear();
  }
}
