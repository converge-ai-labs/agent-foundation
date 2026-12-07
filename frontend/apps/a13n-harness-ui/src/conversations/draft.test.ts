import { mockPage } from "../../tests/page-events";
import { afterEach, expect, it, vi } from "vitest";
import { mockWebSocket } from "../../tests/fake-websocket";
import { createTransport } from "../transport/client";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});
import * as Y from "yjs";
import { covers, decode, encode, replica, ThreadDraft, values } from "./draft";
import { attachmentToken } from "./inline-attachments";

function frame(doc: Y.Doc, draft_id = "draft-one") {
  return {
    draft_id,
    participant_id: "participant-one",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(doc)),
  };
}
it("requires server coverage of deletions even when state vectors are unchanged", () => {
  const draft = new ThreadDraft();
  draft.doc.getText("text").insert(0, "hello");
  const server = replica(Y.encodeStateAsUpdate(draft.doc));
  draft.receive(frame(server));
  expect(draft.synchronized).toBe(true);
  draft.doc.getText("text").delete(0, 1);
  expect(Y.encodeStateVector(draft.doc)).toEqual(Y.encodeStateVector(server));
  expect(draft.synchronized).toBe(false);
  expect(() => draft.capture()).toThrow("Synchronize");
  Y.applyUpdate(server, Y.encodeStateAsUpdate(draft.doc));
  draft.receive(frame(server));
  expect(draft.synchronized).toBe(true);
});
for (const incomingFirst of [true, false])
  it(`clears captured identities, preserving concurrent text and replacement selections (${incomingFirst})`, () => {
    const draft = new ThreadDraft();
    draft.doc.getText("text").insert(0, "submitted");
    const selected = draft.addAttachment("file-old");
    draft.receive(frame(draft.doc));
    const capture = draft.capture();
    const peer = replica(Y.encodeStateAsUpdate(draft.doc));
    peer.getText("text").insert(0, "NEXT");
    peer.getMap("attachments").set(selected, "file-new");
    const extra = `inline-${crypto.randomUUID()}`;
    peer.getMap("attachments").set(extra, "file-extra");
    peer
      .getText("text")
      .insert(0, attachmentToken(extra) + attachmentToken(selected));
    if (incomingFirst) draft.receive(frame(peer));
    draft.clear(capture);
    if (!incomingFirst) draft.receive(frame(peer));
    expect(values(draft.doc)).toEqual({
      prompt: "NEXT",
      attachment_ids: ["file-extra", "file-new"],
    });
    expect(capture.input).toEqual({
      prompt: "submitted",
      attachment_ids: ["file-old"],
    });
  });
it("local undo never removes a remote participant's edit", () => {
  const draft = new ThreadDraft();
  draft.doc.getText("text").insert(0, "local");
  const peer = replica(Y.encodeStateAsUpdate(draft.doc));
  peer.getText("text").insert(0, "remote");
  draft.receive(frame(peer));
  draft.undo.undo();
  expect(values(draft.doc).prompt).toBe("remote");
});
it("requires explicit recovery after an incarnation change and never sends an old clear", () => {
  const draft = new ThreadDraft();
  draft.doc.getText("text").insert(0, "old text");
  draft.receive(frame(draft.doc));
  const capture = draft.capture();
  const replacement = replica();
  replacement.getText("text").insert(0, "new shared text ");
  draft.receive(frame(replacement, "draft-two"));
  expect(values(draft.doc).prompt).toBe("old text");
  expect(draft.synchronized).toBe(false);
  expect(draft.hasUnacknowledgedEdits).toBe(false);
  expect(draft.hasUnrecoverableInput(false)).toBe(true);
  expect(draft.hasUnrecoverableInput(true)).toBe(false);
  draft.joinReplacement(true);
  draft.clear(capture);
  expect(values(draft.doc).prompt).toBe("new shared text old text");
  expect(draft.synchronized).toBe(false);
});
it.each(["pending", "unknown"] as const)(
  "protects a %s submission independently of the synchronized input",
  (kind) => {
    const draft = new ThreadDraft();
    draft.receive(frame(draft.doc));
    draft.submission =
      kind === "pending"
        ? { kind, action: "send" }
        : { kind, action: "send", message: "Check the chat" };
    expect(draft.hasUnrecoverableInput(false)).toBe(true);
    expect(draft.hasUnrecoverableInput(true)).toBe(false);
    draft.submission = { kind: "rejected", message: "Rejected" };
    expect(draft.hasUnrecoverableInput(false)).toBe(false);
  },
);

