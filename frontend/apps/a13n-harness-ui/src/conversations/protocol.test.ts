import {
  appHookTimeout,
  startApp,
  waitForState,
} from "../../tests/app-fixture";
import { afterAll, beforeAll, expect, it, vi } from "vitest";
import * as Y from "yjs";
import {
  createTransport,
  result,
  type Schema,
  type Transport,
} from "../transport/client";
import { watchSummary } from "../transport/events";
import { ThreadDraft, values } from "./draft";
import { submitDraft } from "./composer";
import { FocusDisplay, watchThread } from "./stream";

let app: Awaited<ReturnType<typeof startApp>>;
let transport: Transport;
beforeAll(async () => {
  app = await startApp();
  vi.stubGlobal("window", { location: { origin: app.origin } });
  transport = createTransport("test-only-key", () => {
    throw new Error("Unexpected authentication failure");
  });
  app.signal.addEventListener("abort", () => transport.close(), { once: true });
  const status = await result(transport.client.GET("/api/status"));
  if (status.app?.candidate_error_message)
    throw new Error(status.app.candidate_error_message);
}, appHookTimeout);
afterAll(async () => {
  try {
    transport?.close();
    await app?.close();
  } finally {
    vi.unstubAllGlobals();
  }
});
const until = (predicate: () => boolean) => waitForState(app.signal, predicate);

async function observeSettlement() {
  const notices = new Map<string, Schema<"SummaryInvalidation">>();
  let live = false;
  const close = watchSummary(
    transport,
    (event) => {
      if (event?.notice?.receipt_id)
        notices.set(event.notice.receipt_id, event);
    },
    (state) => {
      live = state === "Live";
    },
  );
  try {
    await until(() => live);
    return {
      close,
      async wait(receipt: string, status: string) {
        await until(() => notices.has(receipt));
        expect(notices.get(receipt)?.notice?.status).toBe(status);
      },
    };
  } catch (error) {
    close();
    throw error;
  }
}

it("real JS Yjs replicas interoperate with App admission, HTTP metadata and focused realtime", async () => {
  const created = await result(
    transport.client.POST("/api/threads", {
      body: { title: "Protocol chat" },
    }),
  );
  const thread = created.thread_id;
  const a = new ThreadDraft(),
    b = new ThreadDraft();
  const first = a.connect(transport, thread, () => {}),
    second = b.connect(transport, thread, () => {});
  const display = new FocusDisplay();
  const watch = watchThread(
    transport,
    thread,
    display,
    () => {},
    () => {},
    () => {},
  );
  const settlement = await observeSettlement();
  try {
    await until(() => a.synchronized && b.synchronized && display.ready);
    a.doc.getText("text").insert(0, "Hello ");
    b.doc.getText("text").insert(0, "world");
    await until(
      () =>
        a.synchronized &&
        b.synchronized &&
        values(a.doc).prompt === values(b.doc).prompt,
    );
    expect(values(a.doc).prompt).toContain("Hello ");
    expect(values(a.doc).prompt).toContain("world");
    const response = await transport.fetch(
      `/api/threads/${thread}/attachments?name=example.txt`,
      { method: "POST", body: "retained attachment" },
    );
    const attachment = await response.json();
    const selected = a.addAttachment("pending", 3);
    await until(() => a.synchronized && b.synchronized);
    expect(() => a.capture()).toThrow("incomplete attachments");
    a.doc.getMap("attachments").set(selected, attachment.attachment_id);
    await until(
      () => a.synchronized && values(b.doc).attachment_ids.length === 1,
    );
    const metadata = await result(
      transport.client.GET(
        "/api/threads/{thread_id}/attachments/{attachment_id}/metadata",
        {
          params: {
            path: {
              thread_id: thread,
              attachment_id: attachment.attachment_id,
            },
          },
        },
      ),
    );
    expect(metadata.name).toBe("example.txt");
    expect(metadata.source).toBeNull();
    a.undo.undo();
    await until(
      () => a.synchronized && values(b.doc).attachment_ids.length === 0,
    );
    a.undo.redo();
    await until(
      () => a.synchronized && values(b.doc).attachment_ids.length === 1,
    );
    const captured = a.capture();
    expect(captured.parts[1]).toEqual({
      attachment_id: attachment.attachment_id,
    });
    const sourceId = "input_0123456789abcdef0123456789abcdef";
    const receipt = await result(
      transport.client.POST("/api/threads/{thread_id}/submit", {
        params: { path: { thread_id: thread } },
        body: { parts: captured.parts, source_id: sourceId },
      }),
    );
    b.doc.getText("text").insert(0, "NEXT");
    a.clear(captured);
    await until(
      () =>
        a.synchronized &&
        b.synchronized &&
        values(a.doc).prompt === "NEXT" &&
        values(b.doc).prompt === "NEXT",
    );
    expect(values(a.doc).attachment_ids).toEqual([]);
    expect(display.snapshot?.thread.thread.thread_id).toBe(thread);
    await settlement.wait(receipt.receipt_id, "completed");
    const history = await result(
      transport.client.GET("/api/threads/{thread_id}/transcript", {
        params: { path: { thread_id: thread } },
      }),
    );
    const authored = history.entries
      .flatMap((entry) => entry.parts)
      .filter((part) => part.metadata?.source_id === sourceId);
    expect(authored.length).toBeGreaterThanOrEqual(captured.parts.length);
    expect(authored.some((part) => part.text?.includes("example.txt"))).toBe(
      true,
    );
    const retained = await transport.fetch(
      `/api/threads/${thread}/attachments/${attachment.attachment_id}`,
    );
    expect(await retained.text()).toBe("retained attachment");
    expect(
      history.entries.some((entry) =>
        entry.parts.some(
          (part) => part.kind === "user" && part.text?.includes("example.txt"),
        ),
      ),
    ).toBe(true);
    expect(
      history.entries.some((entry) =>
        entry.parts.some((part) => part.text?.includes("Protocol response")),
      ),
    ).toBe(true);
    first.presence({ name: "Alice", color: "#112233" });
    await until(() =>
      Object.values(b.participants).some((person) => person.name === "Alice"),
    );
    // A deletion-only edit must round-trip through the server before Send is enabled.
    a.doc.getText("text").delete(0, 1);
    expect(a.synchronized).toBe(false);
    await until(() => a.synchronized && values(b.doc).prompt === "EXT");
  } finally {
    first.close();
    second.close();
    watch();
    settlement.close();
    a.doc.destroy();
    b.doc.destroy();
  }
});

