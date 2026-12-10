import * as Y from "yjs";
import type { Schema } from "../transport/client";
import { decode, encode, ThreadDraft } from "./draft";
import { attachmentToken } from "./inline-attachments";

const STORAGE_KEY = "a13n-harness-ui.new-draft";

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

export type NewDraft = {
  threadId: string;
  defaults: Schema<"NewThreadDefaults">;
  legacyModel?: LegacyModel;
  coordinatorThreadId?: string;
  retainedCoordinatorDefault?: boolean;
  acp?: { key: string; selection: Schema<"AcpOptionSelection"> };
  created: boolean;
  attempted: boolean;
  pending?: Promise<void>;
  composer: ThreadDraft;
  save: () => void;
};

function restore(): Omit<NewDraft, "save"> | undefined {
  const raw = localStorage.getItem(STORAGE_KEY);
  if (!raw) return;
  const saved = JSON.parse(raw);
  if (
    saved?.version !== 1 ||
    typeof saved.threadId !== "string" ||
    !/^thread[-_][0-9a-f]{32}$/.test(saved.threadId) ||
    typeof saved.update !== "string" ||
    typeof saved.created !== "boolean" ||
    typeof saved.attempted !== "boolean" ||
    !saved.defaults ||
    typeof saved.defaults !== "object"
  )
    return;
  const defaults: Schema<"NewThreadDefaults"> = {};
  for (const key of [
    "project_id",
    "agent_id",
    "default_model_id",
    "default_environment",
    "environment_profile_id",
  ] as const) {
    const value = saved.defaults[key];
    if (value !== undefined && value !== null && typeof value !== "string")
      return;
    if (value !== undefined) defaults[key] = value;
  }
  for (const name of [
    "local_roots",
    "harness_plugin_ids",
    "environment_run_extension_ids",
    "mcp_server_ids",
  ] as const) {
    const value = saved.defaults[name];
    if (
      value === null ||
      (Array.isArray(value) && value.every((item) => typeof item === "string"))
    )
      defaults[name] = value;
  }
  if (
    saved.defaults.environment_bindings === null ||
    Array.isArray(saved.defaults.environment_bindings)
  )
    defaults.environment_bindings = saved.defaults.environment_bindings;
  if (
    saved.defaults.model_controls &&
    typeof saved.defaults.model_controls === "object" &&
    !Array.isArray(saved.defaults.model_controls)
  )
    defaults.model_controls = saved.defaults.model_controls;
  if (
    saved.coordinatorThreadId !== undefined &&
    typeof saved.coordinatorThreadId !== "string"
  )
    return;
  const composer = new ThreadDraft();
  try {
    Y.applyUpdate(composer.doc, decode(saved.update));
    if (typeof saved.optionsUpdate === "string")
      Y.applyUpdate(composer.optionsDoc, decode(saved.optionsUpdate));
    // Historical browser drafts stored trailing attachments without positions.
    // Convert once at restoration; current editing and Send use inline tokens.
    composer.doc.transact(() => {
      const registry = composer.doc.getMap<string>("attachments");
      const text = composer.doc.getText("text");
      for (const oldKey of [...registry.keys()]
        .filter((key) => !key.startsWith("inline-"))
        .sort()) {
        const key = `inline-${crypto.randomUUID()}`;
        registry.set(key, registry.get(oldKey)!);
        text.insert(text.length, attachmentToken(key));
        registry.delete(oldKey);
      }
    });
    composer.undo.clear();
  } catch (error) {
    composer.undo.destroy();
    composer.doc.destroy();
    composer.optionsDoc.destroy();
    throw error;
  }
  if (!saved.optionsUpdate && saved.mode === "goal") composer.mode = "goal";
  if (saved.coordinatorThreadId) composer.coordinator = false;
  else if (typeof saved.coordinator === "boolean")
    composer.coordinator = saved.coordinator;
  let legacyModel: LegacyModel | undefined;
  if (
    !saved.attempted &&
    !saved.created &&
    !["pending", "unknown"].includes(saved.submission)
  ) {
    // The browser-local v1 draft has no server head until its first creation.
    // Import only its creation choices; retained submitted defaults stay exact.
    const legacy = composer.optionsDoc.getMap("options");
    const oldEnvironment = (legacy.get("environment") ?? saved.environment) as
      Schema<"EnvironmentSelectionPatch"> | undefined;
    if (oldEnvironment && typeof oldEnvironment === "object") {
      for (const key of [
        "local_roots",
        "environment_bindings",
        "environment_profile_id",
        "default_environment",
      ] as const) {
        if (!(key in defaults) && key in oldEnvironment)
          Object.assign(defaults, { [key]: oldEnvironment[key] });
      }
    }
    const rawModel = saved.legacyModel ?? legacy.get("model");
    const oldModel: LegacyModel =
      rawModel && typeof rawModel === "object" && !Array.isArray(rawModel)
        ? rawModel
        : {};
    const modelId = oldModel.model_id ?? saved.modelId;
    const choice = {
      ...oldModel,
      model_id: typeof modelId === "string" ? modelId : undefined,
    };
    if (choice.agent || choice.effective_model) {
      // A scoped v1 option is only meaningful once the current defaults resolve.
      legacyModel = choice;
      if (
        defaults.agent_id &&
        choice.agent &&
        defaults.agent_id !== choice.agent
      )
        legacyModel = undefined;
    } else {
      Object.assign(defaults, migrateLegacyModel(choice, defaults));
    }
    legacy.delete("environment");
    legacy.delete("model");
  }
  if (typeof saved.draftId === "string") composer.draftId = saved.draftId;
  // A reload is not an acknowledgement. Never turn an interrupted Send into
  // an idle composer that can silently replay the same input.
  if (saved.submission === "pending" || saved.submission === "unknown")
    composer.submission = {
      kind: "unknown",
      action: "send",
      ...(typeof saved.sourceId === "string"
        ? { sourceId: saved.sourceId }
        : {}),
      message:
        "Your message may already be sent. Open the chat and check before sending again.",
    };
  return {
    threadId: saved.threadId,
    defaults,
    legacyModel,
    coordinatorThreadId: saved.coordinatorThreadId || undefined,
    retainedCoordinatorDefault: saved.coordinatorByDefault === true,
    acp:
      typeof saved.acp?.key === "string" &&
      typeof saved.acp?.selection?.scope === "string" &&
      saved.acp.selection.values &&
      typeof saved.acp.selection.values === "object" &&
      Object.values(saved.acp.selection.values).every(
        (value) => typeof value === "string" || typeof value === "boolean",
      ) &&
      (saved.acp.selection.labels === undefined ||
        (saved.acp.selection.labels &&
          typeof saved.acp.selection.labels === "object" &&
          !Array.isArray(saved.acp.selection.labels) &&
          Object.values(saved.acp.selection.labels).every(
            (value) => typeof value === "string",
          ))) &&
      (saved.acp.selection.roles === undefined ||
        (saved.acp.selection.roles &&
          typeof saved.acp.selection.roles === "object" &&
          !Array.isArray(saved.acp.selection.roles) &&
          Object.entries(saved.acp.selection.roles).every(
            ([role, value]) =>
              (role === "model" || role === "thinking") &&
              typeof value === "string",
          )))
        ? saved.acp
        : undefined,
    created: saved.created,
    attempted: saved.attempted,
    composer,
  };
}