it.each([true, false])(
  "rejoins a replaced room with restore=%s during upload",
  (restore) => {
    const draft = new ThreadDraft();
    draft.receive(frame(draft.doc));
    const key = draft.addAttachment("pending");
    draft.uploads.set(key, {
      file: new File(["data"], "local.txt"),
      status: "pending",
    });
    draft.receive(frame(replica(), "draft-two"));
    draft.joinReplacement(restore);
    expect(draft.uploads.get(key)?.status).toBe(restore ? "failed" : undefined);
    expect(draft.doc.getMap("attachments").get(key)).toBe(
      restore ? "failed" : undefined,
    );
    expect(draft.hasUnrecoverableInput(false)).toBe(restore);
  },
);

it("compares deletion coverage rather than visible text equality", () => {
  const a = replica(),
    b = replica();
  a.getText("text").insert(0, "same");
  b.getText("text").insert(0, "same");
  expect(covers(Y.snapshot(a), Y.snapshot(b))).toBe(false);
});

it("keeps upload completion out of native undo and submits authored attachment order", () => {
  const draft = new ThreadDraft();
  draft.doc.getText("text").insert(0, "before after");
  const key = draft.addAttachment("pending", 7);
  draft.receive(frame(draft.doc));
  expect(() => draft.capture()).toThrow("incomplete attachments");
  draft.doc.getMap("attachments").set(key, "attachment-image");
  draft.undo.undo();
  expect(values(draft.doc)).toEqual({
    prompt: "before after",
    attachment_ids: [],
  });
  draft.undo.redo();
  draft.receive(frame(draft.doc));
  const capture = draft.capture();
  expect(capture.parts).toEqual([
    "before ",
    { attachment_id: "attachment-image" },
    "after",
  ]);
  capture.doc.destroy();
});

it.each([true, false])(
  "clears captured inline identities, preserving concurrent attachments (%s)",
  (incomingFirst) => {
    const draft = new ThreadDraft();
    draft.doc.getText("text").insert(0, "submitted");
    draft.addAttachment("attachment-old", 3);
    draft.receive(frame(draft.doc));
    const captured = draft.capture();
    const peer = new ThreadDraft();
    Y.applyUpdate(peer.doc, Y.encodeStateAsUpdate(draft.doc));
    peer.addAttachment("attachment-new", 0);
    if (incomingFirst) draft.receive(frame(peer.doc));
    draft.clear(captured);
    if (!incomingFirst) draft.receive(frame(peer.doc));
    expect(values(draft.doc)).toEqual({
      prompt: "",
      attachment_ids: ["attachment-new"],
    });
    expect(captured.parts).toEqual([
      "sub",
      { attachment_id: "attachment-old" },
      "mitted",
    ]);
    captured.doc.destroy();
  },
);

it("counts only live tokens while retaining deleted registry entries for undo", () => {
  const draft = new ThreadDraft();
  for (let index = 0; index < 12; index++) {
    const key = draft.addAttachment(`attachment-${index}`);
    draft.removeAttachment(key);
  }
  expect(values(draft.doc).attachment_ids).toEqual([]);
  draft.undo.undo();
  expect(values(draft.doc).attachment_ids).toEqual(["attachment-11"]);
  for (let index = 0; index < 7; index++)
    draft.addAttachment(`attachment-new-${index}`);
  expect(() => draft.addAttachment("ninth")).toThrow("eight");
});

