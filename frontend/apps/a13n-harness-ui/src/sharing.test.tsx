// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import {
  focusManager,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import { createTransport, type Schema } from "./transport/client";
import { TransportContext } from "./transport/context";
import { canShareThread, SharePanel } from "./sharing";
import { i18n } from "./i18n";

const disposals: (() => void)[] = [];
beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(async () => {
  cleanup();
  disposals.splice(0).forEach((dispose) => dispose());
  vi.unstubAllGlobals();
  vi.useRealTimers();
  focusManager.setFocused(undefined);
  await i18n.changeLanguage("en");
});

function renderSharing({
  failCreate = false,
  failList = false,
  failRevoke = false,
  holdMethod,
  initialGrants = [],
  expiryOffsets = [],
  createdExpiry = 86_400_000,
  threadId = "thread-one",
  projectId = "project-one",
  projectName = "Design studio",
  role = "ordinary",
}: {
  failCreate?: boolean;
  failList?: boolean;
  failRevoke?: boolean;
  holdMethod?: "POST" | "PATCH" | "DELETE" | "thread";
  initialGrants?: string[];
  expiryOffsets?: (number | null)[];
  createdExpiry?: number;
  threadId?: string | null;
  projectId?: string | null;
  projectName?: string;
  role?: "ordinary" | "coordinator" | "worker";
} = {}) {
  let release!: () => void;
  const pending = new Promise<void>((resolve) => {
    release = resolve;
  });
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  Object.defineProperty(Element.prototype, "getAnimations", {
    configurable: true,
    value: () => [],
  });
  const user = userEvent.setup();
  const clipboard = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: clipboard },
  });
  const writes: { method: string; body?: unknown }[] = [];
  const time = Date.now();
  const template = {
    share_id: "share-test",
    scope: "thread",
    target_id: "thread-one",
    permission: "view",
    created_at: new Date(time).toISOString(),
    expires_at: new Date(time + createdExpiry).toISOString(),
  };
  const grants = new Map(
    initialGrants.map((share_id, index) => {
      const offset = expiryOffsets[index];
      return [
        share_id,
        {
          ...template,
          share_id,
          expires_at:
            offset === null
              ? null
              : new Date(time + (offset ?? createdExpiry)).toISOString(),
        },
      ];
    }),
  );
  let postCount = 0;
  const reads: Request[] = [];
  let nextRead: { start: () => void; done: Promise<void> } | undefined;
  const holdNextRead = () => {
    let start!: () => void;
    let complete!: () => void;
    const started = new Promise<void>((resolve) => {
      start = resolve;
    });
    const done = new Promise<void>((resolve) => {
      complete = resolve;
    });
    nextRead = { start, done };
    return { started, complete };
  };
  let revokeFailed = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      const json = (value: unknown) =>
        new Response(JSON.stringify(value), {
          headers: { "Content-Type": "application/json" },
        });
      if (request.method !== "GET")
        writes.push({
          method: request.method,
          body:
            request.method === "DELETE"
              ? undefined
              : await request.clone().json(),
        });
      if (request.method === holdMethod) await pending;
      if (path === "/api/threads/thread-one") {
        if (holdMethod === "thread") await pending;
        return json({ thread: { thread_id: "thread-one", role } });
      }
      if (path === "/api/setup") return json({});
      if (path === "/api/projects")
        return json([{ project_id: "project-one", name: projectName }]);
      if (request.method === "POST") {
        if (failCreate) throw new TypeError("Connection interrupted");
        const body = await request.json();
        postCount++;
        const grant = {
          ...template,
          share_id:
            postCount === 1 ? template.share_id : `share-test-${postCount}`,
          scope: body.scope,
          target_id: body.target_id,
          permission: body.permission,
          expires_at: body.lifetime_hours === null ? null : template.expires_at,
        };
        grants.set(grant.share_id, grant);
        return json({ grant, key: "test-link-key" });
      }
      const id = path.split("/").at(-1)!;
      if (request.method === "PATCH") {
        const grant = {
          ...grants.get(id)!,
          permission: (await request.json()).permission,
        };
        grants.set(id, grant);
        return json(grant);
      }
      if (request.method === "DELETE") {
        if (failRevoke && !revokeFailed) {
          revokeFailed = true;
          return new Response(
            JSON.stringify({ error: { message: "Could not revoke" } }),
            {
              status: 400,
              headers: { "Content-Type": "application/json" },
            },
          );
        }
        grants.delete(id);
        return new Response(null, { status: 204 });
      }
      if (path === "/api/shares") {
        reads.push(request);
        if (failList)
          return new Response(JSON.stringify({ error: { message: "Share" } }), {
            status: 400,
            headers: { "Content-Type": "application/json" },
          });
        const query = new URL(request.url).searchParams;
        const rows = [...grants.values()].filter(
          (grant) =>
            grant.scope === query.get("scope") &&
            grant.target_id === query.get("target_id"),
        );
        const held = nextRead;
        nextRead = undefined;
        if (held) {
          held.start();
          await held.done;
        }
        return json(rows);
      }
      throw new Error(path);
    }),
  );
  const transport = createTransport("test-owner", vi.fn());
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 15_000 } },
  });
  disposals.push(() => {
    transport.close();
    queries.clear();
  });
  function ShareHarness() {
    const [open, setOpen] = useState(true);
    return (
      <>
        <button type="button" onClick={() => setOpen(true)}>
          Open dialog
        </button>
        <SharePanel
          open={open}
          onClose={() => setOpen(false)}
          threadId={threadId ?? undefined}
          projectId={projectId}
        />
      </>
    );
  }
  render(
    <QueryClientProvider client={queries}>
      <TransportContext value={transport}>
        <ShareHarness />
      </TransportContext>
    </QueryClientProvider>,
  );
  return {
    writes,
    clipboard,
    user,
    release,
    reads,
    holdNextRead,
    grants,
    queries,
    setFailList: (value: boolean) => {
      failList = value;
    },
  };
}

