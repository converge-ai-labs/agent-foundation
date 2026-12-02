import { afterAll, beforeAll, expect, it, vi } from "vitest";
import {
  appHookTimeout,
  startApp,
  waitForState,
} from "../../tests/app-fixture";
import { createTransport, result, type Transport } from "../transport/client";
import { joinPath } from "./buffer";
import { captureSource } from "./capture";
import { fileTransfer } from "./file-transfer";
import { ThreadDraft, values } from "../conversations/draft";
import { submitDraft } from "../conversations/composer";

let app: Awaited<ReturnType<typeof startApp>>;
let transport: Transport;
beforeAll(async () => {
  app = await startApp("--native");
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
    await app?.close();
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
  const threadId = (
    await result(
      transport.client.POST("/api/threads", {
        body: { title: "Native context" },
      }),
    )
  ).thread_id;
  const repository = joinPath(app.native_root, "repository");
  const git = await result(
    transport.client.GET("/api/host/git/status", {
      params: { query: { path: repository } },
    }),
  );
  expect(
    git.entries.find((entry) => entry.path === "tracked.txt"),
  ).toMatchObject({ index_status: "M", worktree_status: "M" });
  expect(git.entries.find((entry) => entry.path === "new.txt")?.kind).toBe(
    "untracked",
  );
  const staged = await result(
    transport.client.GET("/api/host/git/diff", {
      params: {
        query: {
          repository_path: repository,
          path: "tracked.txt",
          comparison: "staged",
        },
      },
    }),
  );
  const unstaged = await result(
    transport.client.GET("/api/host/git/diff", {
      params: {
        query: {
          repository_path: repository,
          path: "tracked.txt",
          comparison: "unstaged",
        },
      },
    }),
  );
  expect(staged.text).toContain("+staged");
  expect(unstaged.text).toContain("+worktree");
  const gitCapture = await captureSource(
    transport,
    threadId,
    { diff: unstaged },
    { start_line: 1, end_line: 3 },
  );
  expect(gitCapture.attachment.source).toMatchObject({
    kind: "git_diff",
    comparison: "unstaged",
    revision: unstaged.revision,
    start_line: 1,
    end_line: 3,
  });
  const sourcePath = joinPath(repository, "tracked.txt");
  const source = await read(sourcePath);
  const access = await fileTransfer(
    transport,
    sourcePath,
    source.entry.revision,
    "attachment",
  );
  const range = await fetch(new URL(access.url, app.origin), {
    headers: { Range: "bytes=-5" },
    signal: app.signal,
  });
  expect(range.status).toBe(206);
  expect(range.headers.get("content-range")).toBe("bytes 4-8/9");
  expect(new Uint8Array(await range.arrayBuffer())).toEqual(
    new TextEncoder().encode("tree\n"),
  );
  const fileCapture = await captureSource(transport, threadId, {
    file: source,
  });
  await result(
    transport.client.PUT("/api/host/files/text", {
      body: {
        path: sourcePath,
        text: "changed after capture\n",
        expected_revision: source.entry.revision,
      },
    }),
  );
  await expect(
    captureSource(transport, threadId, { diff: unstaged }),
  ).rejects.toMatchObject({ status: 409 });
  const a = new ThreadDraft(),
    b = new ThreadDraft();
  const first = a.connect(transport, threadId, () => {}),
    second = b.connect(transport, threadId, () => {});
  try {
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
    for (const [capture, text] of [
      [fileCapture, "worktree\n"],
      [gitCapture, unstaged.text!.split("\n").slice(0, 3).join("\n") + "\n"],
    ] as const) {
      const response = await transport.fetch(
        `/api/threads/${threadId}/attachments/${capture.attachment.attachment_id}`,
      );
      expect(await response.text()).toBe(text);
    }
    await waitForState(
      app.signal,
      () => values(b.doc).attachment_ids.length === 0,
    );
  } finally {
    first.close();
    second.close();
    a.doc.destroy();
    b.doc.destroy();
  }
});