it("keeps lost acknowledgement uncertain after server consumption and cannot silently retry", async () => {
  const created = await result(
    transport.client.POST("/api/threads", { body: {} }),
  );
  const draft = new ThreadDraft();
  const joined = draft.connect(transport, created.thread_id, () => {});
  try {
    await until(() => draft.synchronized);
    draft.doc.getText("text").insert(0, "do not retry");
    await until(() => draft.synchronized);
    const original = globalThis.fetch;
    const send = vi
      .spyOn(globalThis, "fetch")
      .mockImplementationOnce(async (...args) => {
        await original(...args);
        throw new TypeError("Lost response after server acceptance");
      });
    try {
      await submitDraft(draft, transport, created.thread_id, "send");
      expect(draft.submission.kind).toBe("unknown");
      await until(() => values(draft.doc).prompt === "");
      // Receiving the server's clear is not a submission acknowledgement.
      expect(draft.submission.kind).toBe("unknown");
      draft.doc.getText("text").insert(0, "next prompt");
      await until(() => draft.synchronized);
      await submitDraft(draft, transport, created.thread_id, "send");
      expect(values(draft.doc).prompt).toBe("next prompt");
      expect(draft.submission.kind).toBe("unknown");
      expect(send).toHaveBeenCalledTimes(1);
    } finally {
      send.mockRestore();
    }
  } finally {
    joined.close();
    draft.doc.destroy();
  }
});