it("creates only on request, copies the issued link, saves permission and revokes", async () => {
  const { writes, clipboard, user } = renderSharing();
  await screen.findByText("Manage links - 0");
  expect(writes).toEqual([]);
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Create link" })).toHaveProperty(
      "disabled",
      false,
    ),
  );
  fireEvent.click(screen.getByRole("button", { name: "Create link" }));
  const link = await screen.findByRole("textbox", { name: "Sharing link" });
  expect((link as HTMLInputElement).value).toContain(
    "/share/share-test#key=test-link-key",
  );
  expect(writes).toEqual([
    {
      method: "POST",
      body: {
        scope: "thread",
        target_id: "thread-one",
        permission: "view",
        lifetime_hours: 24,
      },
    },
  ]);
  expect(screen.queryByRole("combobox", { name: "Include" })).toBeNull();
  expect(screen.queryByRole("combobox", { name: "Link access" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Copy link" }));
  await screen.findByRole("button", { name: "Copied" });
  expect(clipboard).toHaveBeenCalledWith((link as HTMLInputElement).value);
  fireEvent.click(screen.getByText("Manage links - 1"));
  await user.click(screen.getByRole("combobox", { name: "Permission" }));
  await user.click(
    await screen.findByRole("option", { name: "Send messages" }),
  );
  expect(writes).toHaveLength(1);
  await screen.findByText(/Share only with people you trust/);
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(
      within(screen.getByRole("region", { name: "Link sharing" })).getByText(
        "Send messages",
      ),
    ).toBeTruthy(),
  );
  expect(writes[1]).toEqual({
    method: "PATCH",
    body: { permission: "prompt" },
  });
  await user.click(screen.getByRole("button", { name: "Revoke" }));
  const confirm = await screen.findByText("Revoke this link?");
  expect(writes).toHaveLength(2);
  expect(screen.getByRole("button", { name: "Cancel" })).toBe(
    document.activeElement,
  );
  await user.click(
    within(confirm.closest("li")!).getByRole("button", { name: "Revoke" }),
  );
  await screen.findByText("Manage links - 0");
  expect(screen.queryByRole("textbox", { name: "Sharing link" })).toBeNull();
  expect(writes[2].method).toBe("DELETE");
  await user.click(screen.getByRole("button", { name: "Create link" }));
  await screen.findByRole("button", { name: "Copy link" });
  expect(screen.queryByRole("button", { name: "Copied" })).toBeNull();
  expect(writes).toHaveLength(4);
});