it.each([true, false])(
  "retains registry identity for an uncaptured pasted occurrence (%s)",
  (incomingFirst) => {
    const draft = new ThreadDraft();
    const key = draft.addAttachment("attachment-shared");
    draft.receive(frame(draft.doc));
    const captured = draft.capture();
    const peer = replica(Y.encodeStateAsUpdate(draft.doc));
    peer
      .getText("text")
      .insert(peer.getText("text").length, `\ufffc${key}\ufffc`);
    if (incomingFirst) draft.receive(frame(peer));
    draft.clear(captured);
    if (!incomingFirst) draft.receive(frame(peer));
    draft.receive(frame(draft.doc));
    const next = draft.capture();
    expect(next.parts).toEqual([{ attachment_id: "attachment-shared" }]);
    expect(values(draft.doc).attachment_ids).toEqual(["attachment-shared"]);
    captured.doc.destroy();
    next.doc.destroy();
    peer.destroy();
  },
);

it("does not decode repeated presence-only frames or acknowledge local edits with them", () => {
  const draft = new ThreadDraft();
  const server = replica();
  server.getText("text").insert(0, "shared");
  const accepted = frame(server);
  draft.receive(accepted);
  draft.doc.getText("text").insert(0, "local ");
  const decode = vi.spyOn(globalThis, "atob");
  draft.receive({
    ...accepted,
    participants: { peer: { name: "Peer", color: "#112233" } },
  });
  expect(decode).not.toHaveBeenCalled();
  expect(draft.participants.peer.name).toBe("Peer");
  expect(draft.synchronized).toBe(false);
  // Even byte-identical updates must initialize a replacement document.
  draft.receive({ ...accepted, draft_id: "draft-two" });
  draft.joinReplacement(false);
  expect(decode).toHaveBeenCalledTimes(1);
  expect(values(draft.doc).prompt).toBe("shared");
  expect(draft.synchronized).toBe(true);
});

it("publishes attachment registry and token in one update without changing undo", () => {
  const draft = new ThreadDraft();
  const updates = vi.fn();
  draft.doc.on("update", updates);
  draft.addAttachment("attachment-one");
  expect(updates).toHaveBeenCalledTimes(1);
  draft.undo.undo();
  expect(values(draft.doc).attachment_ids).toEqual([]);
  draft.undo.redo();
  expect(values(draft.doc).attachment_ids).toEqual(["attachment-one"]);
});

it.each([false, true])(
  "replays the latest pre-join presence and only sends uncovered edits (%s)",
  (offlineEdit) => {
    vi.useFakeTimers();
    vi.stubGlobal("window", { location: { origin: "http://localhost" } });
    const socket = mockWebSocket();
    const draft = new ThreadDraft();
    if (offlineEdit) draft.doc.getText("text").insert(0, "offline");
    const connection = draft.connect(
      createTransport("key", () => {}),
      "thread-one",
      () => {},
    );
    connection.presence({
      name: "Old",
      color: "#112233",
      anchor: "YQ==",
      head: "Yg==",
    });
    connection.presence({
      name: "Alice",
      color: "#112233",
      anchor: null,
      head: null,
    });
    const ws = socket();
    ws.open();
    ws.message({ kind: "draft", ...frame(replica()) });
    expect(ws.sent.filter((item) => item.kind === "sync")).toHaveLength(
      offlineEdit ? 1 : 0,
    );
    expect(ws.sent.filter((item) => item.kind === "presence")).toEqual([
      {
        kind: "presence",
        draft_id: "draft-one",
        presence: { name: "Alice", color: "#112233", anchor: null, head: null },
      },
    ]);
    connection.presence({
      name: "Alice",
      color: "#112233",
      anchor: "YQ==",
      head: "Yg==",
    });
    ws.close();
    vi.advanceTimersByTime(1000);
    socket().open();
    socket().message({ kind: "draft", ...frame(replica()) });
    expect(
      socket().sent.find((item) => item.kind === "presence")?.presence,
    ).toEqual({ name: "Alice", color: "#112233", anchor: null, head: null });
    connection.close();
  },
);

