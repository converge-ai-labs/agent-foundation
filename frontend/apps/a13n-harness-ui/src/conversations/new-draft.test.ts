// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as Y from "yjs";
import { decode, encode, replica, ThreadDraft, values } from "./draft";
import {
  clearLegacyDraftStorage,
  clearOfflineDraft,
  directSubmissionReview,
  migrateLegacyModel,
  newDraftId,
  NewDraftStore,
  offlineDraftForEntry,
  readLegacyDraftSlot,
  readOfflineDraft,
  restoreDirectSubmission,
  saveOfflineDraft,
} from "./new-draft";

const legacyKey = "a13n-harness-ui.new-draft";
const scope = "instance-one";
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});
afterEach(() => vi.restoreAllMocks());

function update(text: string, attachment = false) {
  const doc = new Y.Doc();
  doc.getText("text").insert(0, text);
  if (attachment)
    doc.getMap("attachments").set("old-selection", "attachment-one");
  const data = encode(Y.encodeStateAsUpdate(doc));
  doc.destroy();
  return data;
}

it("retains separate drafts by tab-history entry and clears only the requested fallback", () => {
  const first = {
    draftId: newDraftId(),
    defaults: { project_id: "first" },
    coordinator: true,
    updateBase64: update("One"),
    optionsUpdateBase64: update(""),
  };
  const second = {
    ...first,
    draftId: newDraftId(),
    defaults: { project_id: "second" },
    updateBase64: update("Two"),
  };
  expect(saveOfflineDraft(scope, first, "entry-one")).toBe(true);
  expect(saveOfflineDraft(scope, second, "entry-two")).toBe(true);
  expect(offlineDraftForEntry(scope, "entry-one")).toBe(first.draftId);
  expect(offlineDraftForEntry(scope, "entry-two")).toBe(second.draftId);
  expect(readOfflineDraft(scope, second.draftId)).toEqual(second);
  expect(localStorage.length).toBe(0);
  expect(offlineDraftForEntry("instance-two", "entry-one")).toBeUndefined();
  expect(readOfflineDraft("instance-two", first.draftId)).toBeNull();
  expect(saveOfflineDraft("instance-two", second, "entry-one")).toBe(true);
  clearOfflineDraft(scope, first.draftId);
  expect(offlineDraftForEntry("instance-two", "entry-one")).toBe(
    second.draftId,
  );
  expect(offlineDraftForEntry(scope, "entry-one")).toBeUndefined();
  expect(readOfflineDraft(scope, second.draftId)).toEqual(second);
});

it("warns on unload for failed offline writes and attachment bytes that were never uploaded", () => {
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("Full");
  });
  const composer = new ThreadDraft();
  const draftId = newDraftId();
  const store = new NewDraftStore();
  composer.doc.getText("text").insert(0, "Local text");
  const savedOffline = saveOfflineDraft(scope, {
    draftId,
    defaults: {},
    coordinator: false,
    updateBase64: update("Local text"),
    optionsUpdateBase64: update(""),
  });
  expect(savedOffline).toBe(false);
  store.register({ draftId, composer, materialized: false, savedOffline });
  expect(composer.hasUnrecoverableInput(store.isSavedLocally(composer))).toBe(
    true,
  );
  store.register({
    draftId,
    composer,
    materialized: false,
    savedOffline: true,
  });
  expect(composer.hasUnrecoverableInput(store.isSavedLocally(composer))).toBe(
    false,
  );
  const key = `inline-${crypto.randomUUID()}`;
  composer.doc.getMap("attachments").set(key, "pending");
  composer.doc.getText("text").insert(0, `\ufffc${key}\ufffc`);
  composer.uploads.set(key, {
    file: new File(["file"], "file.txt"),
    status: "staged",
  });
  expect(composer.hasUnrecoverableInput(store.isSavedLocally(composer))).toBe(
    true,
  );
  composer.doc.destroy();
  composer.optionsDoc.destroy();
});