it("delivers actual final output over the summary channel after the Host settles the exact root receipt", async () => {
  const events: import("../transport/client").Schema<"SummaryInvalidation">[] =
    [];
  let connected = false;
  const close = watchSummary(
    transport,
    (event) => {
      if (event) events.push(event);
    },
    (state) => {
      connected = state === "Live";
    },
  );
  try {
    await until(() => connected);
    const thread = await result(
      transport.client.POST("/api/threads", {
        body: { title: "Notification protocol" },
      }),
    );
    const receipt = await result(
      transport.client.POST("/api/threads/{thread_id}/submit", {
        params: { path: { thread_id: thread.thread_id } },
        body: { parts: ["Complete this turn."] },
      }),
    );
    await until(() =>
      events.some((event) => event.notice?.receipt_id === receipt.receipt_id),
    );
    const notices = events.filter(
      (event) => event.notice?.receipt_id === receipt.receipt_id,
    );
    expect(notices).toHaveLength(1);
    expect(notices[0]).toMatchObject({
      kind: "root_operation",
      root_thread_id: thread.thread_id,
      notice: { status: "completed", brief: "Protocol response" },
    });
    const operation = await result(
      transport.client.GET("/api/operations/{receipt_id}", {
        params: { path: { receipt_id: receipt.receipt_id } },
      }),
    );
    expect(operation.status).toBe("completed");
    expect(operation.outcome?.continuation.status).toBe("selected");
  } finally {
    close();
  }
});

it("multiplexes real summary and focus replay with independent reset and authenticated resume", async () => {
  const created = await result(
    transport.client.POST("/api/threads", {
      body: { title: "Multiplexed root" },
    }),
  );
  const frames: Schema<"RealtimeFrame">[] = [];
  let socket: WebSocket | undefined;
  const send = (value: unknown) => socket!.send(JSON.stringify(value));
  const stop = () => socket?.close();
  const open = async () => {
    app.signal.throwIfAborted();
    const connection = new WebSocket(
      transport.socketUrl("/api/realtime/connect"),
    );
    socket = connection;
    connection.onmessage = ({ data }) => {
      const frame = JSON.parse(String(data));
      if (frame.kind === "ping")
        connection.send(JSON.stringify({ version: 1, kind: "pong" }));
      else frames.push(frame);
    };
    await until(() => connection.readyState !== WebSocket.CONNECTING);
    expect(connection.readyState).toBe(WebSocket.OPEN);
    send({ api_key: "test-only-key" });
  };
  app.signal.addEventListener("abort", stop, { once: true });
  try {
    await open();
    send({
      version: 1,
      kind: "subscribe",
      channel: "summary",
      stream: "summary",
    });
    send({
      version: 1,
      kind: "subscribe",
      channel: "root",
      stream: "focus",
      root_thread_id: created.thread_id,
    });
    await until(
      () =>
        frames.some(
          (item) => item.channel === "summary" && item.frame.kind === "open",
        ) &&
        frames.some(
          (item) => item.channel === "root" && item.frame.kind === "snapshot",
        ),
    );
    const initial = frames.find(
      (item) => item.channel === "root" && item.frame.kind === "snapshot",
    )!.frame;
    if (initial.kind !== "snapshot") throw new Error("Missing snapshot");
    const previous = socket!;
    previous.close();
    await until(() => previous.readyState === WebSocket.CLOSED);
    await open();
    send({
      version: 1,
      kind: "subscribe",
      channel: "resumed",
      stream: "focus",
      root_thread_id: created.thread_id,
      after: initial.resume_cursor,
    });
    // An idle resumed subscription must become ready without waiting for a token or ping.
    await until(() => frames.some((item) => item.channel === "resumed"));
    const resumed = frames.find((item) => item.channel === "resumed")!.frame;
    expect(resumed).toEqual({
      kind: "ready",
      resume_cursor: initial.resume_cursor,
    });
    const display = new FocusDisplay();
    display.accept(initial as Parameters<FocusDisplay["accept"]>[0]);
    display.accept(resumed as Parameters<FocusDisplay["accept"]>[0]);
    expect(display.ready).toBe(true);
    expect(display.snapshot).toBe(initial.snapshot);
    const opened = frames.find(
      (item) => item.channel === "summary" && item.frame.kind === "open",
    )!.frame;
    if (opened.kind !== "open") throw new Error("Missing summary open");
    send({
      version: 1,
      kind: "subscribe",
      channel: "summary-resumed",
      stream: "summary",
      after: opened.resume_cursor,
    });
    send({
      version: 1,
      kind: "subscribe",
      channel: "invalid",
      stream: "summary",
      after: "invalid",
    });
    await until(
      () =>
        frames.some(
          (item) => item.channel === "invalid" && item.frame.kind === "reset",
        ) &&
        frames.some(
          (item) =>
            item.channel === "summary-resumed" && item.frame.kind === "open",
        ),
    );
    expect(
      frames.find((item) => item.channel === "summary-resumed")?.frame,
    ).toMatchObject({ kind: "open", resumed: true });
    const receipt = await result(
      transport.client.POST("/api/threads/{thread_id}/submit", {
        params: { path: { thread_id: created.thread_id } },
        body: { parts: ["Generate a response"] },
      }),
    );
    await until(
      () =>
        frames.some(
          (item) => item.channel === "resumed" && item.frame.kind === "event",
        ) &&
        frames.some(
          (item) =>
            item.channel === "summary-resumed" &&
            item.frame.kind === "invalidation" &&
            item.frame.event.notice?.receipt_id === receipt.receipt_id,
        ),
    );
    expect(
      frames
        .filter((item) => item.channel === "resumed")
        .slice(1)
        .every((item) => item.frame.kind === "event"),
    ).toBe(true);
    const rows = await result(
      transport.client.POST("/api/threads/activity/lookup", {
        body: { thread_ids: [created.thread_id, created.thread_id, "missing"] },
      }),
    );
    expect(rows).toHaveLength(1);
    expect(rows[0].thread.completion?.version).toBeGreaterThan(0);
  } finally {
    app.signal.removeEventListener("abort", stop);
    stop();
  }
});