it("does not revive an expired pre-join selection", () => {
  vi.useFakeTimers();
  vi.stubGlobal("window", { location: { origin: "http://localhost" } });
  const socket = mockWebSocket();
  const draft = new ThreadDraft();
  const connection = draft.connect(
    createTransport("key", () => {}),
    "thread-one",
    () => {},
  );
  connection.presence({
    name: "Alice",
    color: "#112233",
    anchor: "YQ==",
    head: "Yg==",
  });
  vi.advanceTimersByTime(30000);
  socket().open();
  socket().message({ kind: "draft", ...frame(replica()) });
  expect(
    socket().sent.find((item) => item.kind === "presence")?.presence,
  ).toEqual({ name: "Alice", color: "#112233", anchor: null, head: null });
  connection.close();
});

it("coalesces edits behind one acknowledged snapshot, including deletions", () => {
  vi.stubGlobal("window", { location: { origin: "http://localhost" } });
  const socket = mockWebSocket();
  const draft = new ThreadDraft();
  const server = replica();
  server.getText("text").insert(0, "initial");
  const connection = draft.connect(
    createTransport("key", () => {}),
    "thread-one",
    () => {},
  );
  const ws = socket();
  ws.open();
  const receive = () => ws.message({ kind: "draft", ...frame(server) });
  const updates = () => ws.sent.filter((item) => item.kind === "sync");
  receive();
  draft.doc.getText("text").delete(0, 1);
  const deletion = Y.encodeStateAsUpdate(draft.doc);
  for (let i = 0; i < 100; i++) draft.doc.getText("text").insert(0, "a");
  expect(updates()).toHaveLength(1);
  expect(draft.synchronized).toBe(false);
  // Neither unchanged presence frames nor a peer edit cover our deletion.
  receive();
  server.getText("text").insert(0, "peer");
  receive();
  expect(updates()).toHaveLength(1);
  Y.applyUpdate(server, deletion);
  receive();
  expect(updates()).toHaveLength(2);
  expect(draft.synchronized).toBe(false);
  Y.applyUpdate(server, Y.encodeStateAsUpdate(draft.doc));
  receive();
  expect(updates()).toHaveLength(2);
  expect(draft.synchronized).toBe(true);
  expect(values(server)).toEqual(values(draft.doc));
  connection.close();
  server.destroy();
});

it("allows correction after rejection without automatically replaying it", () => {
  vi.stubGlobal("window", { location: { origin: "http://localhost" } });
  const socket = mockWebSocket();
  const draft = new ThreadDraft();
  const server = replica();
  const connection = draft.connect(
    createTransport("key", () => {}),
    "thread-one",
    () => {},
  );
  const ws = socket();
  ws.open();
  ws.message({ kind: "draft", ...frame(server) });
  draft.doc.getText("text").insert(0, "invalid");
  draft.doc.getText("text").insert(0, "pending ");
  ws.message({ error: { message: "Rejected" } });
  expect(draft.error).toBe("Rejected");
  expect(ws.sent.filter((item) => item.kind === "sync")).toHaveLength(1);
  draft.doc.getText("text").delete(0, 1);
  expect(draft.error).toBe("");
  expect(ws.sent.filter((item) => item.kind === "sync")).toHaveLength(2);
  connection.close();
  server.destroy();
});

