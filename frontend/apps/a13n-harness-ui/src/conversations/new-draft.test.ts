import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as Y from "yjs";
import { encode, ThreadDraft, values } from "./draft";
import { migrateLegacyModel, NewDraftStore } from "./new-draft";

const stores: NewDraftStore[] = [];
const composers = new Map<string, ThreadDraft>();
function store() {
  const next = new NewDraftStore();
  stores.push(next);
  return next;
}
class DraftStorage {
  private entries = new Map<string, string>();
  get length() {
    return this.entries.size;
  }
  getItem(key: string) {
    return this.entries.get(key) ?? null;
  }
  setItem(key: string, value: string) {
    this.entries.set(key, value);
  }
  removeItem(key: string) {
    this.entries.delete(key);
  }
}
beforeEach(() => vi.stubGlobal("localStorage", new DraftStorage()));
afterEach(() => {
  for (const item of stores.splice(0)) item.dispose();
  for (const composer of composers.values()) {
    composer.undo.destroy();
    composer.doc.destroy();
  }
  composers.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("persists only one slot and registers its recovered composer before saved Thread routes mount", () => {
  const original = store().get(composers);
  original.defaults = {
    project_id: "project-one",
    agent_id: "writer",
    environment_profile_id: "local",
    default_model_id: "chosen-model",
    model_controls: { fast: false },
  };
  original.composer.doc.getText("text").insert(0, "Keep this");
  original.composer.draftId = "shared-incarnation";
  original.composer.mode = "goal";
  original.created = true;
  original.attempted = true;
  original.composer.submission = { kind: "pending", action: "send" };
  original.composer.notify();
  const recovered = store().get(composers);
  expect(localStorage.length).toBe(1);
  expect(recovered.threadId).toBe(original.threadId);
  expect(recovered.defaults).toEqual(original.defaults);
  expect(composers.get(original.threadId)).toBe(recovered.composer);
  expect(recovered.composer.submission.kind).toBe("unknown");
  expect(recovered.composer.draftId).toBe("shared-incarnation");
  expect(recovered.composer.mode).toBe("goal");
  expect(values(recovered.composer.doc).prompt).toBe("Keep this");
  // Restoring the same Yjs identities must not duplicate text on reconnect.
  Y.applyUpdate(
    recovered.composer.doc,
    Y.encodeStateAsUpdate(original.composer.doc),
  );
  expect(values(recovered.composer.doc).prompt).toBe("Keep this");
});

it("clears an accepted slot even after leaving New and never lets the old composer overwrite its replacement", () => {
  const owner = store();
  const first = owner.get(composers);
  first.composer.doc.getText("text").insert(0, "First");
  first.composer.submission = {
    kind: "accepted",
    receipt: "receipt-one",
  };
  first.composer.notify();
  expect(localStorage.getItem("a13n-harness-ui.new-draft")).toBeNull();
  const second = owner.get(composers);
  expect(second.threadId).not.toBe(first.threadId);
  expect(second.composer.mode).toBe("normal");
  second.composer.doc.getText("text").insert(0, "Second");
  first.composer.doc.getText("text").insert(0, "Old edits");
  expect(values(store().get(composers).composer.doc).prompt).toBe("Second");
});

it.each([
  "{broken",
  "null",
  '{"version":99}',
  '{"version":1,"threadId":"invalid"}',
])("ignores malformed browser storage: %s", (raw) => {
  localStorage.setItem("a13n-harness-ui.new-draft", raw);
  const draft = store().get(composers);
  expect(draft.threadId).toMatch(/^thread_[0-9a-f]{32}$/);
  expect(values(draft.composer.doc).prompt).toBe("");
  draft.composer.doc.getText("text").insert(0, "New text");
  expect(values(store().get(composers).composer.doc).prompt).toBe("New text");
});

it("keeps composition usable and discloses failed persistence", () => {
  vi.spyOn(DraftStorage.prototype, "setItem").mockImplementation(() => {
    throw new DOMException("Quota exceeded", "QuotaExceededError");
  });
  const owner = store();
  const draft = owner.get(composers);
  draft.composer.doc.getText("text").insert(0, "Keep this tab");
  expect(owner.error).toContain("Keep this tab open");
  expect(
    draft.composer.hasUnrecoverableInput(owner.isSavedLocally(draft.composer)),
  ).toBe(true);
  expect(values(owner.get(composers).composer.doc).prompt).toBe(
    "Keep this tab",
  );
  vi.restoreAllMocks();
  draft.save();
  expect(owner.error).toBe("");
  expect(
    draft.composer.hasUnrecoverableInput(owner.isSavedLocally(draft.composer)),
  ).toBe(false);
  expect(values(store().get(composers).composer.doc).prompt).toBe(
    "Keep this tab",
  );
  const key = draft.composer.addAttachment("pending");
  draft.composer.uploads.set(key, {
    file: new File(["data"], "local.txt"),
    status: "staged",
  });
  expect(
    draft.composer.hasUnrecoverableInput(owner.isSavedLocally(draft.composer)),
  ).toBe(true);
  draft.composer.removeAttachment(key);
  expect(
    draft.composer.hasUnrecoverableInput(owner.isSavedLocally(draft.composer)),
  ).toBe(false);
});

it("does not reuse a completed Thread when storage cleanup is unavailable", () => {
  const owner = store();
  const first = owner.get(composers);
  first.composer.doc.getText("text").insert(0, "First");
  vi.spyOn(DraftStorage.prototype, "removeItem").mockImplementation(() => {
    throw new Error("Storage unavailable");
  });
  first.composer.submission = {
    kind: "accepted",
    receipt: "receipt-one",
  };
  first.composer.notify();
  expect(owner.get(composers).threadId).not.toBe(first.threadId);
});

it("detaches an archived failed Thread without losing text or reusing its attachment handles", () => {
  const owner = store();
  const old = owner.get(composers);
  old.created = true;
  old.attempted = true;
  old.composer.doc.getText("text").insert(0, "Keep this");
  const attachment = old.composer.addAttachment("attachment-one");
  old.composer.submission = { kind: "rejected", message: "Admission rejected" };
  const next = owner.detachArchived(old.threadId, composers)!;
  expect(composers.has(old.threadId)).toBe(false);
  expect(composers.get(next.threadId)).toBe(next.composer);
  expect(
    next.composer.hasUnrecoverableInput(owner.isSavedLocally(next.composer)),
  ).toBe(false);
  expect(next.threadId).not.toBe(old.threadId);
  expect(next.created).toBe(false);
  expect(next.attempted).toBe(false);
  expect(next.composer.submission.kind).toBe("idle");
  expect(values(next.composer.doc).prompt).toBe("Keep this");
  expect(next.composer.doc.getMap("attachments").get(attachment)).toBe(
    "failed",
  );
  expect(old.composer.doc.getMap("attachments").get(attachment)).toBe(
    "attachment-one",
  );
  expect(store().get(composers).threadId).toBe(next.threadId);
});

it("does not treat archiving as acknowledgement of an unknown submission", () => {
  const owner = store();
  const old = owner.get(composers);
  old.composer.submission = { kind: "pending", action: "send" };
  owner.detachArchived("another-thread", composers);
  expect(owner.current).toBe(old);
  owner.detachArchived(old.threadId, composers);
  expect(owner.current!.composer.submission.kind).toBe("unknown");
  expect(
    owner.current!.composer.hasUnrecoverableInput(
      owner.isSavedLocally(owner.current!.composer),
    ),
  ).toBe(false);
});

it("restores old Thread identities and trailing attachments without replaying an unknown send", () => {
  const doc = new Y.Doc();
  doc.getText("text").insert(0, "Saved text");
  doc.getMap("attachments").set("old-selection", "attachment-saved");
  const id = `thread-${"b".repeat(32)}`;
  localStorage.setItem(
    "a13n-harness-ui.new-draft",
    JSON.stringify({
      version: 1,
      threadId: id,
      defaults: { project_id: null },
      created: true,
      attempted: true,
      submission: "pending",
      update: encode(Y.encodeStateAsUpdate(doc)),
    }),
  );
  const draft = store().get(composers);
  expect(draft.threadId).toBe(id);
  expect(draft.composer.submission.kind).toBe("unknown");
  expect(values(draft.composer.doc)).toEqual({
    prompt: "Saved text",
    attachment_ids: ["attachment-saved"],
  });
  const keys = [...draft.composer.doc.getMap("attachments").keys()];
  expect(keys).toHaveLength(1);
  expect(keys[0]).toMatch(/^inline-/);
  expect(draft.composer.doc.getText("text").toString()).toContain(
    `\ufffc${keys[0]}\ufffc`,
  );
  draft.save();
  const restored = store().get(composers);
  expect(restored.threadId).toBe(id);
  expect(restored.composer.submission.kind).toBe("unknown");
  expect([...restored.composer.doc.getMap("attachments").keys()]).toEqual(keys);
  doc.destroy();
});

it("discards a deleted Thread without reviving it from late composer edits", () => {
  const owner = store();
  const deleted = owner.get(composers);
  deleted.created = true;
  deleted.composer.doc.getText("text").insert(0, "Discard me");
  owner.discardDeleted("another-thread");
  expect(owner.get(composers)).toBe(deleted);
  owner.discardDeleted(deleted.threadId);
  deleted.composer.doc.getText("text").insert(0, "Late edit");
  expect(localStorage.getItem("a13n-harness-ui.new-draft")).toBeNull();
  const replacement = owner.get(composers);
  expect(replacement.threadId).not.toBe(deleted.threadId);
  expect(values(replacement.composer.doc).prompt).toBe("");
});

it("restores scoped v1 controls without applying them until the Agent and effective Model match", () => {
  const initial = store().get(composers);
  const model = {
    agent: "agent-old",
    effective_model: "model-original",
    fast: false,
    reasoning_mode: "pro",
  };
  initial.composer.optionsDoc.getMap("options").set("model", model);
  initial.composer.doc.getText("text").insert(0, "Keep the prompt");
  initial.save();
  const recovered = store().get(composers);
  expect(recovered.defaults.model_controls).toBeUndefined();
  expect(recovered.legacyModel).toEqual(model);
  expect(values(recovered.composer.doc).prompt).toBe("Keep the prompt");
  const legacy = recovered.legacyModel!;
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
  ).toEqual({
    model_controls: { fast: false, reasoning_mode: "pro" },
  });
});