it("shares saved composer choices across devices without changing Thread defaults", async () => {
  const created = await result(
    transport.client.POST("/api/threads", {
      body: { title: "Shared choices" },
    }),
  );
  const thread = created.thread_id;
  const original = await result(
    transport.client.GET("/api/threads/{thread_id}", {
      params: { path: { thread_id: thread } },
    }),
  );
  const a = new ThreadDraft(),
    b = new ThreadDraft();
  const first = a.connect(transport, thread, () => {});
  const second = b.connect(transport, thread, () => {});
  let reopened: ReturnType<ThreadDraft["connect"]> | undefined;
  const c = new ThreadDraft();
  try {
    await until(() => a.synchronized && b.synchronized);
    a.modelOptions = {
      model_id: "model-alternate",
      thinking: "high",
      fast: false,
    };
    a.environment = { local_roots: [] };
    a.mode = "goal";
    a.doc.getText("text").insert(0, "Saved across devices");
    await until(
      () =>
        a.synchronized &&
        b.synchronized &&
        b.mode === "goal" &&
        b.modelId === "model-alternate",
    );
    expect(b.controls).toEqual({ thinking: "high", fast: false });
    expect(b.environment).toEqual({ local_roots: [] });
    const draftId = a.draftId;
    first.close();
    second.close();
    // A fresh device has no browser state to recover from.
    reopened = c.connect(transport, thread, () => {});
    await until(() => c.synchronized);
    expect(c.draftId).toBe(draftId);
    expect(c.modelId).toBe("model-alternate");
    expect(c.mode).toBe("goal");
    expect(values(c.doc).prompt).toBe("Saved across devices");
    // Submit the captured choices as Run-only overrides, using ordinary mode
    // here so this scripted fixture completes without a Goal loop.
    c.mode = "normal";
    await until(() => c.synchronized);
    await submitDraft(c, transport, thread, "send");
    expect(c.submission.kind).toBe("accepted");
    expect(c.modelId).toBe("model-alternate");
    expect(c.controls.thinking).toBe("high");
    await until(() => c.synchronized && values(c.doc).prompt === "");
    const detail = await result(
      transport.client.GET("/api/threads/{thread_id}", {
        params: { path: { thread_id: thread } },
      }),
    );
    expect(detail.thread.configuration).toEqual(original.thread.configuration);
    const inspection = await result(
      transport.client.GET("/api/threads/{thread_id}/configuration", {
        params: { path: { thread_id: thread } },
      }),
    );
    expect(inspection.captured?.agent.model_id).toBe("model-alternate");
    expect(inspection.captured?.agent.thinking_summary).toBe("High");
  } finally {
    first.close();
    second.close();
    reopened?.close();
    a.doc.destroy();
    b.doc.destroy();
    c.doc.destroy();
  }
});