it("resends current edits after disconnect with an update still in flight", () => {
  vi.useFakeTimers();
  vi.stubGlobal("window", { location: { origin: "http://localhost" } });
  const socket = mockWebSocket();
  const draft = new ThreadDraft();
  const server = replica();
  const connection = draft.connect(
    createTransport("key", () => {}),
    "thread-one",
    () => {},
  );
  socket().open();
  socket().message({ kind: "draft", ...frame(server) });
  draft.doc.getText("text").insert(0, "first");
  draft.doc.getText("text").insert(0, "latest ");
  socket().close();
  vi.advanceTimersByTime(1000);
  const rejoined = socket();
  rejoined.open();
  rejoined.message({ kind: "draft", ...frame(server) });
  expect(rejoined.sent.filter((item) => item.kind === "sync")).toHaveLength(1);
  Y.applyUpdate(server, Y.encodeStateAsUpdate(draft.doc));
  rejoined.message({ kind: "draft", ...frame(server) });
  expect(draft.synchronized).toBe(true);
  expect(values(draft.doc).prompt).toBe("latest first");
  connection.close();
  server.destroy();
});

it.each([false, true])(
  "broadcasts accepted capture clearing to a peer with concurrent input (%s)",
  (concurrent) => {
    vi.stubGlobal("window", { location: { origin: "http://localhost" } });
    const socket = mockWebSocket();
    const server = replica();
    const first = new ThreadDraft();
    const second = new ThreadDraft();
    const connections = [first, second].map((draft) => {
      const connection = draft.connect(
        createTransport("key", () => {}),
        "thread-one",
        () => {},
      );
      const ws = socket();
      ws.open();
      ws.message({ kind: "draft", ...frame(server) });
      return { connection, ws, cursor: 0 };
    });
    const flush = () => {
      for (const client of connections) {
        for (const command of client.ws.sent.slice(client.cursor)) {
          if (command.kind === "sync")
            Y.applyUpdate(server, decode(command.update_base64 as string));
        }
        client.cursor = client.ws.sent.length;
      }
      for (const client of connections)
        client.ws.message({ kind: "draft", ...frame(server) });
    };
    first.doc.getText("text").insert(0, "submitted");
    flush();
    const captured = first.capture();
    if (concurrent) second.doc.getText("text").insert(0, "NEXT ");
    first.clear(captured);
    flush();
    expect(values(first.doc).prompt).toBe(concurrent ? "NEXT " : "");
    expect(values(second.doc).prompt).toBe(concurrent ? "NEXT " : "");
    expect(first.synchronized).toBe(true);
    expect(second.synchronized).toBe(true);
    captured.doc.destroy();
    connections.forEach(({ connection }) => connection.close());
    server.destroy();
  },
);

it("marks server synchronization diagnostics as raw even when they match local copy", () => {
  vi.stubGlobal("window", { location: { origin: "http://localhost" } });
  const socket = mockWebSocket();
  const draft = new ThreadDraft();
  const connection = draft.connect(
    createTransport("key", () => {}),
    "thread-one",
    () => {},
  );
  socket().open();
  socket().message({ error: { message: "Draft synchronization rejected." } });
  expect(draft.error).toBe("Draft synchronization rejected.");
  expect(draft.errorRaw).toBe(true);
  draft.doc.getText("text").insert(0, "retry");
  expect(draft.errorRaw).toBe(false);
  connection.close();
});

it("acknowledges content and choices together and captures immutable Run choices", () => {
  const draft = new ThreadDraft();
  const server = new ThreadDraft();
  const acknowledge = () =>
    draft.receive({
      ...frame(server.doc),
      options_update_base64: encode(Y.encodeStateAsUpdate(server.optionsDoc)),
    });
  acknowledge();
  draft.doc.getText("text").insert(0, "Review this");
  draft.modelOptions = {
    model_id: "model-other",
    thinking: "high",
    fast: false,
  };
  draft.environment = { local_roots: ["/work"] };
  draft.mode = "goal";
  Y.applyUpdate(server.doc, Y.encodeStateAsUpdate(draft.doc));
  acknowledge();
  expect(draft.synchronized).toBe(false);
  expect(() => draft.capture()).toThrow("Synchronize");
  Y.applyUpdate(server.optionsDoc, Y.encodeStateAsUpdate(draft.optionsDoc));
  acknowledge();
  const captured = draft.capture();
  expect(captured.options).toEqual({
    model: { model_id: "model-other", thinking: "high", fast: false },
    environment: { local_roots: ["/work"] },
    mode: "goal",
  });
  expect(captured.snapshot.options_update_base64).toBeDefined();
  draft.controls = { thinking: "low" };
  draft.mode = "goal"; // A new assignment must survive consuming the old Goal.
  draft.doc.getText("text").insert(0, "NEXT");
  draft.clear(captured, true);
  expect(draft.mode).toBe("goal");
  expect(draft.controls.thinking).toBe("low");
  expect(draft.modelId).toBe("model-other");
  expect(values(draft.doc).prompt).toBe("NEXT");
  expect(captured.options.model?.thinking).toBe("high");
  expect(captured.options.mode).toBe("goal");
  captured.doc.destroy();
  captured.optionsDoc.destroy();
});