// One browser-local slot, independent of routes and Project selection. Existing
// Thread composers remain in their ordinary in-tab registry after handoff.
export class NewDraftStore {
  current: NewDraft | undefined;
  error = "";
  private unsubscribe: (() => void) | undefined;
  private listeners = new Set<() => void>();
  private restored = false;
  private archiveHandoff = 0;
  private coordinatorByDefault = false;

  getArchiveHandoff = () => this.archiveHandoff;

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private notify() {
    for (const listener of this.listeners) listener();
  }

  get(
    composers: Map<string, ThreadDraft>,
    coordinatorByDefault = false,
  ): NewDraft {
    this.coordinatorByDefault = coordinatorByDefault;
    if (!this.current) {
      let retained: Omit<NewDraft, "save"> | undefined;
      if (!this.restored) {
        this.restored = true;
        try {
          retained = restore();
        } catch {
          // Malformed or unavailable storage must not prevent local composition.
        }
      }
      this.retain(
        retained ?? {
          threadId: `thread_${crypto.randomUUID().replaceAll("-", "")}`,
          defaults: { project_id: null },
          created: false,
          attempted: false,
          composer: new ThreadDraft(),
        },
      );
    }
    const draft = this.current!;
    composers.set(draft.threadId, draft.composer);
    return draft;
  }