it("exposes built-in coordinator skills only in coordinator previews and coordinator threads", async () => {
  const projectPath = "projects/coordinator-fixture.yaml";
  const projectId = "project-coordinator-fixture";
  await result(
    transport.client.PUT("/api/configuration/sources/{relative_path}", {
      params: { path: { relative_path: projectPath } },
      body: {
        content: [
          'schema_version: "1"',
          "kind: project",
          `id: ${projectId}`,
          "name: Coordinator Fixture",
          "roots:",
          `  - path: ${JSON.stringify(app.fixture_root)}`,
          "",
        ].join("\n"),
      },
    }),
  );
  const settlement = await observeSettlement();
  try {
    const ordinaryDraft = await result(
      transport.client.POST("/api/threads/skills-preview", {
        body: { project_id: projectId },
      }),
    );
    expect(
      ordinaryDraft.items.some(
        (item) => item.name === "coordinate-worktree-pr",
      ),
    ).toBe(false);

    const coordinatorDraft = await result(
      transport.client.POST("/api/threads/skills-preview", {
        params: { query: { coordinator: true } },
        body: { project_id: projectId },
      }),
    );
    const coordSkill = coordinatorDraft.items.find(
      (item) => item.name === "coordinate-worktree-pr",
    )!;
    expect(coordSkill).toBeTruthy();
    expect(coordSkill.source_id).toBe(
      "a13n-harness-ui:builtin-coordinator-skills",
    );

    const created = await result(
      transport.client.POST("/api/threads", {
        body: { defaults: { project_id: projectId } },
      }),
    );
    const path = { thread_id: created.thread_id };
    const ordinaryIdle = await result(
      transport.client.GET("/api/threads/{thread_id}/skills", {
        params: { path },
      }),
    );
    expect(
      ordinaryIdle.items.some((item) => item.name === "coordinate-worktree-pr"),
    ).toBe(false);
    const coordinatorPreview = await result(
      transport.client.GET("/api/threads/{thread_id}/skills", {
        params: { path, query: { coordinator: true } },
      }),
    );
    expect(
      coordinatorPreview.items.some(
        (item) => item.name === "coordinate-worktree-pr",
      ),
    ).toBe(true);

    const ref = {
      catalog_id: coordinatorPreview.catalog_id,
      item_id: coordSkill.item_id,
      name: coordSkill.name,
    };
    await expect(
      transport.client.POST("/api/threads/{thread_id}/submit", {
        params: { path },
        body: { parts: ["$coordinate-worktree-pr"], skill_references: [ref] },
      }),
    ).rejects.toThrow("Skill is unavailable");

    await result(
      transport.client.POST("/api/threads/{thread_id}/coordinator", {
        params: { path },
      }),
    );
    const coordinatorIdle = await result(
      transport.client.GET("/api/threads/{thread_id}/skills", {
        params: { path },
      }),
    );
    expect(coordinatorIdle.items.map((item) => item.name)).toEqual(
      expect.arrayContaining([
        "coordinate-pair-design",
        "coordinate-worktree-pr",
        "coordinate-parallel",
      ]),
    );
    const accepted = await result(
      transport.client.POST("/api/threads/{thread_id}/submit", {
        params: { path },
        body: {
          parts: ["Use $coordinate-worktree-pr"],
          skill_references: [ref],
        },
      }),
    );
    expect(accepted.receipt_id).toBeTruthy();
    await settlement.wait(accepted.receipt_id, "completed");
    const detail = await result(
      transport.client.GET("/api/threads/{thread_id}", { params: { path } }),
    );
    expect(detail.thread.root_activity.state).toBe("inactive");
  } finally {
    settlement.close();
    await result(
      transport.client.DELETE("/api/configuration/sources/{relative_path}", {
        params: { path: { relative_path: projectPath } },
      }),
    );
  }
});