it("does not publish owner options on a guest connection", () => {
  vi.stubGlobal("window", { location: { origin: "http://localhost" } });
  const latest = mockWebSocket();
  const draft = new ThreadDraft();
  const transport = createTransport("guest-key", () => {}, "share-one");
  const connection = draft.connect(transport, "thread-one", () => {});
  const socket = latest();
  socket.open();
  socket.message({ kind: "draft", ...frame(replica()) });
  draft.controls = { thinking: "high" };
  draft.doc.getText("text").insert(0, "Guest input");
  const commands = socket.sent;
  expect(commands.some((value) => value.kind === "sync")).toBe(true);
  expect(commands.every((value) => !("options_update_base64" in value))).toBe(
    true,
  );
  connection.close();
});

it("parks a clean standalone draft and merges edits made before rejoin", () => {
  const page = mockPage(true);
  const socket = mockWebSocket();
  const transport = createTransport("test", vi.fn());
  const draft = new ThreadDraft();
  const connection = draft.connect(transport, "one", vi.fn());
  const server = replica();
  try {
    socket().open();
    socket().message({ kind: "draft", ...frame(server) });
    expect(draft.synchronized).toBe(true);
    const original = socket();
    page.hide();
    expect(original.readyState).toBe(3);
    page.show();
    const text = draft.doc.getText("text");
    text.insert(0, "typed while connecting");
    socket().open();
    socket().message({ kind: "draft", ...frame(server) });
    const sync = socket().sent.find((item) => item.kind === "sync");
    Y.applyUpdate(server, decode(String(sync?.update_base64)));
    socket().message({ kind: "draft", ...frame(server) });
    expect(draft.synchronized).toBe(true);
    expect(server.getText("text").toString()).toBe("typed while connecting");
  } finally {
    connection.close();
    transport.close();
  }
});

it.each(["pending", "unknown", "upload", "composition", "in-flight"] as const)(
  "keeps a %s draft protected without hidden retries or new syncs",
  async (kind) => {
    vi.useFakeTimers();
    const page = mockPage(true);
    const socket = mockWebSocket();
    const unauthorized = vi.fn();
    const transport = createTransport("test", unauthorized);
    const draft = new ThreadDraft();
    const connection = draft.connect(
      transport,
      "one",
      unauthorized,
      () => kind === "composition",
    );
    const server = replica();
    try {
      socket().open();
      socket().message({ kind: "draft", ...frame(server) });
      if (kind === "in-flight") draft.doc.getText("text").insert(0, "first");
      if (kind === "upload")
        draft.uploads.set("key", {
          file: new File(["data"], "test.txt"),
          status: "staged",
        });
      if (kind === "pending" || kind === "unknown")
        draft.submission = {
          ...draft.submission,
          kind,
          action: "send",
          message: "status",
        } as typeof draft.submission;
      const old = socket();
      connection.presence({
        name: "Editor",
        color: "#2563eb",
        anchor: "start",
        head: "end",
      });
      page.hide();
      expect(old.readyState).toBe(1);
      expect(old.sent.filter((item) => item.kind === "presence")).toHaveLength(
        2,
      );
      expect(old.sent.at(-1)).toMatchObject({
        kind: "presence",
        presence: { anchor: null, head: null },
      });
      if (kind === "in-flight") {
        const sync = old.sent.find((item) => item.kind === "sync");
        Y.applyUpdate(server, decode(String(sync?.update_base64)));
        old.message({ kind: "draft", ...frame(server) });
        expect(old.readyState).toBe(3);
        expect(old.sent.filter((item) => item.kind === "sync")).toHaveLength(1);
      } else old.close(4401);
      await vi.advanceTimersByTimeAsync(30000);
      expect(socket()).toBe(old);
      expect(unauthorized).not.toHaveBeenCalled();
      page.show();
      expect(socket()).not.toBe(old);
    } finally {
      connection.close();
      transport.close();
    }
  },
);