it("sets Project access and expiry, preserves the link on copy failure and resets for another link", async () => {
  const { writes, clipboard, user } = renderSharing();
  await screen.findByText("Manage links - 0");
  await user.click(screen.getByRole("combobox", { name: "Include" }));
  await user.click(
    await screen.findByRole("option", {
      name: "All threads in Design studio",
    }),
  );
  await user.click(screen.getByRole("combobox", { name: "Link access" }));
  await user.click(
    await screen.findByRole("option", { name: "Send messages" }),
  );
  expect(
    screen.getByText(
      /People can send messages using your agent’s tools and access/,
    ),
  ).toBeTruthy();
  expect(screen.getByText(/They can also start new threads/)).toBeTruthy();
  await user.click(screen.getByRole("combobox", { name: "Expires after" }));
  await user.click(await screen.findByRole("option", { name: "7 days" }));
  expect(writes).toEqual([]);
  await user.click(screen.getByRole("button", { name: "Create link" }));
  const link = await screen.findByRole("textbox", { name: "Sharing link" });
  expect(writes).toEqual([
    {
      method: "POST",
      body: {
        scope: "project",
        target_id: "project-one",
        permission: "prompt",
        lifetime_hours: 168,
      },
    },
  ]);
  clipboard.mockRejectedValueOnce(new Error("Clipboard unavailable"));
  await user.click(screen.getByRole("button", { name: "Copy link" }));
  await screen.findByText(/copy it manually/);
  expect((link as HTMLInputElement).value).toContain("#key=test-link-key");
  await user.click(screen.getByRole("button", { name: "Copy link" }));
  await screen.findByRole("button", { name: "Copied" });
  expect(writes).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "New link" }));
  expect(screen.queryByRole("textbox", { name: "Sharing link" })).toBeNull();
  expect(screen.queryByText(/copy it manually/)).toBeNull();
  expect(screen.getByRole("combobox", { name: "Include" })).toBeTruthy();
  expect(writes).toHaveLength(1);
});

it("creates and copies a link with no expiry and shows it in management", async () => {
  const { clipboard, user, writes } = renderSharing();
  await user.click(screen.getByRole("combobox", { name: "Expires after" }));
  await user.click(
    await screen.findByRole("option", { name: "Never expires" }),
  );
  await user.click(screen.getByRole("button", { name: "Create link" }));
  const link = await screen.findByRole<HTMLInputElement>("textbox", {
    name: "Sharing link",
  });
  expect(writes).toEqual([
    {
      method: "POST",
      body: {
        scope: "thread",
        target_id: "thread-one",
        permission: "view",
        lifetime_hours: null,
      },
    },
  ]);
  expect(
    within(screen.getByRole("region", { name: "Link sharing" })).getByText(
      "Never expires",
    ),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Copy link" }));
  await screen.findByRole("button", { name: "Copied" });
  expect(clipboard).toHaveBeenCalledWith(link.value);
  await user.click(screen.getByRole("button", { name: "Manage links - 1" }));
  expect(
    within(screen.getByRole("listitem")).getByText("Never expires"),
  ).toBeTruthy();
});

it("keeps grant management available after an unknown creation outcome without retrying", async () => {
  const { writes, user } = renderSharing({ failCreate: true });
  await screen.findByText("Manage links - 0");
  await user.click(screen.getByRole("button", { name: "Create link" }));
  await screen.findByText(/The link may already exist/);
  expect(screen.getByText("Manage links - 0")).toBeTruthy();
  expect(screen.queryByRole("textbox", { name: "Sharing link" })).toBeNull();
  expect(writes).toHaveLength(1);
  const calls = vi.mocked(fetch).mock.calls.length;
  await act(() => i18n.changeLanguage("zh-CN"));
  expect(screen.getByRole("dialog", { name: "分享" })).toBeTruthy();
  expect(screen.getByText(/链接可能已创建/)).toBeTruthy();
  expect(
    screen.getByText("无法连接服务器。请检查网络连接后重试。"),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "管理链接 - 0" }));
  expect(screen.getByText("此 Thread 暂无分享链接。")).toBeTruthy();
  expect(vi.mocked(fetch).mock.calls).toHaveLength(calls);
  expect(writes).toHaveLength(1);
});