it("imports one nonempty legacy slot by deterministic identity without reviving its attachment handles", () => {
  const hex = "b".repeat(32);
  localStorage.setItem(
    legacyKey,
    JSON.stringify({
      version: 1,
      threadId: `thread-${hex}`,
      defaults: { project_id: "first" },
      coordinator: true,
      update: update("Saved text", true),
    }),
  );
  const slot = readLegacyDraftSlot();
  if (slot?.kind !== "importable") throw new Error("Expected importable slot");
  const first = slot.draft;
  expect(first.draftId).toBe(`draft_${hex}`);
  expect(first.defaults).toEqual({ project_id: "first" });
  expect(first.coordinator).toBe(true);
  const doc = replica(decode(first.updateBase64));
  expect(values(doc)).toEqual({ prompt: "Saved text", attachment_ids: [] });
  expect([...doc.getMap("attachments").values()]).toEqual(["failed"]);
  doc.destroy();
  clearLegacyDraftStorage(slot.raw);
  expect(readLegacyDraftSlot()).toBeNull();
});

it.each([
  [{ update: update(" \n ") }, "empty_or_invalid"],
  [{ update: update("Created"), created: true }, "needs_reconcile"],
  [{ update: update("Uncertain"), submission: "unknown" }, "needs_reconcile"],
  [{ update: "invalid", attempted: true }, "needs_reconcile"],
  [{ update: "invalid" }, "empty_or_invalid"],
] as const)("classifies legacy input %j as %s", (slot, kind) => {
  localStorage.setItem(
    legacyKey,
    JSON.stringify({
      version: 1,
      threadId: `thread_${"b".repeat(32)}`,
      ...slot,
    }),
  );
  expect(readLegacyDraftSlot()?.kind).toBe(kind);
});

it("applies legacy controls only when the Agent and effective Model match", () => {
  const legacy = {
    agent: "agent-old",
    effective_model: "model-original",
    fast: false,
    reasoning_mode: "pro",
  } as const;
  expect(
    migrateLegacyModel(
      legacy,
      {},
      { agent_id: "agent-changed", model_id: "model-original" },
    ),
  ).toEqual({});
  expect(
    migrateLegacyModel(
      legacy,
      {},
      { agent_id: "agent-old", model_id: "model-changed" },
    ),
  ).toEqual({});
  expect(
    migrateLegacyModel(
      legacy,
      {},
      { agent_id: "agent-old", model_id: "model-original" },
    ),
  ).toEqual({ model_controls: { fast: false, reasoning_mode: "pro" } });
});

it.each([true, false])(
  "retains and restores an uncertain local submission capture (accepted: %s)",
  (accepted) => {
    const source = new ThreadDraft();
    const draftId = newDraftId();
    const text = source.doc.getText("text");
    text.insert(0, "Original prompt");
    source.mode = "goal";
    source.holdUncertainLocalCapture(source.captureLocal());
    source.submission = {
      kind: "unknown",
      action: "send",
      sourceId: "input-one",
      message: "Unknown",
    };
    text.insert(text.length, " later edit");
    expect(
      saveOfflineDraft(scope, {
        draftId,
        defaults: {},
        coordinator: false,
        createAttempt: "thread",
        updateBase64: encode(Y.encodeStateAsUpdate(source.doc)),
        optionsUpdateBase64: encode(Y.encodeStateAsUpdate(source.optionsDoc)),
        directReview: directSubmissionReview(source),
      }),
    ).toBe(true);
    const restored = new ThreadDraft();
    restoreDirectSubmission(restored, readOfflineDraft(scope, draftId)!);
    restored.confirmSubmission(new Set(["unrelated-source"]));
    expect(restored.submission.kind).toBe("unknown");
    expect(values(restored.doc).prompt).toBe("Original prompt later edit");
    if (accepted) restored.confirmSubmission(new Set(["input-one"]));
    else restored.allowNewSubmission();
    expect(restored.submission.kind).toBe("idle");
    expect(values(restored.doc).prompt).toBe(
      accepted ? " later edit" : "Original prompt later edit",
    );
    expect(restored.mode).toBe(accepted ? "normal" : "goal");
    expect(directSubmissionReview(restored)).toBeUndefined();
    source.allowNewSubmission();
    source.doc.destroy();
    source.optionsDoc.destroy();
    restored.doc.destroy();
    restored.optionsDoc.destroy();
  },
);