it("parks after the admitted sync settles and merges unsent tail edits on resume", () => {
  const page = mockPage(true);
  const socket = mockWebSocket();
  const transport = createTransport("test", vi.fn());
  const draft = new ThreadDraft();
  const connection = draft.connect(transport, "one", vi.fn());
  const server = replica();
  try {
    const first = socket();
    first.open();
    first.message({ kind: "draft", ...frame(server) });
    const text = draft.doc.getText("text");
    text.insert(0, "first");
    text.insert(text.length, " tail");
    const sync = first.sent.find((command) => command.kind === "sync");
    page.hide();
    expect(first.readyState).toBe(1);
    Y.applyUpdate(server, decode(String(sync?.update_base64)));
    first.message({ kind: "draft", ...frame(server) });
    expect(first.readyState).toBe(3);
    expect(
      first.sent.filter((command) => command.kind === "sync"),
    ).toHaveLength(1);
    expect(server.getText("text").toString()).toBe("first");
    expect(text.toString()).toBe("first tail");
    page.show();
    const resumed = socket();
    resumed.open();
    resumed.message({ kind: "draft", ...frame(server) });
    const tail = resumed.sent.filter((command) => command.kind === "sync");
    expect(tail).toHaveLength(1);
    Y.applyUpdate(server, decode(String(tail[0].update_base64)));
    resumed.message({ kind: "draft", ...frame(server) });
    expect(draft.synchronized).toBe(true);
    expect(server.getText("text").toString()).toBe("first tail");
  } finally {
    connection.close();
    transport.close();
  }
});

it("parks a rejected draft and keeps the error and unsent text without hidden writes", () => {
  const page = mockPage(true);
  const socket = mockWebSocket();
  const transport = createTransport("test", vi.fn());
  const draft = new ThreadDraft();
  const connection = draft.connect(transport, "one", vi.fn());
  try {
    const current = socket();
    current.open();
    current.message({ kind: "draft", ...frame(replica()) });
    draft.doc.getText("text").insert(0, "unsent");
    page.hide();
    expect(current.readyState).toBe(1);
    current.message({ error: { message: "Rejected revision" } });
    expect(current.readyState).toBe(3);
    expect(
      current.sent.filter((command) => command.kind === "sync"),
    ).toHaveLength(1);
    expect(draft.error).toBe("Rejected revision");
    expect(draft.doc.getText("text").toString()).toBe("unsent");
  } finally {
    connection.close();
    transport.close();
  }
});

it("honors a current draft disconnect for revoked access after a tab switch", () => {
  const page = mockPage();
  const socket = mockWebSocket();
  const unauthorized = vi.fn();
  const transport = createTransport("test", unauthorized);
  const draft = new ThreadDraft();
  const connection = draft.connect(transport, "one", unauthorized);
  try {
    const current = socket();
    current.open();
    current.message({ kind: "draft", ...frame(replica()) });
    page.hide();
    page.show();
    expect(socket()).toBe(current);
    expect(current.readyState).toBe(1);
    current.close(4401);
    expect(unauthorized).toHaveBeenCalledOnce();
  } finally {
    connection.close();
    transport.close();
  }
});