it("explains Coordinator scope and prompt authority without changing the grant schema", async () => {
  const { user, writes } = renderSharing({ role: "coordinator" });
  await screen.findByText("This thread & its workers");
  expect(screen.getByText(/including new ones/)).toBeTruthy();
  await user.click(screen.getByRole("combobox", { name: "Link access" }));
  await user.click(
    await screen.findByRole("option", { name: "Send messages" }),
  );
  expect(
    screen.getByText(/send messages to this Coordinator and its workers/),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Create link" }));
  await screen.findByRole("textbox", { name: "Sharing link" });
  expect(writes).toEqual([
    {
      method: "POST",
      body: {
        scope: "thread",
        target_id: "thread-one",
        permission: "prompt",
        lifetime_hours: 24,
      },
    },
  ]);
});

it("waits for the chat role and exposes the prompt warning as a field description", async () => {
  const { user, writes, release } = renderSharing({
    role: "coordinator",
    holdMethod: "thread",
    projectId: null,
  });
  await screen.findByText("Manage links - 0");
  expect(screen.queryByRole("combobox", { name: "Include" })).toBeNull();
  await user.click(screen.getByRole("combobox", { name: "Link access" }));
  await user.click(
    await screen.findByRole("option", { name: "Send messages" }),
  );
  const create = screen.getByRole("button", { name: "Create link" });
  expect((create as HTMLButtonElement).disabled).toBe(true);
  await user.click(create);
  expect(writes).toEqual([]);
  await act(async () => release());
  expect(await screen.findByText("This thread & its workers")).toBeTruthy();
  expect(
    screen.getByRole("combobox", {
      name: "Link access",
      description: /Coordinator and its workers/,
    }),
  ).toBeTruthy();
  await user.click(create);
  const copy = await screen.findByRole("button", { name: "Copy link" });
  expect(document.activeElement).toBe(copy);
  const url = screen.getByRole<HTMLInputElement>("textbox", {
    name: "Sharing link",
  }).value;
  const preview = screen.getByRole<HTMLAnchorElement>("link", {
    name: "Open shared view",
  });
  expect(preview.href).toBe(url);
  expect(preview.target).toBe("_blank");
  expect(url.endsWith("#key=test-link-key")).toBe(true);
  await user.click(screen.getByRole("button", { name: "New link" }));
  const access = await screen.findByRole("combobox", { name: "Link access" });
  expect(document.activeElement).toBe(access);
  expect(access.textContent).toContain("Send messages");
  expect(writes).toHaveLength(1);
});

it("never displays a late creation result after closing and reopening the dialog", async () => {
  const { user, writes, release } = renderSharing({ holdMethod: "POST" });
  const create = screen.getByRole<HTMLButtonElement>("button", {
    name: "Create link",
  });
  await waitFor(() => expect(create.disabled).toBe(false));
  await user.click(create);
  await waitFor(() => expect(writes).toHaveLength(1));
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await user.click(screen.getByRole("button", { name: "Open dialog" }));
  await screen.findByRole("button", { name: "Create link" });
  await act(async () => release());
  const manage = await screen.findByRole("button", {
    name: "Manage links - 1",
  });
  await user.click(manage);
  expect(screen.queryByRole("textbox", { name: "Sharing link" })).toBeNull();
  expect(screen.queryByText("Just created")).toBeNull();
  expect(writes).toHaveLength(1);
});

it("keeps unsaved permissions and distinguishes links created in the same minute", async () => {
  const { user, writes } = renderSharing({
    initialGrants: ["share-first001", "share-second02"],
    failRevoke: true,
  });
  const create = screen.getByRole<HTMLButtonElement>("button", {
    name: "Create link",
  });
  await waitFor(() => expect(create.disabled).toBe(false));
  await user.click(create);
  await screen.findByRole("heading", { name: "Link created" });
  const manage = await screen.findByRole("button", {
    name: "Manage links - 3",
  });
  await user.click(manage);
  const region = document.getElementById(
    manage.getAttribute("aria-controls")!,
  )!;
  expect(manage.getAttribute("aria-expanded")).toBe("true");
  expect(manage.nextElementSibling).toBe(region);
  const [first, second, justCreated] = within(region).getAllByRole("listitem");
  expect(first.textContent).toContain("first001");
  expect(second.textContent).toContain("second02");
  expect(within(justCreated).getByText("Just created")).toBeTruthy();
  const permission = within(first).getByRole("combobox");
  await user.click(permission);
  await user.click(
    await screen.findByRole("option", { name: "Send messages" }),
  );
  expect(
    within(first).getByRole("combobox", {
      description: /Share only with people you trust/,
    }),
  ).toBe(permission);
  await user.click(within(first).getByRole("button", { name: "Revoke" }));
  expect(document.activeElement).toBe(
    within(first).getByRole("button", { name: "Cancel" }),
  );
  await user.click(within(second).getByRole("button", { name: "Revoke" }));
  expect(within(first).queryByText("Revoke this link?")).toBeNull();
  expect(within(first).getByRole("button", { name: "Save" })).toBeTruthy();
  await user.click(manage);
  await user.click(manage);
  expect(within(region).queryByText("Revoke this link?")).toBeNull();
  expect(within(first).getByRole("button", { name: "Save" })).toBeTruthy();
  expect(writes).toHaveLength(1);
  await user.click(within(second).getByRole("button", { name: "Revoke" }));
  await user.click(within(second).getByRole("button", { name: "Cancel" }));
  expect(document.activeElement).toBe(
    within(second).getByRole("button", { name: "Revoke" }),
  );
  await user.click(within(second).getByRole("button", { name: "Revoke" }));
  await user.click(
    within(second).getByRole("button", {
      name: "Revoke",
      description: /lose access/,
    }),
  );
  expect(await within(second).findByRole("alert")).toBeTruthy();
  await user.click(
    within(second).getByRole("button", {
      name: "Revoke",
      description: /lose access/,
    }),
  );
  await screen.findByRole("button", { name: "Manage links - 2" });
  await waitFor(() =>
    expect(document.activeElement).toBe(
      within(justCreated).getByRole("combobox"),
    ),
  );
  expect(screen.getByRole("textbox", { name: "Sharing link" })).toBeTruthy();
  expect(writes.map((write) => write.method)).toEqual([
    "POST",
    "DELETE",
    "DELETE",
  ]);
});

it("does not clear a newer link when an earlier link's revocation completes", async () => {
  const { user, release, writes } = renderSharing({ holdMethod: "DELETE" });
  const create = screen.getByRole<HTMLButtonElement>("button", {
    name: "Create link",
  });
  await waitFor(() => expect(create.disabled).toBe(false));
  await user.click(create);
  await user.click(
    await screen.findByRole("button", { name: "Manage links - 1" }),
  );
  await user.click(screen.getByRole("button", { name: "Revoke" }));
  await user.click(
    screen.getByRole("button", { name: "Revoke", description: /lose access/ }),
  );
  await waitFor(() => expect(writes).toHaveLength(2));
  await user.click(screen.getByRole("button", { name: "New link" }));
  await user.click(screen.getByRole("button", { name: "Create link" }));
  const newLink = await screen.findByRole<HTMLInputElement>("textbox", {
    name: "Sharing link",
  });
  expect(newLink.value).toContain("/share/share-test-2#key=");
  await screen.findByRole("button", { name: "Manage links - 2" });
  await act(async () => release());
  await screen.findByRole("button", { name: "Manage links - 1" });
  expect(screen.getByRole("textbox", { name: "Sharing link" })).toBe(newLink);
  expect(writes.map((write) => write.method)).toEqual([
    "POST",
    "DELETE",
    "POST",
  ]);
});

it("excludes both hidden and visible App Threads from Thread sharing", () => {
  const thread = {
    thread_id: "thread-one",
    configuration: { agent_source: { kind: "agent" } },
  } as Schema<"ThreadSummary">;
  expect(canShareThread(thread)).toBe(true);
  for (const hidden of [false, true]) {
    expect(canShareThread({ ...thread, app_id: "fixture", hidden })).toBe(
      false,
    );
  }
  expect(canShareThread({ ...thread, memory_scope: "global" })).toBe(false);
  expect(canShareThread({ ...thread, thread_id: "thread_bot" })).toBe(false);
});

function refocusWindow() {
  return act(async () => {
    focusManager.setFocused(false);
    focusManager.setFocused(true);
  });
}

it("cancels a pre-create read, keeps the issued key on refresh failure, and retires it after confirmed omission", async () => {
  const { reads, holdNextRead, setFailList, grants, queries } = renderSharing();
  await screen.findByRole("button", { name: "Manage links - 0" });
  const delayed = holdNextRead();
  await refocusWindow();
  await delayed.started;
  const slowRead = reads.at(-1)!;
  setFailList(true);
  fireEvent.click(screen.getByRole("button", { name: "Create link" }));
  const link = await screen.findByRole("textbox", { name: "Sharing link" });
  await screen.findByRole("button", { name: "Manage links - 1" });
  expect(slowRead.signal.aborted).toBe(true);
  await act(async () => delayed.complete());
  expect(
    JSON.stringify(queries.getQueriesData({ queryKey: ["shares"] })),
  ).not.toContain("test-link-key");
  fireEvent.click(screen.getByRole("button", { name: "Manage links - 1" }));
  await screen.findByRole("button", { name: "Retry" });
  expect(screen.getByRole("textbox", { name: "Sharing link" })).toBe(link);

  setFailList(false);
  grants.delete("share-test");
  await refocusWindow();
  await screen.findByRole("button", { name: "Manage links - 0" });
  expect(screen.queryByRole("textbox", { name: "Sharing link" })).toBeNull();
});

async function advanceExpiryTime(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

it("uses successive expiry reads to retire grants confirmed absent by the server", async () => {
  vi.useFakeTimers();
  const { grants, reads } = renderSharing({
    initialGrants: ["older-link", "nonexpiring-link"],
    expiryOffsets: [1_000, null],
    createdExpiry: 2_000,
  });
  await advanceExpiryTime(100);
  fireEvent.click(screen.getByRole("button", { name: "Create link" }));
  await advanceExpiryTime(100);
  expect(screen.getByRole("button", { name: "Manage links - 3" })).toBeTruthy();
  const beforeExpiry = reads.length;
  grants.delete("older-link");
  await advanceExpiryTime(850);
  expect(screen.getByRole("button", { name: "Manage links - 2" })).toBeTruthy();
  expect(reads).toHaveLength(beforeExpiry + 1);
  grants.delete("share-test");
  await advanceExpiryTime(1_000);
  expect(screen.getByRole("button", { name: "Manage links - 1" })).toBeTruthy();
  expect(screen.queryByRole("textbox", { name: "Sharing link" })).toBeNull();
  expect(reads).toHaveLength(beforeExpiry + 2);
  await advanceExpiryTime(10_000);
  expect(reads).toHaveLength(beforeExpiry + 2);
});

it("keeps a server-active grant revocable with a fast client clock, then retries a failed expiry read", async () => {
  vi.useFakeTimers();
  const { grants, reads, setFailList } = renderSharing({
    createdExpiry: -1_000,
  });
  await advanceExpiryTime(100);
  fireEvent.click(screen.getByRole("button", { name: "Create link" }));
  await advanceExpiryTime(100);
  await refocusWindow();
  await advanceExpiryTime(100);
  fireEvent.click(screen.getByRole("button", { name: "Manage links - 1" }));
  expect(screen.getByRole("button", { name: "Revoke" })).toBeTruthy();
  expect(screen.getByRole("textbox", { name: "Sharing link" })).toBeTruthy();

  setFailList(true);
  const beforeExpiry = reads.length;
  await advanceExpiryTime(4_000);
  expect(reads).toHaveLength(beforeExpiry);
  await advanceExpiryTime(1_000);
  expect(reads).toHaveLength(beforeExpiry + 1);
  expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Revoke" })).toBeTruthy();
  expect(screen.getByRole("textbox", { name: "Sharing link" })).toBeTruthy();

  setFailList(false);
  grants.delete("share-test");
  await advanceExpiryTime(4_000);
  expect(reads).toHaveLength(beforeExpiry + 1);
  await advanceExpiryTime(1_000);
  expect(reads).toHaveLength(beforeExpiry + 2);
  expect(screen.getByRole("button", { name: "Manage links - 0" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Revoke" })).toBeNull();
  expect(screen.queryByRole("textbox", { name: "Sharing link" })).toBeNull();
});

it("caps a far-future expiry timer when the client clock is far behind", async () => {
  vi.useFakeTimers();
  const day = 86_400_000;
  const { reads } = renderSharing({
    initialGrants: ["active-link"],
    expiryOffsets: [30 * day],
  });
  await advanceExpiryTime(1_000);
  expect(reads).toHaveLength(1);
  await advanceExpiryTime(day);
  expect(reads).toHaveLength(2);
  expect(screen.getByRole("button", { name: "Manage links - 1" })).toBeTruthy();
  await advanceExpiryTime(10_000);
  expect(reads).toHaveLength(2);
});