  isSavedLocally(composer: ThreadDraft) {
    return this.current?.composer === composer && !this.error;
  }

  private retain(value: Omit<NewDraft, "save">) {
    this.unsubscribe?.();
    const draft: NewDraft = { ...value, save: () => this.save(draft) };
    this.current = draft;
    this.unsubscribe = draft.composer.subscribe(draft.save);
    return draft;
  }

  discardDeleted(threadId: string) {
    if (
      this.current?.coordinatorThreadId === threadId &&
      !this.current.created &&
      !this.current.attempted &&
      !this.current.pending
    ) {
      this.current.coordinatorThreadId = undefined;
      this.current.save();
      this.notify();
      return;
    }
    if (this.current?.threadId !== threadId) return;
    this.dispose();
    this.current = undefined;
    try {
      localStorage.removeItem(STORAGE_KEY);
    } catch {
      this.error = "Couldn't remove the saved draft from this browser.";
    }
  }

  detachArchived(threadId: string, composers: Map<string, ThreadDraft>) {
    const old = this.current;
    if (!old || old.threadId !== threadId) return;
    const composer = new ThreadDraft();
    Y.applyUpdate(composer.doc, Y.encodeStateAsUpdate(old.composer.doc));
    Y.applyUpdate(
      composer.optionsDoc,
      Y.encodeStateAsUpdate(old.composer.optionsDoc),
    );
    composer.coordinator = old.composer.coordinator;
    // A new Thread cannot use the archived Thread's uploaded handles. Keep
    // visible markers for reattachment, and stage any still-local file bytes.
    for (const key of composer.doc.getMap<string>("attachments").keys()) {
      composer.doc.getMap("attachments").set(key, "failed");
      const upload = old.composer.uploads.get(key);
      if (upload)
        composer.uploads.set(key, { file: upload.file, status: "staged" });
    }
    if (
      old.composer.submission.kind === "unknown" ||
      old.composer.submission.kind === "pending"
    )
      composer.submission = {
        kind: "unknown",
        action: "send",
        message:
          "Review the archived chat's outcome before sending this input again.",
      };
    const next = this.retain({
      threadId: `thread_${crypto.randomUUID().replaceAll("-", "")}`,
      defaults: { ...old.defaults },
      coordinatorThreadId: old.coordinatorThreadId,
      retainedCoordinatorDefault: old.retainedCoordinatorDefault,
      created: false,
      attempted: false,
      composer,
    });
    composers.delete(old.threadId);
    composers.set(next.threadId, composer);
    next.save();
    this.archiveHandoff++;
    this.notify();
    return next;
  }

  private save(draft: NewDraft) {
    if (this.current !== draft) return;
    const previousError = this.error;
    try {
      if (draft.composer.submission.kind === "accepted") {
        try {
          localStorage.removeItem(STORAGE_KEY);
        } finally {
          this.unsubscribe?.();
          this.unsubscribe = undefined;
          this.current = undefined;
        }
      } else {
        localStorage.setItem(
          STORAGE_KEY,
          JSON.stringify({
            version: 1,
            threadId: draft.threadId,
            defaults: draft.defaults,
            legacyModel: draft.legacyModel,
            coordinatorThreadId: draft.coordinatorThreadId,
            acp: draft.acp,
            created: draft.created,
            attempted: draft.attempted,
            update: encode(Y.encodeStateAsUpdate(draft.composer.doc)),
            draftId: draft.composer.draftId,
            optionsUpdate: encode(
              Y.encodeStateAsUpdate(draft.composer.optionsDoc),
            ),
            coordinator: draft.composer.coordinator,
            coordinatorByDefault:
              draft.retainedCoordinatorDefault ?? this.coordinatorByDefault,
            submission: draft.composer.submission.kind,
            sourceId:
              "sourceId" in draft.composer.submission
                ? draft.composer.submission.sourceId
                : undefined,
          }),
        );
      }
      this.error = "";
    } catch {
      this.error =
        "Couldn't save the draft. Keep this tab open to keep your input.";
    }
    if (this.error !== previousError) draft.composer.notify();
  }

  dispose() {
    this.unsubscribe?.();
    this.unsubscribe = undefined;
  }
}
