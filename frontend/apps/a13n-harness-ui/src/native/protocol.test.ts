import { protocolApp } from "../../tests/protocol-app";
import { afterAll, beforeAll, expect, it, vi } from "vitest";
import { appHookTimeout, waitForState } from "../../tests/app-fixture";
import { createTransport, result, type Transport } from "../transport/client";
import { joinPath } from "./buffer";
import { captureSource } from "./capture-source";
import { fileTransfer } from "./file-transfer";
import { ThreadDraft, values } from "../conversations/draft";
import { submitDraft } from "../conversations/submit-draft";

let app: ReturnType<typeof protocolApp>;
let transport: Transport;
beforeAll(async () => {
  app = protocolApp();
  vi.stubGlobal("window", { location: { origin: app.origin } });
  transport = createTransport("test-only-key", () => {
    throw new Error("Unexpected authentication failure");
  });
  app.signal.addEventListener("abort", () => transport.close(), { once: true });
  const status = await result(transport.client.GET("/api/status"));
  expect(status.features?.host_files).toBe(true);
  expect(status.features?.host_git).toBe(true);
}, appHookTimeout);
afterAll(async () => {
  try {
    transport?.close();
    app?.close();
  } finally {
    vi.unstubAllGlobals();
  }
});
const read = (path: string) =>
  result(
    transport.client.GET("/api/host/files/text", {
      params: { query: { path } },
    }),
  );

it("precisely reviewed Files and Git captures replicate through the existing draft and submit immutable bytes", async () => {
  const repository = joinPath(app.native_root, "repository");
  const sourcePath = joinPath(repository, "tracked.txt");
  const a = new ThreadDraft(),
    b = new ThreadDraft();
  let first: ReturnType<ThreadDraft["connect"]> | undefined;
  let second: ReturnType<ThreadDraft["connect"]> | undefined;
  try {
    const [created, git, staged, unstaged, source] = await Promise.all([
      result(
        transport.client.POST("/api/threads", {
          body: { title: "Native context" },
        }),
      ).then((thread) => {
        first = a.connect(transport, thread.thread_id, () => {});
        second = b.connect(transport, thread.thread_id, () => {});
        return thread;
      }),
      result(
        transport.client.GET("/api/host/git/status", {
          params: { query: { path: repository } },
        }),
      ),
      result(
        transport.client.GET("/api/host/git/diff", {
          params: {
            query: {
              repository_path: repository,
              path: "tracked.txt",
              comparison: "staged",
            },
          },
        }),
      ),
      result(
        transport.client.GET("/api/host/git/diff", {
          params: {
            query: {
              repository_path: repository,
              path: "tracked.txt",
              comparison: "unstaged",
            },
          },
        }),
      ),
      read(sourcePath),
    ]);
    const threadId = created.thread_id;
    expect(
      git.entries.find((entry) => entry.path === "tracked.txt"),
    ).toMatchObject({ index_status: "M", worktree_status: "M" });
    expect(git.entries.find((entry) => entry.path === "new.txt")?.kind).toBe(
      "untracked",
    );
    expect(staged.text).toContain("+staged");
    expect(unstaged.text).toContain("+worktree");
    const [gitCapture, access, fileCapture] = await Promise.all([
      captureSource(
        transport,
        threadId,
        { diff: unstaged },
        { start_line: 1, end_line: 3 },
      ),
      fileTransfer(transport, sourcePath, source.entry.revision, "attachment"),
      captureSource(transport, threadId, {
        file: source,
      }),
    ]);
    expect(gitCapture.attachment.source).toMatchObject({
      kind: "git_diff",
      comparison: "unstaged",
      revision: unstaged.revision,
      start_line: 1,
      end_line: 3,
    });
    const range = await fetch(new URL(access.url, app.origin), {
      headers: { Range: "bytes=-5" },
      signal: app.signal,
    });
    expect(range.status).toBe(206);
    expect(range.headers.get("content-range")).toBe("bytes 4-8/9");
    expect(new Uint8Array(await range.arrayBuffer())).toEqual(
      new TextEncoder().encode("tree\n"),
    );
    await result(
      transport.client.PUT("/api/host/files/content", {
        params: {
          query: { path: sourcePath, expected_revision: source.entry.revision },
        },
        headers: { "Content-Type": "application/octet-stream" },
        body: "changed after capture\n",
        bodySerializer: (text) => text,
      }),
    );
    const staleCheck = expect(
      captureSource(transport, threadId, { diff: unstaged }),
    ).rejects.toMatchObject({ status: 409 });
    await waitForState(app.signal, () => a.synchronized && b.synchronized);
    a.doc.getText("text").insert(0, "Review these captured observations.");
    for (const capture of [fileCapture, gitCapture])
      a.addAttachment(capture.attachment.attachment_id);
    await waitForState(
      app.signal,
      () =>
        a.synchronized &&
        b.synchronized &&
        values(b.doc).attachment_ids.length === 2,
    );
    await submitDraft(a, transport, threadId, "send");
    expect(a.submission.kind).toBe("accepted");
    const [fileRes, gitRes] = await Promise.all([
      transport.fetch(
        `/api/threads/${threadId}/attachments/${fileCapture.attachment.attachment_id}`,
      ),
      transport.fetch(
        `/api/threads/${threadId}/attachments/${gitCapture.attachment.attachment_id}`,
      ),
      staleCheck,
    ]);
    expect(await fileRes.text()).toBe("worktree\n");
    expect(await gitRes.text()).toBe(
      unstaged.text!.split("\n").slice(0, 3).join("\n") + "\n",
    );
    await waitForState(
      app.signal,
      () => values(b.doc).attachment_ids.length === 0,
    );
  } finally {
    first?.close();
    second?.close();
    a.doc.destroy();
    b.doc.destroy();
  }
});