it("discovers disconnected rooms via authenticated summaries and restores unsent attachments on reconnect", async () => {
  const close: (() => void)[] = [];
  try {
    const unauthorized = await fetch(`${app.origin}/api/drafts`, {
      signal: app.signal,
    });
    expect(unauthorized.status).toBe(401);
    const created = await result(
      transport.client.POST("/api/threads", {
        body: { title: "Old unfinished input" },
      }),
    );
    const before = await result(
      transport.client.GET("/api/threads/{thread_id}", {
        params: { path: { thread_id: created.thread_id } },
      }),
    );
    const hints: string[] = [];
    const own = (
      items: import("../transport/client").Schema<"DraftSummary">[],
    ) => items.filter((item) => item.thread_id === created.thread_id);
    let live = false;
    close.push(
      watchSummary(
        transport,
        (event) => {
          if (event?.kind === "draft" && event.thread_id === created.thread_id)
            hints.push(event.thread_id);
        },
        (state) => {
          live = state === "Live";
        },
      ),
    );
    const draft = new ThreadDraft();
    const editor = draft.connect(transport, created.thread_id, () => {});
    close.push(() => {
      editor.close();
      draft.doc.destroy();
    });
    await until(() => draft.synchronized && live);
    draft.doc.getText("text").insert(0, "Do not forget this");
    await until(() => draft.synchronized && hints.length === 1);
    const summaries = own(await result(transport.client.GET("/api/drafts")));
    expect(summaries).toHaveLength(1);
    expect(Object.keys(summaries[0]).sort()).toEqual([
      "draft_id",
      "thread_id",
      "unsent_since",
    ]);
    draft.doc.getText("text").insert(0, "Still editing ");
    await until(() => draft.synchronized);
    expect(own(await result(transport.client.GET("/api/drafts")))).toEqual(
      summaries,
    );
    expect(hints).toHaveLength(1);
    editor.close();
    for (let index = 0; index < 6; index++)
      await result(
        transport.client.POST("/api/threads", {
          body: { title: `Newer ${index}` },
        }),
      );
    // Discovery is independent of visiting the old Thread and of recent pages.
    const reloaded = createTransport("test-only-key", () => {});
    close.push(() => reloaded.close());
    expect(own(await result(reloaded.client.GET("/api/drafts")))).toEqual(
      summaries,
    );
    const rows = await result(
      reloaded.client.POST("/api/threads/activity/lookup", {
        body: { thread_ids: summaries.map((item) => item.thread_id) },
      }),
    );
    expect(rows[0].thread.title).toBe("Old unfinished input");
    const after = await result(
      transport.client.GET("/api/threads/{thread_id}", {
        params: { path: { thread_id: created.thread_id } },
      }),
    );
    expect(after.thread.touched_at).toBe(before.thread.touched_at);
    expect(after.thread.metadata_version).toBe(before.thread.metadata_version);
    const peer = new ThreadDraft();
    const peerEditor = peer.connect(reloaded, created.thread_id, () => {});
    close.push(() => {
      peerEditor.close();
      peer.doc.destroy();
    });
    await until(() => peer.synchronized && peer.hasUnsentInput);
    peer.doc.getText("text").delete(0, peer.doc.getText("text").length);
    await until(() => peer.synchronized && hints.length === 2);
    expect(own(await result(reloaded.client.GET("/api/drafts")))).toEqual([]);
    peer.addAttachment("failed");
    await until(() => peer.synchronized);
    const saved = own(await result(reloaded.client.GET("/api/drafts")));
    expect(saved).toHaveLength(1);
    peerEditor.close();
    const restored = new ThreadDraft();
    const restoredEditor = restored.connect(
      reloaded,
      created.thread_id,
      () => {},
    );
    close.push(() => {
      restoredEditor.close();
      restored.doc.destroy();
    });
    await until(() => restored.synchronized);
    {
      expect(restored.draftId).toBe(saved[0].draft_id);
      expect(restored.hasUnsentInput).toBe(true);
      expect([...restored.doc.getMap("attachments").values()]).toEqual([
        "failed",
      ]);
    }
  } finally {
    for (const stop of close) stop();
  }
});

it("requires realtime authentication before sending any frames", async () => {
  const socket = new WebSocket(transport.socketUrl("/api/realtime/connect"));
  const stop = () => socket.close();
  app.signal.addEventListener("abort", stop, { once: true });
  const messages: unknown[] = [];
  let closeCode: number | undefined;
  socket.onmessage = ({ data }) => messages.push(data);
  socket.onclose = ({ code }) => {
    closeCode = code;
  };
  socket.onopen = () => socket.send(JSON.stringify({ api_key: "incorrect" }));
  try {
    await until(() => closeCode !== undefined);
    expect(closeCode).toBe(4401);
    expect(messages).toEqual([]);
  } finally {
    app.signal.removeEventListener("abort", stop);
    stop();
  }
});
