import type { SubmissionAttempt } from "./submit-draft";
// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import * as Y from "yjs";
import { EditorView } from "@codemirror/view";
import { completionStatus } from "@codemirror/autocomplete";
import type { ComponentProps } from "react";
import { recordAudio } from "./dictation-audio";
import {
  Composer,
  ComposerDrafts,
  useDraft,
  submitDraft,
  submitContinuation,
} from "./composer";
import { OpenSideQuestion } from "./side";
import { ConversationTranscript } from "./transcript";
import { ThreadDraft, encode, values } from "./draft";
import { ConnectivityContext } from "../shell/connection";
import { ConnectivityStore } from "../transport/connectivity";
import { SendShortcutContext } from "./send-shortcut";
import { TransportContext } from "../transport/context";
import { observePrompts, promptSubmitted } from "../app-plugins/host-events";
import type { PromptSubmitted } from "../app-plugins/contract";
import {
  ApiError,
  isConnectionError,
  NetworkError,
  type Schema,
  type Transport,
} from "../transport/client";
vi.mock("./dictation-audio", () => ({
  recordAudio: vi.fn(),
  encodeAudio: async () => "recorded-audio",
}));

function MessageStream() {
  const draft = useDraft("thread-one");
  return (
    <section aria-label="Message stream">
      <ConversationTranscript
        entries={[]}
        blocks={[]}
        localInputs={draft.localInputs}
        threadId="thread-one"
      />
    </section>
  );
}

beforeEach(() => {
  // jsdom has no Web Animations implementation used by the modal viewport.
  Object.defineProperty(Element.prototype, "getAnimations", {
    configurable: true,
    value: () => [],
  });
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  Object.defineProperty(Range.prototype, "getClientRects", {
    configurable: true,
    value: () => [],
  });
  Object.defineProperty(Range.prototype, "getBoundingClientRect", {
    configurable: true,
    value: () => ({
      left: 0,
      top: 0,
      right: 0,
      bottom: 0,
      width: 0,
      height: 0,
    }),
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("reserves an upload before joining and resolves it after the initial draft identity arrives", async () => {
  const draft = new ThreadDraft();
  vi.spyOn(draft, "connect").mockReturnValue({
    presence: () => {},
    close: () => {},
  });
  let resolve!: (response: Response) => void;
  const request = new Promise<Response>((done) => {
    resolve = done;
  });
  const attachment = {
    attachment_id: "attachment-one",
    name: "notes.txt",
    size: 5,
    media_type: "text/plain",
  };
  const transport = {
    fetch: vi.fn().mockReturnValue(request),
    client: { GET: vi.fn().mockResolvedValue({ data: attachment }) },
  } as unknown as Transport;
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={query}>
      <TransportContext value={transport}>
        <ComposerDrafts value={new Map([["thread-one", draft]])}>
          <Composer
            threadId="thread-one"
            activity={{ state: "inactive" } as Schema<"RootActivityView">}
            profile={{ display_name: "Alice", color: "#2563eb" }}
            unauthorized={() => {}}
            reconcile={() => {}}
          />
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>,
  );
  fireEvent.change(view.container.querySelector('input[type="file"]')!, {
    target: {
      files: [new File(["notes"], "notes.txt", { type: "text/plain" })],
    },
  });
  await screen.findByRole("button", {
    name: "notes.txt - not ready",
  });
  expect(
    (
      screen.getByRole("button", {
        name: "Send",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  act(() => {
    draft.receive({
      draft_id: "draft-one",
      participant_id: "participant-one",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    });
    // Typing after the reserved token while upload is in flight is not replaced.
    draft.doc
      .getText("text")
      .insert(draft.doc.getText("text").length, " after");
    resolve(
      new Response(JSON.stringify(attachment), {
        headers: { "Content-Type": "application/json" },
      }),
    );
  });
  await screen.findByRole("button", { name: "notes.txt" });
  await waitFor(() =>
    expect(values(draft.doc)).toEqual({
      prompt: " after",
      attachment_ids: ["attachment-one"],
    }),
  );
  act(() =>
    draft.receive({
      draft_id: "draft-one",
      participant_id: "participant-one",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    }),
  );
  const captured = draft.capture();
  expect(captured.parts).toEqual([
    { attachment_id: "attachment-one" },
    " after",
  ]);
  captured.doc.destroy();
  query.clear();
});

it.each(["accepted", "unknown"] as const)(
  "preserves the next prompt when server consumption precedes an %s acknowledgement",
  async (outcome) => {
    const draft = new ThreadDraft();
    draft.doc.getText("text").insert(0, "Submitted");
    const receive = (doc: Y.Doc) =>
      draft.receive({
        draft_id: "draft-one",
        participant_id: "participant-one",
        participants: {},
        update_base64: encode(Y.encodeStateAsUpdate(doc)),
      });
    receive(draft.doc);
    const captured = draft.capture();
    let finish!: (value: object) => void;
    const POST = vi.fn(
      () =>
        new Promise<object>((resolve) => {
          finish = resolve;
        }),
    );
    const pending = submitDraft(
      draft,
      { client: { POST } } as unknown as Transport,
      "one",
      "send",
    );
    await waitFor(() => expect(POST).toHaveBeenCalledOnce());
    // Ordinary synchronization delivers server consumption before HTTP returns.
    captured.doc.getText("text").delete(0, captured.doc.getText("text").length);
    receive(captured.doc);
    expect(values(draft.doc).prompt).toBe("");
    expect(draft.submission.kind).toBe("pending");
    captured.doc.getText("text").insert(0, "Next prompt");
    receive(captured.doc);
    finish(
      outcome === "accepted"
        ? { data: { receipt_id: "receipt-one", thread_id: "one" } }
        : {},
    );
    await pending;
    expect(draft.submission.kind).toBe(outcome);
    expect(values(draft.doc).prompt).toBe("Next prompt");
    expect(POST).toHaveBeenCalledOnce();
    captured.doc.destroy();
    draft.doc.destroy();
  },
);

it.each(["accepted", "rejected", "unknown"] as const)(
  "steers ordered attachments and preserves uncaptured edits when %s",
  async (outcome) => {
    const draft = new ThreadDraft();
    vi.spyOn(draft, "connect").mockReturnValue({
      presence: () => {},
      close: () => {},
    });
    draft.doc.getText("text").insert(0, "before after");
    draft.addAttachment("attachment-image", 7);
    draft.receive({
      draft_id: "draft-one",
      participant_id: "participant-one",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    });
    const capture = draft.capture();
    const input = { parts: capture.parts, draft: capture.snapshot };
    capture.doc.destroy();
    const attachment = {
      attachment_id: "attachment-image",
      name: "image.png",
      size: 128 * 1024,
      media_type: "image/png",
    };
    let finish!: (value: unknown) => void;
    const request = new Promise((resolve) => {
      finish = resolve;
    });
    const post = vi.fn().mockReturnValue(request);
    const transport = {
      client: {
        GET: vi.fn().mockResolvedValue({ data: attachment }),
        POST: post,
      },
      fetch: vi.fn().mockResolvedValue(new Response(new Blob())),
    } as unknown as Transport;
    const query = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const view = render(
      <QueryClientProvider client={query}>
        <TransportContext value={transport}>
          <ComposerDrafts value={new Map([["thread-one", draft]])}>
            <MessageStream />
            <Composer
              threadId="thread-one"
              activity={
                {
                  state: "running",
                  receipt_id: "receipt-original",
                  available_actions: ["steer", "cancel"],
                } as Schema<"RootActivityView">
              }
              profile={{ display_name: "Alice", color: "#2563eb" }}
              unauthorized={() => {}}
              reconcile={() => {}}
            />
          </ComposerDrafts>
        </TransportContext>
      </QueryClientProvider>,
    );
    const button = screen.getByRole("button", {
      name: "Steer",
    }) as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(false));
    fireEvent.click(button);
    expect(post).toHaveBeenCalledWith("/api/operations/{receipt_id}/steer", {
      params: { path: { receipt_id: "receipt-original" } },
      body: { ...input, source_id: draft.localInputs.at(-1)!.id },
    });
    act(() => {
      draft.doc.getText("text").insert(0, "NEXT ");
      draft.addAttachment("attachment-next", 0);
      finish(
        outcome === "unknown"
          ? {}
          : {
              data: {
                receipt_id: "receipt-original",
                accepted: outcome === "accepted",
              },
            },
      );
    });
    expect(draft.localInputs.at(-1)?.state).toBe("pending");
    await waitFor(() => expect(draft.submission.kind).toBe(outcome));
    expect(draft.localInputs.at(-1)?.state).toBe(outcome);
    if (outcome === "accepted") {
      expect(screen.queryByRole("status")).toBeNull();
      expect(
        screen.getByRole("region", { name: "Message stream" }).textContent,
      ).toContain("before");
    }
    expect(values(draft.doc)).toEqual({
      prompt: outcome === "accepted" ? "NEXT " : "NEXT before after",
      attachment_ids:
        outcome === "accepted"
          ? ["attachment-next"]
          : ["attachment-next", "attachment-image"],
    });
    expect(post).toHaveBeenCalledTimes(1);
    view.unmount();
    query.clear();
  },
);

it("switches one action between Stop and Steer without cancelling from a submission shortcut", async () => {
  const draft = new ThreadDraft();
  vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
  draft.receive({
    draft_id: "draft",
    participant_id: "participant",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  const post = vi
    .fn()
    .mockResolvedValue({ data: { receipt_id: "current", accepted: true } });
  const get = vi.fn().mockResolvedValue({
    data: {
      receipt: { receipt_id: "current", thread_id: "one" },
      status: "running",
    },
  });
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={query}>
      <TransportContext
        value={{ client: { POST: post, GET: get } } as unknown as Transport}
      >
        <ComposerDrafts value={new Map([["one", draft]])}>
          <Composer
            threadId="one"
            activity={{
              state: "running",
              receipt_id: "current",
              available_actions: ["steer", "cancel"],
            }}
            profile={{ display_name: "Test", color: "#000000" }}
            unauthorized={() => {}}
            reconcile={() => {}}
          />
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>,
  );
  const editor = screen.getByRole("textbox", { name: "Shared prompt" });
  expect(screen.getAllByRole("button", { name: "Stop" })).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "Send" })).toBeNull();
  fireEvent.keyDown(editor, { key: "Enter", ctrlKey: true });
  expect(post).not.toHaveBeenCalled();
  act(() => draft.doc.getText("text").insert(0, "Change direction"));
  expect(screen.getAllByRole("button", { name: "Steer" })).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  act(() =>
    draft.doc.getText("text").delete(0, draft.doc.getText("text").length),
  );
  let attachmentKey!: string;
  act(() => {
    attachmentKey = draft.addAttachment("pending");
  });
  expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  expect(
    (screen.getByRole("button", { name: "Steer" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  act(() => draft.removeAttachment(attachmentKey));
  act(() => draft.doc.getText("text").insert(0, " \n "));
  expect(screen.queryByRole("button", { name: "Steer" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith("/api/operations/{receipt_id}/cancel", {
      params: { path: { receipt_id: "current" } },
      signal: expect.any(AbortSignal),
    }),
  );
  await waitFor(() =>
    expect(screen.getByRole("status").textContent).toContain("Stopping"),
  );
  expect(
    (screen.getByRole("button", { name: "Stopping" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  act(() => draft.doc.getText("text").insert(0, "Next instruction"));
  expect(screen.queryByRole("button", { name: "Stopping" })).toBeNull();
  expect(
    (screen.getByRole("button", { name: "Steer" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  fireEvent.keyDown(editor, { key: "Enter" });
  expect(post).toHaveBeenCalledTimes(1);
  act(() =>
    draft.doc.getText("text").delete(0, draft.doc.getText("text").length),
  );
  expect(screen.getAllByRole("button", { name: "Stopping" })).toHaveLength(1);
  view.unmount();
  query.clear();
});

it.each([false, true])(
  "owns submission while waiting for synchronization (cancelled: %s)",
  async (cancelled) => {
    const draft = new ThreadDraft();
    vi.spyOn(draft, "connect").mockReturnValue({
      presence: () => {},
      close: () => {},
    });
    const acknowledge = () =>
      draft.receive({
        draft_id: "draft-one",
        participant_id: "person",
        participants: {},
        update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
      });
    acknowledge();
    const post = vi.fn().mockResolvedValue({
      data: { receipt_id: "receipt-one", thread_id: "thread-one" },
    });
    const transport = { client: { POST: post } } as unknown as Transport;
    const query = new QueryClient();
    const view = render(
      <QueryClientProvider client={query}>
        <TransportContext value={transport}>
          <ComposerDrafts value={new Map([["thread-one", draft]])}>
            <Composer
              threadId="thread-one"
              activity={{ state: "inactive" } as Schema<"RootActivityView">}
              profile={{ display_name: "Alice", color: "#000000" }}
              unauthorized={() => {}}
              reconcile={() => {}}
            />
          </ComposerDrafts>
        </TransportContext>
      </QueryClientProvider>,
    );
    act(() => draft.doc.getText("text").insert(0, "hello"));
    const button = screen.getByRole("button", {
      name: "Send",
    }) as HTMLButtonElement;
    expect(draft.synchronized).toBe(false);
    expect(button.disabled).toBe(false);
    act(acknowledge);
    act(() => draft.doc.getText("text").insert(5, " again"));
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    await act(() => submitContinuation(draft, transport, "thread-one"));
    expect(draft.submission.kind).toBe("pending");
    expect(post).not.toHaveBeenCalled();
    if (cancelled) {
      view.unmount();
      await waitFor(() => expect(draft.submission.kind).toBe("rejected"));
      acknowledge();
      expect(post).not.toHaveBeenCalled();
      expect(values(draft.doc).prompt).toBe("hello again");
      query.clear();
      return;
    }
    expect(
      (screen.getByRole("button", { name: "Submitting" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    act(acknowledge);
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0][1].body.parts).toEqual(["hello again"]);
    await waitFor(() => expect(values(draft.doc).prompt).toBe(""));
    view.unmount();
    query.clear();
  },
);

it.each([
  [
    "unknown delivery",
    { receipt_id: "r", accepted: false, delivery: "unknown" },
    "unknown",
  ],
  ["rejection", { receipt_id: "r", accepted: false }, "rejected"],
  ["mismatched receipt", { receipt_id: "other", accepted: true }, "unknown"],
  ["lost response", null, "unknown"],
] as const)(
  "retains the draft after a steer with %s",
  async (_, response, outcome) => {
    const draft = new ThreadDraft();
    draft.doc.getText("text").insert(0, "keep this");
    draft.status = "Connected";
    draft.receive({
      draft_id: "d",
      participant_id: "p",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    });
    const POST = vi.fn().mockImplementation(async () => {
      if (!response) throw new TypeError("connection lost");
      return { data: response };
    });
    const transport = { client: { POST } } as unknown as Transport;
    expect(
      await submitDraft(draft, transport, "thread-one", "steer", {
        receipt: "r",
        preview: "accepted",
      }),
    ).toBe(false);
    expect(POST).toHaveBeenCalledOnce();
    expect(values(draft.doc).prompt).toBe("keep this");
    expect(draft.submission.kind).toBe(outcome);
    if (outcome === "unknown") {
      const source = POST.mock.calls[0][1].body.source_id;
      expect(draft.submission).toMatchObject({
        receipt: "r",
        sourceId: source,
      });
      draft.confirmSubmission(new Set(["other"]));
      expect(draft.submission.kind).toBe("unknown");
      draft.confirmSubmission(new Set([source]));
      expect(draft.submission.kind).toBe("idle");
    }
    draft.doc.destroy();
  },
);

it("uses distinct source identities for consecutive steering of one receipt and keeps previews out of shared state", async () => {
  const draft = new ThreadDraft();
  const POST = vi.fn().mockResolvedValue({
    data: { receipt_id: "same-receipt", accepted: true },
  });
  const transport = { client: { POST } } as unknown as Transport;
  for (let index = 0; index < 2; index++) {
    draft.doc.getText("text").insert(0, "same instruction");
    draft.status = "Connected";
    draft.receive({
      draft_id: "draft-one",
      participant_id: "participant-one",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    });
    await submitDraft(draft, transport, "thread-one", "steer", {
      receipt: "same-receipt",
    });
  }
  expect(POST).toHaveBeenCalledTimes(2);
  const ids = POST.mock.calls.map((call) => call[1].body.source_id);
  expect(ids[0]).toMatch(/^input_[0-9a-f]{32}$/);
  expect(ids[1]).not.toBe(ids[0]);
  expect(draft.localInputs.map((input) => input.id)).toEqual(ids);
  expect(values(draft.doc).prompt).toBe("");
  expect(JSON.stringify(draft.doc.toJSON())).not.toContain(ids[0]);
  draft.doc.destroy();
});

it("submits captured skill references for steer without legacy settings (speed ultrafast) and preserves later edits", async () => {
  const draft = new ThreadDraft();
  draft.optionsDoc.getMap("options").set("model", {
    thinking: false,
    fast: "ultrafast",
    reasoning_mode: "standard",
  });
  draft.optionsDoc.getMap("options").set("environment", {
    environment_profile_id: "environment-sandbox",
    local_roots: ["/work/selected"],
    environment_bindings: [],
    default_environment: "workspace",
  });
  draft.doc.getText("text").insert(0, "Use $review $review $unknown");
  draft.status = "Connected";
  draft.receive({
    draft_id: "draft-one",
    participant_id: "participant-one",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  const POST = vi.fn().mockResolvedValue({
    data: {
      receipt_id: "receipt",
      thread_id: "thread-one",
      accepted: true,
    },
  });
  const catalog: Schema<"SkillCatalogView"> = {
    catalog_id: "a".repeat(64),
    context_kind: "idle",
    items: [
      {
        item_id: "b".repeat(64),
        name: "review",
        description: "Review",
        source_id: "project",
        alias: "workspace",
        logical_path: ".agents/skills/review",
      },
    ],
  };
  await submitDraft(
    draft,
    { client: { POST } } as unknown as Transport,
    "thread-one",
    "steer",
    {
      receipt: "receipt",
      loadSkills: async () => {
        draft.optionsDoc.getMap("options").set("model", {
          thinking: "high",
          fast: true,
          reasoning_mode: "pro",
        });
        draft.optionsDoc.getMap("options").set("environment", {
          environment_profile_id: "environment-native",
          local_roots: [],
        });
        draft.doc
          .getText("text")
          .insert(draft.doc.getText("text").length, " later");
        return catalog;
      },
    },
  );
  expect(POST.mock.calls[0][1].body.skill_references).toEqual([
    {
      catalog_id: catalog.catalog_id,
      item_id: catalog.items[0].item_id,
      name: "review",
    },
  ]);
  expect(POST.mock.calls[0][1].body.parts).toEqual([
    "Use $review $review $unknown",
  ]);
  for (const key of ["thinking", "fast", "reasoning_mode", "environment"])
    expect(POST.mock.calls[0][1].body).not.toHaveProperty(key);
  expect(values(draft.doc).prompt).toBe(" later");
});

const skillsPreparingError = new ApiError(
  "The Run's Skill catalog is still preparing.",
  409,
  "skill_catalog_preparing",
);

const reviewSkillCatalog = {
  catalog_id: "catalog",
  context_kind: "active",
  items: [
    {
      item_id: "review-item",
      name: "review",
      description: "Review carefully",
      source_id: "project",
      alias: "workspace",
      logical_path: ".agents/skills/review",
    },
  ],
} satisfies Schema<"SkillCatalogView">;

function renderSkillComposer(
  GET: ReturnType<typeof vi.fn>,
  initialActivity: Schema<"RootActivityView">,
  POST = vi.fn(),
  prompt = "",
  props: Partial<ComponentProps<typeof Composer>> = {},
) {
  const makeDraft = (text: string) => {
    const draft = new ThreadDraft();
    draft.doc.getText("text").insert(0, text);
    vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
    draft.receive({
      draft_id: "draft-one",
      participant_id: "participant-one",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    });
    return draft;
  };
  const draft = makeDraft(prompt);
  const drafts = new Map([
    ["thread-one", draft],
    ["thread-two", makeDraft("")],
  ]);
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const transport = { client: { GET, POST } } as unknown as Transport;
  const composer = (activity: Schema<"RootActivityView">, threadId: string) => (
    <QueryClientProvider client={query}>
      <TransportContext value={transport}>
        <ComposerDrafts value={drafts}>
          <Composer
            threadId={threadId}
            activity={activity}
            externalAgent
            profile={{ display_name: "Alice", color: "#2563eb" }}
            unauthorized={() => {}}
            reconcile={() => {}}
            {...props}
          />
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>
  );
  const view = render(composer(initialActivity, "thread-one"));
  const editor = () =>
    EditorView.findFromDOM(view.container.querySelector(".cm-editor")!)!;
  return {
    draft,
    editor,
    update: (activity: Schema<"RootActivityView">, threadId = "thread-one") =>
      view.rerender(composer(activity, threadId)),
    typeSkillTrigger: () =>
      act(() => {
        const active = editor();
        active.focus();
        const end = active.state.doc.length;
        const insert = end ? " $" : "$";
        active.dispatch({
          changes: { from: end, insert },
          selection: { anchor: end + insert.length },
          userEvent: "input.type",
        });
      }),
  };
}

function editComposer(
  view: EditorView,
  text: string,
  position: number,
  userEvent = "input.type",
) {
  act(() =>
    view.dispatch({
      changes: { from: position, insert: text },
      selection: { anchor: position + text.length },
      userEvent,
    }),
  );
}

it("stages Goal when the owner types a space after /goal, preserving the text and caret", async () => {
  const post = vi.fn();
  const { draft, editor } = renderSkillComposer(
    vi.fn(),
    { state: "inactive" },
    post,
  );
  editComposer(editor(), "/goalVerify the report", 0);
  editComposer(editor(), " ", 5);
  await waitFor(() => expect(draft.mode).toBe("goal"));
  expect(values(draft.doc).prompt).toBe("Verify the report");
  expect(editor().state.selection.main.head).toBe(0);
  expect(post).not.toHaveBeenCalled();
});

it("normalizes a locally authored /goal prefix on direct submit", async () => {
  const post = vi.fn().mockResolvedValue({
    data: { thread_id: "thread-one", receipt_id: "receipt-one" },
  });
  const { draft, editor } = renderSkillComposer(
    vi.fn(),
    { state: "inactive" },
    post,
  );
  editComposer(editor(), "/goal Verify the report\nPreserve the evidence.", 0);
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  act(() =>
    draft.receive({
      draft_id: "draft-one",
      participant_id: "participant-one",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    }),
  );
  await waitFor(() => expect(post).toHaveBeenCalledOnce());
  expect(post).toHaveBeenCalledWith(
    "/api/threads/{thread_id}/submit",
    expect.objectContaining({
      body: expect.objectContaining({
        mode: "goal",
        parts: ["Verify the report\nPreserve the evidence."],
      }),
    }),
  );
});

it.each(["input.paste", "undo", "remote"])(
  "does not stage Goal on %s",
  async (event) => {
    const { draft, editor } = renderSkillComposer(vi.fn(), {
      state: "inactive",
    });
    editComposer(editor(), "/goal", 0);
    if (event === "remote") act(() => draft.doc.getText("text").insert(5, " "));
    else editComposer(editor(), " ", 5, event);
    await act(async () => {});
    expect(values(draft.doc).prompt).toBe("/goal ");
    expect(draft.mode).toBe("normal");
  },
);

it.each(["working", "waiting", "suspended"] as const)(
  "opens the %s Goal without ending or sending it",
  async (phase) => {
    const inspect = vi.fn();
    const end = vi.fn();
    const post = vi.fn();
    const { draft, editor } = renderSkillComposer(
      vi.fn(),
      { state: "inactive" },
      post,
      "",
      {
        activeGoal: phase === "working",
        waitingGoal: phase === "waiting",
        onInspectGoal: inspect,
        onCancelGoal: end,
      },
    );
    editComposer(editor(), "/goalKeep this draft", 0);
    editComposer(editor(), " ", 5);
    await waitFor(() => expect(inspect).toHaveBeenCalledOnce());
    expect(values(draft.doc).prompt).toBe("Keep this draft");
    expect(end).not.toHaveBeenCalled();
    expect(post).not.toHaveBeenCalled();
    expect(draft.mode).toBe("normal");
  },
);

it("shows separate local Action and Agent /goal entries with visible source labels", async () => {
  const { editor, draft } = renderSkillComposer(
    vi.fn(),
    { state: "inactive" },
    vi.fn(),
    "",
    {
      onInspectGoal: vi.fn(),
      acpCommands: [{ name: "goal", description: "Peer objective" }],
    },
  );
  act(() => editor().focus());
  editComposer(editor(), "/", 0);
  const local = await screen.findByRole("option", {
    name: /\/goal.*Inspect current Goal.*Action/,
  });
  const agent = await screen.findByRole("option", {
    name: /\/goal.*Peer objective.*Agent/,
  });
  expect(getComputedStyle(within(local).getByText("Action")).display).not.toBe(
    "none",
  );
  expect(getComputedStyle(within(agent).getByText("Agent")).display).not.toBe(
    "none",
  );
  expect(local.querySelector("svg path")?.getAttribute("d")).not.toBe(
    agent.querySelector("svg path")?.getAttribute("d"),
  );
  await act(async () => {});
  expect(values(draft.doc).prompt).toBe("/");
});

it("does not activate /clear on a typed separator", async () => {
  const { editor, draft } = renderSkillComposer(
    vi.fn(),
    { state: "inactive" },
    vi.fn(),
    "",
    {
      canClearContext: true,
      continuationId: "selected-head",
    },
  );
  editComposer(editor(), "/clear", 0);
  editComposer(editor(), " ", 6);
  await act(async () => {});
  expect(values(draft.doc).prompt).toBe("/clear ");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("rejects attachment-only Goal before promoting the Coordinator", async () => {
  const post = vi.fn();
  const get = vi.fn().mockResolvedValue({
    data: {
      attachment_id: "attachment-one",
      name: "Evidence.txt",
      size: 1,
      media_type: "text/plain",
    },
  });
  const { draft } = renderSkillComposer(get, { state: "inactive" }, post, "", {
    coordinator: { active: false, available: true },
  });
  act(() => {
    draft.addAttachment("attachment-one");
    draft.coordinator = true;
    draft.mode = "goal";
    draft.notify();
  });
  const send = screen.getByRole<HTMLButtonElement>("button", { name: "Send" });
  await waitFor(() => expect(send.disabled).toBe(false));
  fireEvent.click(send);
  expect(
    await screen.findByText("Enter a Goal objective before sending."),
  ).toBeTruthy();
  expect(post).not.toHaveBeenCalled();
  expect(values(draft.doc).attachment_ids).toEqual(["attachment-one"]);
});

it("automatically retries Skill completion while the Run prepares its catalog, without a preparation error banner", async () => {
  vi.useFakeTimers();
  try {
    let rejectCatalog!: (error: Error) => void;
    const GET = vi
      .fn()
      .mockImplementationOnce(
        () =>
          new Promise<never>((_resolve, reject) => {
            rejectCatalog = reject;
          }),
      )
      .mockResolvedValueOnce({ data: reviewSkillCatalog });
    const composer = renderSkillComposer(GET, {
      state: "preparing",
      receipt_id: "receipt-one",
    });
    composer.typeSkillTrigger();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(150);
    });
    expect(GET).toHaveBeenCalledOnce();
    expect(completionStatus(composer.editor().state)).toBe("pending");
    await act(async () => {
      rejectCatalog(skillsPreparingError);
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(screen.getByRole("option", { name: /Review/ })).toBeTruthy();
    expect(GET).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("alert")).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it.each(["successful load", "new thread"])(
  "clears a genuine skill completion error after a %s",
  async (recovery) => {
    const GET = vi
      .fn()
      .mockRejectedValueOnce(new ApiError("Catalog unavailable.", 500))
      .mockResolvedValue({ data: reviewSkillCatalog });
    const composer = renderSkillComposer(GET, { state: "inactive" });
    composer.typeSkillTrigger();
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Could not load skills: Catalog unavailable.",
    );

    if (recovery === "successful load") {
      composer.typeSkillTrigger();
      await screen.findByRole("option", { name: /Review/ });
    } else {
      composer.update({ state: "inactive" }, "thread-two");
    }
    expect(screen.queryByRole("alert")).toBeNull();
  },
);

it("falls back cleanly when Skill preparation outlasts steering retries and recovers once ready", async () => {
  vi.useFakeTimers();
  try {
    const GET = vi.fn().mockRejectedValue(skillsPreparingError);
    const POST = vi.fn();
    const composer = renderSkillComposer(
      GET,
      {
        state: "running",
        receipt_id: "receipt-one",
        available_actions: ["steer"],
      },
      POST,
      "$review",
    );
    fireEvent.click(screen.getByRole("button", { name: "Steer" }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    expect(screen.getByRole("alert").textContent).toBe(
      "Skills are still preparing. Try again in a moment.",
    );
    expect(POST).not.toHaveBeenCalled();
    expect(values(composer.draft.doc).prompt).toBe("$review");

    GET.mockResolvedValue({ data: reviewSkillCatalog });
    composer.typeSkillTrigger();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(500);
    });
    expect(screen.getByRole("option", { name: /Review/ })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it("does not submit after navigation cancels a pending skill catalog read", async () => {
  const draft = new ThreadDraft();
  draft.doc.getText("text").insert(0, "$review");
  draft.status = "Connected";
  draft.receive({
    draft_id: "draft-one",
    participant_id: "participant-one",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  const POST = vi.fn();
  let abort: SubmissionAttempt;
  await submitDraft(
    draft,
    { client: { POST } } as unknown as Transport,
    "thread-one",
    "send",
    {
      loadSkills: async () => {
        abort.abort();
        return { catalog_id: "a".repeat(64), context_kind: "idle", items: [] };
      },
      onStart: (active) => {
        abort = active;
      },
    },
  );
  expect(POST).not.toHaveBeenCalled();
  expect(values(draft.doc).prompt).toBe("$review");
});

it("continues with the shared draft and attachments and clears only accepted input", async () => {
  const draft = new ThreadDraft();
  draft.optionsDoc
    .getMap("options")
    .set("model", { thinking: "low", reasoning_mode: "pro" });
  draft.doc.getText("text").insert(0, "Keep my next question");
  draft.addAttachment("attachment-kept");
  draft.receive({
    draft_id: "draft-one",
    participant_id: "participant-one",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  let resolve!: (value: unknown) => void;
  const post = vi.fn().mockReturnValue(
    new Promise((done) => {
      resolve = done;
    }),
  );
  const transport = { client: { POST: post } } as unknown as Transport;
  const pending = submitContinuation(draft, transport, "thread-one");
  await submitContinuation(draft, transport, "thread-one");
  await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
  expect(post).toHaveBeenCalledWith("/api/threads/{thread_id}/submit", {
    headers: {
      "X-Harness-Browser": expect.stringMatching(/^browser_[0-9a-f]{32}$/),
    },
    params: { path: { thread_id: "thread-one" } },
    body: {
      parts: [
        "Continue completing the previous task.\n\n",
        "Keep my next question",
        { attachment_id: "attachment-kept" },
      ],
      mode: "normal",
      draft: {
        draft_id: "draft-one",
        update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
      },
      source_id: expect.any(String),
    },
  });
  draft.doc
    .getText("text")
    .insert(draft.doc.getText("text").length, "Later edit");
  resolve({ data: { receipt_id: "receipt-new", thread_id: "thread-one" } });
  await pending;
  expect(values(draft.doc).prompt).toBe("Later edit");
  expect(values(draft.doc).attachment_ids).toEqual([]);
  expect(draft.submission).toEqual({
    kind: "accepted",
    action: "send",
    receipt: "receipt-new",
  });
  expect(draft.localInputs).toHaveLength(1);
  expect(draft.localInputs[0].state).toBe("accepted");
});

it("consumes only an uncertain local Send capture when saved input confirms its source", async () => {
  const draft = new ThreadDraft();
  const text = draft.doc.getText("text");
  text.insert(0, "Original prompt");
  draft.mode = "goal";
  const post = vi.fn().mockRejectedValue(new Error("Response lost"));
  const transport = { client: { POST: post } } as unknown as Transport;
  const pending = submitDraft(draft, transport, "thread-one", "send", {
    prepare: async ({ captureInput: capture }) => {
      capture("local");
    },
  });
  text.insert(text.length, " later edit");
  await pending;
  const sent = post.mock.calls[0][1].body;
  expect(sent).toMatchObject({
    parts: ["Original prompt"],
    mode: "goal",
    source_id: expect.any(String),
  });
  expect(sent).not.toHaveProperty("draft");
  expect(draft.submission.kind).toBe("unknown");
  expect(values(draft.doc).prompt).toBe("Original prompt later edit");
  draft.confirmSubmission(new Set([sent.source_id]));
  expect(draft.submission.kind).toBe("idle");
  expect(values(draft.doc).prompt).toBe(" later edit");
  expect(draft.mode).toBe("normal");
  draft.doc.destroy();
  draft.optionsDoc.destroy();
});

it("excludes Retry while skills load and retains uncertain acknowledgement ownership", async () => {
  const draft = new ThreadDraft();
  draft.doc.getText("text").insert(0, "$review");
  draft.receive({
    draft_id: "draft-one",
    participant_id: "participant-one",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  let resolve!: (catalog: Schema<"SkillCatalogView">) => void;
  const catalog = new Promise<Schema<"SkillCatalogView">>((done) => {
    resolve = done;
  });
  const post = vi.fn().mockRejectedValue(new Error("Response lost"));
  const transport = { client: { POST: post } } as unknown as Transport;
  const pending = submitDraft(draft, transport, "thread-one", "send", {
    loadSkills: () => catalog,
  });
  expect(draft.submission.kind).toBe("pending");
  await submitContinuation(draft, transport, "thread-one");
  expect(post).not.toHaveBeenCalled();
  resolve({ catalog_id: "a".repeat(64), context_kind: "idle", items: [] });
  await pending;
  expect(draft.submission.kind).toBe("unknown");
  await submitContinuation(draft, transport, "thread-one");
  await submitDraft(draft, transport, "thread-one", "send");
  expect(post).toHaveBeenCalledTimes(1);
  expect(post.mock.calls[0][1].body.parts).toEqual(["$review"]);
  expect(draft.localInputs).toHaveLength(1);
  expect(draft.submission.kind).toBe("unknown");
  expect(values(draft.doc).prompt).toBe("$review");
});

it("owns continuation preparation and does not repeat an uncertain acknowledgement", async () => {
  const draft = new ThreadDraft();
  draft.doc.getText("text").insert(0, "Untouched");
  draft.receive({
    draft_id: "draft-one",
    participant_id: "participant-one",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  const post = vi.fn().mockRejectedValue(new Error("Response lost"));
  const transport = { client: { POST: post } } as unknown as Transport;
  let prepared!: () => void;
  const preparation = new Promise<void>((resolve) => {
    prepared = resolve;
  });
  const pending = submitContinuation(draft, transport, "thread-one", {
    prepare: () => preparation,
  });
  expect(draft.submission.kind).toBe("pending");
  await submitDraft(draft, transport, "thread-one", "send");
  await submitContinuation(draft, transport, "thread-one");
  expect(post).not.toHaveBeenCalled();
  prepared();
  await pending;
  expect(draft.submission.kind).toBe("unknown");
  await submitContinuation(draft, transport, "thread-one");
  expect(post).toHaveBeenCalledTimes(1);
  expect(values(draft.doc).prompt).toBe("Untouched");
});

it.each([
  { mode: "collapsed", externalAgent: false },
  { mode: "muted", externalAgent: true },
])(
  "keeps the draft locked in $mode mode until a rejected send restores it",
  async ({ mode, externalAgent }) => {
    const draft = new ThreadDraft();
    const prompt = Array.from(
      { length: 20 },
      (_, index) => `Line ${index + 1}`,
    ).join("\n");
    vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
    draft.doc.getText("text").insert(0, prompt);
    draft.receive({
      draft_id: "draft",
      participant_id: "person",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    });
    let release!: () => void;
    const wait = new Promise<void>((resolve) => {
      release = resolve;
    });
    const post = vi.fn(async () => {
      await wait;
      throw new ApiError("Chat busy", 409);
    });
    const query = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={query}>
        <TransportContext
          value={{ client: { POST: post } } as unknown as Transport}
        >
          <ComposerDrafts value={new Map([["thread-one", draft]])}>
            <MessageStream />
            <Composer
              threadId="thread-one"
              activity={{ state: "inactive" }}
              externalAgent={externalAgent}
              profile={{ display_name: "Test", color: "#000000" }}
              unauthorized={() => {}}
              reconcile={() => {}}
            />
          </ComposerDrafts>
        </TransportContext>
      </QueryClientProvider>,
    );
    const textbox = screen.getByRole("textbox", { name: "Shared prompt" });
    const editor = EditorView.findFromDOM(textbox);
    expect(editor).not.toBeNull();
    act(() => textbox.focus());
    fireEvent.keyDown(textbox, { key: "Enter" });
    const send = await screen.findByRole("button", { name: "Submitting" });
    const input = send.closest("[data-submitting]");
    expect(input?.getAttribute("data-submitting")).toBe(mode);
    expect(textbox.closest("[inert]")).not.toBeNull();
    expect(screen.queryByText("Sending…")).toBeNull();
    expect(EditorView.findFromDOM(textbox)).toBe(editor);
    expect(editor?.state.doc.toString()).toBe(prompt);
    expect(values(draft.doc).prompt).toBe(prompt);
    const stream = screen.getByLabelText("Message stream");
    if (externalAgent) expect(stream.textContent).toBe("");
    else expect(stream.textContent).toContain("Line 1");

    // jsdom does not implement inert's native blur, so simulate it explicitly.
    act(() => textbox.blur());
    fireEvent.keyDown(textbox, { key: "Enter" });
    expect(post).toHaveBeenCalledOnce();
    await act(async () => release());
    await waitFor(() => expect(draft.submission.kind).toBe("rejected"));
    expect(input?.hasAttribute("data-submitting")).toBe(false);
    expect(textbox.closest("[inert]")).toBeNull();
    expect(screen.getByRole("textbox", { name: "Shared prompt" })).toBe(
      textbox,
    );
    expect(EditorView.findFromDOM(textbox)).toBe(editor);
    expect(document.activeElement).toBe(textbox);
    expect(values(draft.doc).prompt).toBe(prompt);
    expect(screen.getByText("Chat busy")).toBeTruthy();
    expect(stream.textContent).toBe("");
    cleanup();
    query.clear();
  },
);

it("keeps the unsent draft visible and locked while saving a transcript edit", () => {
  const draft = new ThreadDraft();
  const prompt = "My unsent follow-up\nKeep this draft in the composer.";
  vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
  draft.doc.getText("text").insert(0, prompt);
  draft.receive({
    draft_id: "draft",
    participant_id: "person",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  const drafts = new Map([["thread-one", draft]]);
  const query = new QueryClient();
  const transport = { client: {} } as Transport;
  const composer = (editingMessage: boolean) => (
    <QueryClientProvider client={query}>
      <TransportContext value={transport}>
        <ComposerDrafts value={drafts}>
          <Composer
            threadId="thread-one"
            activity={{ state: "inactive" }}
            editingMessage={editingMessage}
            profile={{ display_name: "Test", color: "#000000" }}
            unauthorized={() => {}}
            reconcile={() => {}}
          />
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>
  );
  const view = render(composer(false));
  const textbox = screen.getByRole("textbox", { name: "Shared prompt" });
  view.rerender(composer(true));

  const input = textbox.closest("[data-submitting]");
  expect(input?.getAttribute("data-submitting")).toBe("muted");
  expect(textbox.closest("[inert]")).not.toBeNull();
  expect(EditorView.findFromDOM(textbox)?.state.doc.toString()).toBe(prompt);
  expect(values(draft.doc).prompt).toBe(prompt);

  view.rerender(composer(false));
  expect(input?.hasAttribute("data-submitting")).toBe(false);
  expect(textbox.closest("[inert]")).toBeNull();
  expect(screen.getByRole("textbox", { name: "Shared prompt" })).toBe(textbox);
  view.unmount();
  query.clear();
});

it("keeps a single pending action while steering waits for synchronization", async () => {
  const draft = new ThreadDraft();
  vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
  draft.receive({
    draft_id: "draft",
    participant_id: "person",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  draft.doc.getText("text").insert(0, "Keep this unsynchronized guidance");
  const post = vi
    .fn()
    .mockResolvedValue({ data: { receipt_id: "current", accepted: true } });
  const get = vi.fn().mockResolvedValue({
    data: {
      receipt: { receipt_id: "current", thread_id: "one" },
      status: "running",
    },
  });
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={query}>
      <TransportContext
        value={{ client: { POST: post, GET: get } } as unknown as Transport}
      >
        <ComposerDrafts value={new Map([["one", draft]])}>
          <Composer
            threadId="one"
            activity={{
              state: "running",
              receipt_id: "current",
              available_actions: ["cancel", "steer"],
            }}
            profile={{ display_name: "Test", color: "#000000" }}
            unauthorized={() => {}}
            reconcile={() => {}}
          />
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Steer" }));
  expect(draft.submission.kind).toBe("pending");
  expect(post).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  expect(
    (screen.getByRole("button", { name: "Submitting" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  act(() =>
    draft.receive({
      draft_id: "draft",
      participant_id: "person",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    }),
  );
  await waitFor(() => expect(draft.submission.kind).toBe("accepted"));
  expect(post).toHaveBeenCalledTimes(1);
  expect(post.mock.calls[0][0]).toBe("/api/operations/{receipt_id}/steer");
  expect(screen.getAllByRole("button", { name: "Stop" })).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "Steer" })).toBeNull();
  expect(values(draft.doc).prompt).toBe("");
  view.unmount();
  query.clear();
});

it.each(["accepted", "unknown"] as const)(
  "captures shared Goal intent and retains it only on %s failure",
  async (outcome) => {
    const draft = new ThreadDraft();
    draft.mode = "goal";
    draft.doc.getText("text").insert(0, "Verify every requirement");
    draft.receive({
      draft_id: "draft-goal",
      participant_id: "one",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    });
    const post = vi.fn().mockImplementation(async () => {
      if (outcome === "unknown") throw new Error("Disconnected");
      return { data: { receipt_id: "receipt-goal", thread_id: "thread-goal" } };
    });
    const transport = { client: { POST: post } } as unknown as Transport;
    let release!: () => void;
    const prepare = new Promise<void>((resolve) => {
      release = resolve;
    });
    const pending = submitDraft(draft, transport, "thread-goal", "send", {
      prepare: () => prepare,
    });
    expect(draft.submission.kind).toBe("pending");
    expect(post).not.toHaveBeenCalled();
    release();
    await pending;
    expect(post.mock.calls[0][1].body.mode).toBe("goal");
    expect(draft.submission.kind).toBe(outcome);
    expect(draft.mode).toBe(outcome === "accepted" ? "normal" : "goal");
    expect(values(draft.doc).prompt).toBe(
      outcome === "accepted" ? "" : "Verify every requirement",
    );
    const peer = new ThreadDraft();
    Y.applyUpdate(peer.doc, Y.encodeStateAsUpdate(draft.doc));
    Y.applyUpdate(peer.optionsDoc, Y.encodeStateAsUpdate(draft.optionsDoc));
    expect(peer.mode).toBe(draft.mode);
    draft.doc.destroy();
    peer.doc.destroy();
  },
);

it("keeps unsent input and blocks Send while clearing context", async () => {
  const draft = new ThreadDraft();
  vi.spyOn(draft, "connect").mockReturnValue({
    presence: () => {},
    close: () => {},
  });
  draft.doc.getText("text").insert(0, "Keep my draft");
  draft.receive({
    draft_id: "draft-one",
    participant_id: "person",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  let finish!: (response: object) => void;
  const POST = vi.fn(
    () =>
      new Promise<object>((resolve) => {
        finish = resolve;
      }),
  );
  const query = new QueryClient();
  const view = render(
    <QueryClientProvider client={query}>
      <TransportContext value={{ client: { POST } } as unknown as Transport}>
        <ComposerDrafts value={new Map([["thread-one", draft]])}>
          <Composer
            threadId="thread-one"
            activity={{ state: "inactive" }}
            continuationId={"a".repeat(64)}
            canClearContext
            profile={{ display_name: "Alice", color: "#000000" }}
            unauthorized={() => {}}
            reconcile={() => {}}
          />
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Chat options" }));
  fireEvent.click(screen.getByRole("button", { name: "Clear context" }));
  fireEvent.click(
    within(
      screen.getByRole("dialog", { name: "Clear chat context?" }),
    ).getByRole("button", {
      name: "Clear context",
    }),
  );
  await waitFor(() => expect(POST).toHaveBeenCalledOnce());
  const send = view.container.querySelector<HTMLButtonElement>(
    'button[aria-label="Send"]',
  )!;
  expect(send.disabled).toBe(true);
  expect(send.title).toBe("Clearing context…");
  expect(screen.queryByRole("status")).toBeNull();
  fireEvent.click(send);
  fireEvent.keyDown(view.container.querySelector('[role="textbox"]')!, {
    key: "Enter",
  });
  expect(POST).toHaveBeenCalledOnce();
  await act(async () => finish({ data: { continuation_id: "b".repeat(64) } }));
  await screen.findByText(/Context cleared\. Your next message starts fresh/);
  expect(values(draft.doc).prompt).toBe("Keep my draft");
  expect(send.disabled).toBe(false);
  expect(POST).toHaveBeenCalledOnce();
  view.unmount();
  query.clear();
});

it.each(["accepted", "promotion-unknown", "submit-rejected"] as const)(
  "promotes only on Send and preserves durable role/input boundaries: %s",
  async (outcome) => {
    const draft = new ThreadDraft();
    draft.doc.getText("text").insert(0, "Coordinate this work");
    draft.receive({
      draft_id: "draft-one",
      participant_id: "participant-one",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    });
    vi.spyOn(draft, "connect").mockReturnValue({
      presence: () => {},
      close: () => {},
    });
    const calls: string[] = [];
    let rejectSubmission = outcome === "submit-rejected";
    const post = vi.fn(async (path: string) => {
      calls.push(path);
      if (path.endsWith("/coordinator")) {
        if (outcome === "promotion-unknown")
          throw new Error("Conversion response lost");
        return {
          data: {
            thread_id: "thread-one",
            role: "coordinator",
            auto_followup: true,
          },
        };
      }
      if (rejectSubmission) throw new ApiError("Send rejected", 409);
      return { data: { thread_id: "thread-one", receipt_id: "receipt-one" } };
    });
    const query = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const get = vi.fn().mockRejectedValue(new Error("Read unavailable"));
    const transport = {
      client: { POST: post, GET: get },
    } as unknown as Transport;
    const view = render(
      <QueryClientProvider client={query}>
        <TransportContext value={transport}>
          <ComposerDrafts value={new Map([["thread-one", draft]])}>
            <Composer
              threadId="thread-one"
              activity={{ state: "inactive" }}
              coordinator={{ active: false, available: true }}
              renderHeader={(identity) => (
                <div role="group" aria-label="Composer status">
                  {identity}
                </div>
              )}
              profile={{ display_name: "Test", color: "#000000" }}
              unauthorized={() => {}}
              reconcile={() => {}}
            />
          </ComposerDrafts>
        </TransportContext>
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Chat options" }));
    fireEvent.click(screen.getByRole("switch", { name: "Coordinate agents" }));
    const header = screen.getByRole("group", { name: "Composer status" });
    expect(
      header.contains(
        screen.getByRole("button", { name: "Turn off agent coordination" }),
      ),
    ).toBe(false);
    expect(calls).toEqual([]);
    expect(screen.queryByRole("dialog", { name: /Make this/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() =>
      expect(draft.submission.kind).toBe(
        outcome === "accepted" ? "accepted" : "rejected",
      ),
    );
    expect(calls[0]).toBe("/api/threads/{thread_id}/coordinator");
    if (outcome === "promotion-unknown") {
      expect(calls).toHaveLength(1);
      expect(draft.coordinator).toBe(true);
      expect(values(draft.doc).prompt).toBe("Coordinate this work");
      expect(get).toHaveBeenCalledTimes(1);
      expect(draft.coordinatorUncertain).toBe(true);
      expect(
        (
          screen.getByRole("button", {
            name: "Turn off agent coordination",
          }) as HTMLButtonElement
        ).disabled,
      ).toBe(true);
      expect(
        (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
          .disabled,
      ).toBe(true);
      get.mockResolvedValue({
        data: { thread: { thread_id: "thread-one", role: "coordinator" } },
      });
      fireEvent.click(screen.getByRole("button", { name: "Check status" }));
      await waitFor(() => expect(draft.coordinatorUncertain).toBe(false));
      expect(
        screen.queryByRole("switch", { name: "Coordinate agents" }),
      ).toBeNull();
      expect(calls).toHaveLength(1);
      fireEvent.click(screen.getByRole("button", { name: "Send" }));
      await waitFor(() => expect(draft.submission.kind).toBe("accepted"));
      expect(calls).toEqual([
        "/api/threads/{thread_id}/coordinator",
        "/api/threads/{thread_id}/submit",
      ]);
    } else {
      expect(calls[1]).toBe("/api/threads/{thread_id}/submit");
      expect(
        screen.queryByRole("switch", { name: "Coordinate agents" }),
      ).toBeNull();
      expect(header.contains(screen.getByText("Coordinator"))).toBe(true);
      expect(
        screen.queryByRole("button", { name: "Turn off agent coordination" }),
      ).toBeNull();
      if (outcome === "submit-rejected") {
        expect(values(draft.doc).prompt).toBe("Coordinate this work");
        rejectSubmission = false;
        await waitFor(() =>
          expect(
            (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
              .disabled,
          ).toBe(false),
        );
        fireEvent.click(screen.getByRole("button", { name: "Send" }));
        await waitFor(() => expect(draft.submission.kind).toBe("accepted"));
        expect(calls).toEqual([
          "/api/threads/{thread_id}/coordinator",
          "/api/threads/{thread_id}/submit",
          "/api/threads/{thread_id}/submit",
        ]);
      }
    }
    view.unmount();
    query.clear();
    draft.doc.destroy();
  },
);

it("continues with selected App context and skill references from the captured draft", async () => {
  const draft = new ThreadDraft();
  draft.doc.getText("text").insert(0, "$review the selected App data");
  draft.receive({
    draft_id: "draft-one",
    participant_id: "participant-one",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  const reference = { view_id: "view-one", context_id: "context-one" };
  const capture = vi.fn(() => [{ ...reference }]);
  const GET = vi.fn().mockResolvedValue({
    data: {
      catalog_id: "a".repeat(64),
      context_kind: "idle",
      items: [
        {
          item_id: "b".repeat(64),
          name: "review",
          description: "Review",
          source_id: "project",
          alias: "workspace",
          logical_path: ".agents/skills/review",
        },
      ],
    },
  });
  const POST = vi.fn().mockResolvedValue({
    data: { receipt_id: "receipt-new", thread_id: "thread-one" },
  });
  await submitContinuation(
    draft,
    { client: { GET, POST } } as unknown as Transport,
    "thread-one",
    {
      prepare: async () => {
        expect(capture).toHaveBeenCalledOnce();
        reference.context_id = "later-selection";
      },
      captureAppContext: capture,
    },
  );
  expect(POST.mock.calls[0][1].body).toMatchObject({
    parts: [
      "Continue completing the previous task.\n\n",
      "$review the selected App data",
    ],
    app_context: [{ view_id: "view-one", context_id: "context-one" }],
    skill_references: [
      { catalog_id: "a".repeat(64), item_id: "b".repeat(64), name: "review" },
    ],
  });
  expect(values(draft.doc).prompt).toBe("");
});

function renderAttachmentComposer(fetch: Transport["fetch"]) {
  const draft = new ThreadDraft();
  vi.spyOn(draft, "connect").mockReturnValue({
    presence: () => {},
    close: () => {},
  });
  draft.receive({
    draft_id: "draft-one",
    participant_id: "participant-one",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={query}>
      <TransportContext value={{ fetch } as Transport}>
        <ComposerDrafts value={new Map([["thread-one", draft]])}>
          <Composer
            threadId="thread-one"
            activity={{ state: "inactive" } as Schema<"RootActivityView">}
            profile={{ display_name: "Alice", color: "#2563eb" }}
            unauthorized={() => {}}
            reconcile={() => {}}
          />
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>,
  );
  return {
    selectFiles: (files: File[]) =>
      fireEvent.change(view.container.querySelector('input[type="file"]')!, {
        target: { files },
      }),
    dispose: () => {
      view.unmount();
      query.clear();
    },
  };
}

it.each([
  ["count", 9, 1, "最多可选择八个附件。"],
  ["total size", 3, 7 * 1024 * 1024, "所选附件总大小超过 20 MiB。"],
])(
  "localizes the attachment %s limit",
  async (_limit, count, size, message) => {
    const { i18n } = await import("../i18n");
    await i18n.changeLanguage("zh-CN");
    const fetch = vi.fn();
    const { selectFiles, dispose } = renderAttachmentComposer(fetch);
    try {
      const content = new Uint8Array(size);
      selectFiles(
        Array.from(
          { length: count },
          (_, i) => new File([content], `${i}.txt`),
        ),
      );
      expect(screen.getByRole("alert").textContent).toBe(message);
      expect(fetch).not.toHaveBeenCalled();
    } finally {
      dispose();
      await i18n.changeLanguage("en");
    }
  },
);

it("localizes a network upload failure and clears it on retry", async () => {
  const { i18n } = await import("../i18n");
  await i18n.changeLanguage("zh-CN");
  const fetch = vi
    .fn()
    .mockRejectedValueOnce(new NetworkError(new TypeError("Failed to fetch")))
    .mockResolvedValueOnce(
      Response.json({ attachment_id: "attachment-one", name: "notes.txt" }),
    );
  const { selectFiles, dispose } = renderAttachmentComposer(fetch);
  try {
    selectFiles([new File(["x"], "notes.txt", { type: "text/plain" })]);
    expect((await screen.findByRole("alert")).textContent).toBe(
      "无法连接服务器。请检查网络连接后重试。",
    );
    {
      fireEvent.click(screen.getByRole("button", { name: /^notes\.txt - / }));
      await screen.findByRole("button", { name: "notes.txt" });
      expect(fetch).toHaveBeenCalledTimes(2);
    }
    expect(screen.queryByRole("alert")).toBeNull();
  } finally {
    dispose();
    await i18n.changeLanguage("en");
  }
});

it("preserves an upload error from the server even when it matches application copy", async () => {
  const { i18n } = await import("../i18n");
  await i18n.changeLanguage("zh-CN");
  const message = "Upload failed. Retry or remove the attachment.";
  const { selectFiles, dispose } = renderAttachmentComposer(
    vi.fn().mockRejectedValue(new ApiError(message, 413)),
  );
  try {
    selectFiles([new File(["x"], "notes.txt", { type: "text/plain" })]);
    expect((await screen.findByRole("alert")).textContent).toBe(message);
  } finally {
    dispose();
    await i18n.changeLanguage("en");
  }
});

it.each(["draft", "submission"])(
  "preserves matching server %s diagnostics in Chinese",
  async (source) => {
    const { i18n } = await import("../i18n");
    await i18n.changeLanguage("zh-CN");
    const draft = new ThreadDraft();
    vi.spyOn(draft, "connect").mockReturnValue({
      presence: () => {},
      close: () => {},
    });
    const message = "Draft synchronization rejected.";
    if (source === "draft") {
      draft.error = message;
      draft.errorRaw = true;
    } else {
      draft.submission = { kind: "rejected", message, raw: true };
    }
    const query = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    try {
      render(
        <QueryClientProvider client={query}>
          <TransportContext value={{} as Transport}>
            <ComposerDrafts value={new Map([["thread-one", draft]])}>
              <Composer
                threadId="thread-one"
                activity={{ state: "inactive" } as Schema<"RootActivityView">}
                profile={{ display_name: "Alice", color: "#2563eb" }}
                unauthorized={() => {}}
                reconcile={() => {}}
              />
            </ComposerDrafts>
          </TransportContext>
        </QueryClientProvider>,
      );
      expect(screen.getByRole("alert").textContent).toContain(message);
    } finally {
      cleanup();
      query.clear();
      await i18n.changeLanguage("en");
    }
  },
);

it("retains input and translates a pending selected App context rejection on language change", async () => {
  const { i18n } = await import("../i18n");
  const { AppSession } = await import("../mcp-apps/app-session");
  const { AppContextSelection } = await import("../mcp-apps/context-selection");
  await i18n.changeLanguage("en");
  const post = vi.fn();
  const put = vi.fn().mockReturnValue(new Promise(() => {}));
  const transport = {
    client: { POST: post, PUT: put, GET: vi.fn() },
  } as unknown as Transport;
  const session = new AppSession(transport, {
    view_id: "view-one",
    connection_generation: "generation-one",
    root_thread_id: "thread-one",
    reference: {
      app_id: "app-one",
      thread_id: "thread-one",
      run_id: "run-one",
      tool_call_id: "call-one",
      server_id: "server-one",
      tool_name: "counter",
    },
  });
  const selection = new AppContextSelection();
  selection.register(session);
  session.selectContext(true);
  void session.updateContext({});
  const draft = new ThreadDraft();
  draft.doc.getText("text").insert(0, "Keep this draft");
  vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  try {
    await submitDraft(draft, transport, "thread-one", "send", {
      captureAppContext: () => selection.capture("thread-one"),
    });
    expect(post).not.toHaveBeenCalled();
    expect(values(draft.doc).prompt).toBe("Keep this draft");
    render(
      <QueryClientProvider client={query}>
        <TransportContext value={transport}>
          <ComposerDrafts value={new Map([["thread-one", draft]])}>
            <Composer
              threadId="thread-one"
              activity={{ state: "inactive" }}
              profile={{ display_name: "Alice", color: "#2563eb" }}
              unauthorized={() => {}}
              reconcile={() => {}}
            />
          </ComposerDrafts>
        </TransportContext>
      </QueryClientProvider>,
    );
    expect(screen.getByRole("alert").textContent).toContain(
      "Wait for the selected App context update before sending.",
    );
    await act(async () => {
      await i18n.changeLanguage("zh-CN");
    });
    expect(screen.getByRole("alert").textContent).toContain(
      "请等待所选 App 上下文更新完成后再发送。",
    );
    expect(post).not.toHaveBeenCalled();
    expect(values(draft.doc).prompt).toBe("Keep this draft");
  } finally {
    cleanup();
    query.clear();
    await i18n.changeLanguage("en");
  }
});

it("keeps private quotations on rejection and clears only their accepted versions", async () => {
  const draft = new ThreadDraft();
  const first = {
    source: "a",
    start: 0,
    raw: "same",
    text: "same",
    id: "1",
    comment: "Rework this",
  };
  const second = { ...first, id: "2", comment: "Compare this" };
  draft.setAnnotations([first, second]);
  draft.receive({
    draft_id: "draft-one",
    participant_id: "me",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  const POST = vi
    .fn()
    .mockRejectedValueOnce(new ApiError("Not ready", 409))
    .mockImplementationOnce(async () => {
      draft.setAnnotations([first, { ...second, comment: "Later edit" }]);
      return { data: { thread_id: "thread-one", receipt_id: "r" } };
    });
  const transport = { client: { POST } } as unknown as Transport;
  await submitDraft(draft, transport, "thread-one", "send");
  expect(draft.annotations).toEqual([first, second]);
  await submitDraft(draft, transport, "thread-one", "send");
  expect(POST.mock.calls[1][1].body.parts).toEqual([
    "> same\n\nRework this\n\n> same\n\nCompare this",
  ]);
  expect(draft.annotations.map((n) => n.comment)).toEqual(["Later edit"]);
  expect(values(draft.doc).prompt).toBe("");
  draft.doc.destroy();
});

it.each([
  {
    mode: "overlapping edit",
    expectedBefore: "Use Pyright",
    expectedAfter: "My-updatedpy now",
  },
  {
    mode: "pending draft rejoin",
    expectedBefore: "Use Pyright",
    expectedAfter: " now",
  },
])(
  "dictation keeps the starting selection through a $mode and leaves the caret for the next recording",
  async ({ mode, expectedBefore, expectedAfter }) => {
    const user = userEvent.setup();
    const draft = new ThreadDraft();
    vi.spyOn(draft, "connect").mockReturnValue({
      presence: () => {},
      close: () => {},
    });
    vi.mocked(recordAudio).mockResolvedValue(async () => new Blob(["audio"]));
    let resolve!: (response: unknown) => void;
    const post = vi.fn(
      (_path: string, _options: { body: Schema<"DictationInput"> }) =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    const transport = {
      client: { POST: post, GET: vi.fn().mockResolvedValue({ data: [] }) },
    } as unknown as Transport;
    const rendered = render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <TransportContext value={transport}>
          <ComposerDrafts value={new Map([["thread-one", draft]])}>
            <Composer
              threadId="thread-one"
              activity={{ state: "inactive" } as Schema<"RootActivityView">}
              profile={{ display_name: "Alice", color: "#2563eb" }}
              unauthorized={() => {}}
              reconcile={() => {}}
              dictation={{ words: 4 }}
            />
          </ComposerDrafts>
        </TransportContext>
      </QueryClientProvider>,
    );
    const editor = EditorView.findFromDOM(
      rendered.container.querySelector(".cm-editor")!,
    )!;
    act(() =>
      editor.dispatch({
        changes: { from: 0, insert: "Use Mypy now" },
        selection: { anchor: 4, head: 8 },
      }),
    );
    const frame = {
      draft_id: "draft-one",
      participant_id: "participant-one",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    };
    if (mode === "pending draft rejoin") act(() => draft.receive(frame));
    editor.focus();
    await user.click(screen.getByRole("button", { name: "Voice input" }));
    await user.click(
      await screen.findByRole("button", { name: "Stop recording" }),
    );
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0][1].body.draft).toEqual({
      before: "Use ",
      selected: "Mypy",
      after: " now",
    });
    act(() => {
      const text = draft.doc.getText("text");
      if (mode === "preceding edit") {
        draft.doc.transact(() => {
          text.delete(0, 3);
          text.insert(0, "Please use");
        });
      } else if (mode === "overlapping edit") {
        text.insert(6, "-updated");
      } else if (mode === "pending draft rejoin") {
        draft.receive({ ...frame, draft_id: "draft-two" });
      }
      editor.dispatch({ selection: { anchor: 0 } });
    });
    const rejoinButtons = () => [
      screen.getByRole<HTMLButtonElement>("button", { name: "Keep my input" }),
      screen.getByRole<HTMLButtonElement>("button", {
        name: "Discard and rejoin",
      }),
    ];
    if (mode === "pending draft rejoin")
      expect(rejoinButtons().every((button) => button.disabled)).toBe(true);
    await act(async () => resolve({ data: { text: "Pyright" } }));
    if (mode === "pending draft rejoin")
      expect(rejoinButtons().every((button) => !button.disabled)).toBe(true);
    expect(editor.state.doc.toString()).toBe(expectedBefore + expectedAfter);
    expect(editor.state.selection.main.from).toBe(expectedBefore.length);
    expect(editor.state.selection.main.empty).toBe(true);
    await waitFor(() => expect(document.activeElement).toBe(editor.contentDOM));

    screen.getByRole("button", { name: "Voice input" }).focus();
    await user.keyboard("{Enter}");
    await user.click(
      await screen.findByRole("button", { name: "Stop recording" }),
    );
    await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
    expect(post.mock.calls[1][1].body.draft?.before).toBe(expectedBefore);
    await act(async () => resolve({ data: { text: ", then lint" } }));
    expect(editor.state.doc.toString()).toBe(
      expectedBefore + ", then lint" + expectedAfter,
    );
    expect(editor.state.selection.main.from).toBe(
      expectedBefore.length + ", then lint".length,
    );
  },
);

it("enforces blocking precedence across reconnect, runBlock, coordinator reasons, and busy states", () => {
  const draft = new ThreadDraft();
  vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
  draft.doc.getText("text").insert(0, "Ship it");
  const post = vi.fn();
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const renderComposer = (props: Partial<Parameters<typeof Composer>[0]>) => (
    <QueryClientProvider client={query}>
      <TransportContext
        value={{ client: { POST: post } } as unknown as Transport}
      >
        <ComposerDrafts value={new Map([["thread-order", draft]])}>
          <Composer
            threadId="thread-order"
            activity={{ state: "inactive" }}
            profile={{ display_name: "Alice", color: "#2563eb" }}
            unauthorized={() => {}}
            reconcile={() => {}}
            {...props}
          />
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>
  );

  const view = render(renderComposer({}));
  const expectBlockedWithoutBanner = (name: string, reason: string) => {
    const button = screen.getByRole<HTMLButtonElement>("button", { name });
    expect(button.disabled).toBe(true);
    expect(button.title).toBe(reason);
    expect(screen.queryByRole("status")).toBeNull();
  };
  const editor = screen.getByRole("textbox", { name: "Shared prompt" });
  expectBlockedWithoutBanner(
    "Send",
    "Waiting for the shared draft connection…",
  );
  fireEvent.keyDown(editor, { key: "Enter" });
  act(() => {
    draft.receive({
      draft_id: "draft-1",
      participant_id: "p-1",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    });
    draft.status = "Disconnected";
    draft.notify();
  });
  expectBlockedWithoutBanner(
    "Send",
    "Waiting for the shared draft to reconnect…",
  );

  // Reconnect; runBlock takes precedence over coordinatorBlocked.
  act(() => {
    draft.status = "Connected";
    draft.coordinator = true;
    draft.notify();
  });
  view.rerender(
    renderComposer({
      runBlock: { kind: "loading", message: "Updating chat settings…" },
      coordinator: {
        active: false,
        available: false,
        unavailableReason: "no_project",
      },
    }),
  );
  expectBlockedWithoutBanner("Send", "Updating chat settings…");
  fireEvent.keyDown(editor, { key: "Enter" });
  expect(post).not.toHaveBeenCalled();
  expect(values(draft.doc).prompt).toBe("Ship it");
  expect(
    screen.queryByText("Choose a project to coordinate agents."),
  ).toBeNull();

  // Once runBlock clears, specific coordinator unavailability reason displays.
  view.rerender(
    renderComposer({
      coordinator: {
        active: false,
        available: false,
        unavailableReason: "no_project",
      },
    }),
  );
  expect(screen.getByRole("alert").textContent).toBe(
    "Choose a project to coordinate agents.",
  );

  view.rerender(
    renderComposer({
      coordinator: {
        active: false,
        available: false,
        unavailableReason: "pending_requests",
      },
    }),
  );
  expect(screen.getByRole("alert").textContent).toBe(
    "Answer pending requests before coordinating agents.",
  );

  // coordinatorUncertain renders only its dedicated alert, never a duplicate block.
  act(() => {
    draft.coordinatorUncertain = true;
    draft.notify();
  });
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(screen.getByRole("alert").textContent).toContain("Check status");
  act(() => {
    draft.coordinatorUncertain = false;
    draft.coordinator = false;
    draft.notify();
  });

  // ACP startup must not turn a non-empty draft into a Stop request.
  view.rerender(
    renderComposer({
      activity: {
        state: "preparing",
        receipt_id: "r1",
        available_actions: ["cancel"],
      },
      externalAgent: true,
    }),
  );
  expectBlockedWithoutBanner("Steer", "Starting operation…");

  view.rerender(
    renderComposer({
      activity: { state: "running", receipt_id: "r1", available_actions: [] },
      externalAgent: true,
    }),
  );
  expectBlockedWithoutBanner(
    "Steer",
    "Waiting for the current response to finish…",
  );

  view.rerender(
    renderComposer({
      activity: { state: "running", receipt_id: "r1", available_actions: [] },
      externalAgent: false,
    }),
  );
  expectBlockedWithoutBanner(
    "Steer",
    "This operation cannot accept another message yet.",
  );

  view.rerender(
    renderComposer({
      activity: { state: "running", receipt_id: "r1", available_actions: [] },
      queuedInput: { pending: false, locked: true, submit: vi.fn() },
    }),
  );
  expect(screen.queryByRole("status")).toBeNull();

  view.unmount();
  query.clear();
  draft.doc.destroy();
});

it("attaches skill_references for direct leading /skill-name submits while preserving peer commands", async () => {
  const catalog: Schema<"SkillCatalogView"> = {
    catalog_id: "a".repeat(64),
    context_kind: "idle",
    items: [
      {
        item_id: "b".repeat(64),
        name: "worktree-pr",
        description: "Worktree PR workflow",
        source_id: "a13n-harness-ui:project:workspace",
        alias: "workspace",
        logical_path: "/repo/.agents/skills/worktree-pr",
      },
    ],
  };
  const acpCommands: Schema<"AcpCommand">[] = [
    { name: "compact", description: "Compact session" },
  ];
  const loadSkills = vi.fn(async () => catalog);
  const post = vi
    .fn()
    .mockResolvedValue({ data: { receipt_id: "r1", thread_id: "t1" } });
  const transport = { client: { POST: post } } as unknown as Transport;

  const skillDraft = new ThreadDraft();
  skillDraft.doc.getText("text").insert(0, "/worktree-pr fix issue");
  skillDraft.receive({
    draft_id: "draft-1",
    participant_id: "p1",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(skillDraft.doc)),
  });
  await submitDraft(skillDraft, transport, "t1", "send", {
    loadSkills,
    acpCommands,
  });
  expect(loadSkills).toHaveBeenCalledTimes(1);
  expect(post.mock.calls[0][1].body.skill_references).toEqual([
    {
      catalog_id: catalog.catalog_id,
      item_id: catalog.items[0].item_id,
      name: "worktree-pr",
    },
  ]);

  const cmdDraft = new ThreadDraft();
  cmdDraft.doc.getText("text").insert(0, "/compact");
  cmdDraft.receive({
    draft_id: "draft-2",
    participant_id: "p1",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(cmdDraft.doc)),
  });
  await submitDraft(cmdDraft, transport, "t1", "send", {
    loadSkills,
    acpCommands,
  });
  expect(loadSkills).toHaveBeenCalledTimes(1);
  expect(post.mock.calls[1][1].body.skill_references).toBeUndefined();
});

function clipboardForTest() {
  const data = new Map<string, string>();
  return {
    files: [] as File[],
    setData: (type: string, value: string) => data.set(type, value),
    getData: (type: string) => data.get(type) ?? "",
  };
}

function selectAllComposer(input: HTMLElement) {
  const view = EditorView.findFromDOM(input.parentElement!.parentElement!)!;
  act(() =>
    view.dispatch({ selection: { anchor: 0, head: view.state.doc.length } }),
  );
}

function pairedClipboardComposers({
  local = false,
  denied = false,
  queued = false,
  locked = false,
  pending = false,
} = {}) {
  const source = new ThreadDraft();
  source.draftId = "draft-source";
  const target = new ThreadDraft();
  target.draftId = "draft-target";
  for (const draft of [source, target])
    vi.spyOn(draft, "connect").mockReturnValue({
      presence: () => {},
      close: () => {},
    });
  const sourceAttachment = {
    attachment_id: "attachment-source",
    name: "original.txt",
    media_type: "text/plain",
    size: 5,
  };
  const response = { ...sourceAttachment, attachment_id: "attachment-target" };
  const get = vi.fn().mockResolvedValue({ data: sourceAttachment });
  const fetch = vi.fn(async (path: string, request?: RequestInit) => {
    if (request?.method === "POST")
      return new Response(JSON.stringify(response));
    if (denied) throw new ApiError("Forbidden", 403, "share_forbidden");
    expect(path).toBe(
      "/api/threads/thread-source/attachments/attachment-source",
    );
    return new Response("bytes");
  });
  const transport = {
    fetch,
    client: { GET: get },
    shareId: denied ? "share-test" : undefined,
  } as unknown as Transport;
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const drafts = new Map([
    ["thread-source", source],
    ["thread-target", target],
  ]);
  const renderComposer = (threadId: string, isLocal: boolean) => (
    <Composer
      key={threadId}
      threadId={threadId}
      local={isLocal}
      queuedInput={
        threadId === "thread-target" && queued
          ? { locked, pending, submit: vi.fn() }
          : undefined
      }
      activity={{ state: "inactive" } as Schema<"RootActivityView">}
      profile={{ display_name: "Alice", color: "#2563eb" }}
      unauthorized={() => {}}
      reconcile={() => {}}
    />
  );
  const wrapper = (threadId: string, isLocal: boolean) => (
    <QueryClientProvider client={queries}>
      <TransportContext value={transport}>
        <ComposerDrafts value={drafts}>
          <input aria-label="Other field" />
          {renderComposer(threadId, isLocal)}
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>
  );
  const rendered = render(wrapper("thread-source", false));
  return {
    ...rendered,
    source,
    target,
    fetch,
    get,
    open: () => rendered.rerender(wrapper("thread-target", local)),
  };
}

it("reuses the same-draft occurrence without uploading and moves mixed content to another Thread as one edit", async () => {
  const { source, target, fetch, open } = pairedClipboardComposers();
  act(() => {
    source.doc.getText("text").insert(0, "before after");
    source.addAttachment("attachment-source", 7);
    target.doc.getText("text").insert(0, "replace me");
    target.undo.stopCapturing();
  });
  await screen.findByText("original.txt");
  const data = clipboardForTest();
  const editor = screen.getByRole("textbox", { name: "Shared prompt" });
  selectAllComposer(editor);
  fireEvent.cut(editor, { clipboardData: data });
  expect(source.doc.getText("text").toString()).toBe("");
  fireEvent.paste(editor, { clipboardData: data });
  await waitFor(() =>
    expect(values(source.doc).attachment_ids).toEqual(["attachment-source"]),
  );
  expect(fetch).not.toHaveBeenCalled();
  open();
  const destination = screen.getByRole("textbox", { name: "Shared prompt" });
  selectAllComposer(destination);
  data.files.push(new File(["ignored"], "image.png", { type: "image/png" }));
  fireEvent.paste(destination, { clipboardData: data });
  await waitFor(() =>
    expect(values(target.doc)).toEqual({
      prompt: "before after",
      attachment_ids: ["attachment-target"],
    }),
  );
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(fetch.mock.calls[1][1]?.body).toMatchObject({
    name: "original.txt",
    type: "text/plain",
    size: 5,
  });
  act(() => target.undo.undo());
  expect(target.doc.getText("text").toString()).toBe("replace me");
});

it("transfers a cut local File across routes into New chat without uploading", async () => {
  const { source, target, fetch, open } = pairedClipboardComposers({
    local: true,
  });
  const file = new File(["original"], "local.txt", { type: "text/plain" });
  act(() => {
    const key = source.addAttachment("failed");
    source.uploads.set(key, { file, status: "failed" });
    source.notify();
  });
  const data = clipboardForTest();
  const editor = screen.getByRole("textbox", { name: "Shared prompt" });
  selectAllComposer(editor);
  fireEvent.cut(editor, { clipboardData: data });
  expect(source.doc.getText("text").toString()).toBe("");
  source.uploads.clear(); // The clipboard snapshot owns the reference now.
  open();
  fireEvent.paste(screen.getByRole("textbox", { name: "Message" }), {
    clipboardData: data,
  });
  await waitFor(() =>
    expect([...target.uploads.values()]).toEqual([{ file, status: "staged" }]),
  );
  expect(fetch).not.toHaveBeenCalled();
});

it.each(["denied", "locked", "pending", "limit"] as const)(
  "preserves the target selection when clipboard transfer is %s",
  async (mode) => {
    const { source, target, fetch, open } = pairedClipboardComposers({
      denied: mode === "denied",
      queued: mode === "locked" || mode === "pending",
      locked: mode === "locked",
      pending: mode === "pending",
    });
    act(() => {
      source.addAttachment("attachment-source");
      target.doc.getText("text").insert(0, "keep me");
      if (mode === "limit")
        for (let i = 0; i < 8; i++)
          target.addAttachment(`attachment-target-${i}`);
    });
    const data = clipboardForTest();
    const editor = screen.getByRole("textbox", { name: "Shared prompt" });
    selectAllComposer(editor);
    fireEvent.copy(editor, { clipboardData: data });
    open();
    const before = target.doc.getText("text").toString();
    const destination = screen.getByRole("textbox", { name: "Shared prompt" });
    const view = EditorView.findFromDOM(
      destination.parentElement!.parentElement!,
    )!;
    act(() => view.dispatch({ selection: { anchor: 0, head: 7 } }));
    fireEvent.paste(destination, { clipboardData: data });
    if (mode === "denied")
      expect(
        await screen.findByText(
          "Couldn't paste all attachments. Copy the selection again or paste as plain text.",
        ),
      ).toBeTruthy();
    else if (mode === "limit")
      expect(
        await screen.findByText("Select up to eight attachments."),
      ).toBeTruthy();
    expect(target.doc.getText("text").toString()).toBe(before);
    expect(view.state.selection.main.to).toBe(7);
    expect(
      fetch.mock.calls.some(([, request]) => request?.method === "POST"),
    ).toBe(false);
  },
);

it.each(["focus", "composition", "upload failure"] as const)(
  "handles %s while transferring clipboard attachments",
  async (mode) => {
    const { source, target, fetch, open } = pairedClipboardComposers();
    act(() => {
      source.doc.getText("text").insert(0, "Paste these bytes ");
      source.addAttachment("attachment-source");
      target.doc.getText("text").insert(0, "Keep this selection");
      target.undo.stopCapturing();
    });
    let release!: (response: Response) => void;
    fetch.mockImplementationOnce(
      () => new Promise<Response>((resolve) => (release = resolve)),
    );
    if (mode === "upload failure")
      fetch.mockRejectedValueOnce(new ApiError("Storage unavailable", 503));
    const data = clipboardForTest();
    const editor = screen.getByRole("textbox", { name: "Shared prompt" });
    selectAllComposer(editor);
    fireEvent.copy(editor, { clipboardData: data });
    open();
    const destination = screen.getByRole("textbox", { name: "Shared prompt" });
    selectAllComposer(destination);
    act(() => destination.focus());
    fireEvent.paste(destination, { clipboardData: data });
    await waitFor(() => expect(fetch).toHaveBeenCalledOnce());
    const other = screen.getByRole("textbox", { name: "Other field" });
    if (mode === "focus") act(() => other.focus());
    if (mode === "composition") {
      fireEvent.compositionStart(destination);
      expect(fetch.mock.calls[0][1]?.signal?.aborted).toBe(true);
      fireEvent.compositionEnd(destination);
    }
    await act(async () => release(new Response("bytes")));
    if (mode === "composition") {
      expect(target.doc.getText("text").toString()).toBe("Keep this selection");
      expect(fetch).toHaveBeenCalledOnce();
    } else if (mode === "focus") {
      expect(values(target.doc).attachment_ids).toEqual(["attachment-target"]);
      expect(document.activeElement).toBe(other);
    } else {
      expect(values(target.doc).prompt).toBe("Paste these bytes ");
      expect([...target.uploads.values()][0]).toMatchObject({
        status: "failed",
        file: { name: "original.txt", size: 5 },
      });
      act(() => target.undo.undo());
      expect(target.doc.getText("text").toString()).toBe("Keep this selection");
    }
  },
);

it.each([false, true])(
  "stages authorized ready bytes in New chat except for a queued composer (queued: %s)",
  async (queued) => {
    const { source, target, fetch, open } = pairedClipboardComposers({
      local: true,
      queued,
    });
    act(() => {
      source.addAttachment("attachment-source");
    });
    const data = clipboardForTest();
    const editor = screen.getByRole("textbox", { name: "Shared prompt" });
    selectAllComposer(editor);
    fireEvent.copy(editor, { clipboardData: data });
    open();
    fireEvent.paste(screen.getByRole("textbox", { name: "Message" }), {
      clipboardData: data,
    });
    if (queued)
      await waitFor(() =>
        expect(values(target.doc).attachment_ids).toEqual([
          "attachment-target",
        ]),
      );
    else
      await waitFor(() =>
        expect([...target.uploads.values()][0]).toMatchObject({
          status: "staged",
          file: { name: "original.txt", size: 5 },
        }),
      );
    expect(fetch).toHaveBeenCalledTimes(queued ? 2 : 1);
  },
);

it("reuses a ready handle from a different incarnation of the same Thread with a fresh token", async () => {
  const { source, fetch } = pairedClipboardComposers();
  let key = "";
  act(() => {
    key = source.addAttachment("attachment-source");
  });
  await screen.findByText("original.txt");
  const data = clipboardForTest();
  const editor = screen.getByRole("textbox", { name: "Shared prompt" });
  selectAllComposer(editor);
  fireEvent.cut(editor, { clipboardData: data });
  source.draftId = "draft-other";
  fireEvent.paste(editor, { clipboardData: data });
  await waitFor(() =>
    expect(values(source.doc).attachment_ids).toEqual(["attachment-source"]),
  );
  expect(source.doc.getText("text").toString()).not.toContain(key);
  expect(fetch).not.toHaveBeenCalled();
});

it("keeps local editing while blocking Send by button, Enter and modified Enter during an outage", async () => {
  const connection = new ConnectivityStore(isConnectionError, vi.fn());
  const draft = new ThreadDraft();
  draft.doc.getText("text").insert(0, "Keep editing");
  const POST = vi.fn();
  const transport = {
    client: { POST },
    connectivity: connection,
  } as unknown as Transport;
  const query = new QueryClient();
  const view = render(
    <QueryClientProvider client={query}>
      <ConnectivityContext value={connection}>
        <TransportContext value={transport}>
          <ComposerDrafts value={new Map([["thread-one", draft]])}>
            <SendShortcutContext value="enter">
              <Composer
                threadId="thread-one"
                local
                activity={{ state: "inactive" }}
                profile={{ display_name: "Alice", color: "#2563eb" }}
                unauthorized={vi.fn()}
                reconcile={vi.fn()}
              />
            </SendShortcutContext>
          </ComposerDrafts>
        </TransportContext>
      </ConnectivityContext>
    </QueryClientProvider>,
  );
  const send = screen.getByRole<HTMLButtonElement>("button", { name: "Send" });
  const editor = screen.getByRole("textbox", { name: "Message" });
  expect(send.disabled).toBe(true);
  expect(send.getAttribute("title")).toBe("Waiting for the connection…");
  expect(screen.queryByRole("status")).toBeNull();
  expect(editor.getAttribute("contenteditable")).toBe("true");
  fireEvent.click(send);
  fireEvent.keyDown(editor, { key: "Enter" });
  expect(values(draft.doc).prompt).toContain("\n");
  fireEvent.keyDown(editor, { key: "Enter", ctrlKey: true });
  fireEvent.keyDown(editor, { key: "Enter", metaKey: true });
  const cm = EditorView.findFromDOM(
    view.container.querySelector(".cm-editor")!,
  )!;
  act(() =>
    cm.dispatch({
      changes: { from: cm.state.doc.length, insert: "\nMore text" },
    }),
  );
  expect(values(draft.doc).prompt).toContain("\nMore text");
  expect(POST).not.toHaveBeenCalled();
  query.clear();
});

it("settles a late unknown submission only from an exact saved or live source identity", async () => {
  const draft = new ThreadDraft();
  draft.doc.getText("text").insert(0, "Trigger action");
  draft.receive({
    draft_id: "draft-one",
    participant_id: "participant-one",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  let rejectAcknowledgement!: (error: unknown) => void;
  const acknowledgement = new Promise<never>((_, reject) => {
    rejectAcknowledgement = reject;
  });
  const POST = vi.fn().mockReturnValue(acknowledgement);
  const transport = { client: { POST } } as unknown as Transport;
  const sent = submitDraft(draft, transport, "thread-one", "send");
  await vi.waitFor(() => expect(POST).toHaveBeenCalledOnce());
  const id = POST.mock.calls[0][1].body.source_id;
  draft.confirmSubmission(new Set([id])); // evidence arrives before acknowledgement failure
  rejectAcknowledgement(new NetworkError(null));
  await sent;
  expect(draft.submission).toMatchObject({ kind: "unknown", sourceId: id });
  draft.confirmSubmission(new Set(["Trigger action", "different-source"]));
  expect(draft.submission.kind).toBe("unknown");
  draft.confirmSubmission(new Set([id]));
  expect(draft.submission.kind).toBe("idle");
  expect(POST).toHaveBeenCalledOnce();
});

it.each(["submission", "queued input"])(
  "does not unlock a pending %s when connectivity drops",
  (lock) => {
    const connection = new ConnectivityStore(isConnectionError, vi.fn(), {
      getSnapshot: () => ({ phase: "visible", online: false, generation: 0 }),
      subscribe: () => () => {},
    });
    const stop = connection.start(async () => () => {}, vi.fn());
    const draft = new ThreadDraft();
    if (lock === "submission")
      draft.submission = { kind: "pending", action: "send" };
    const transport = {
      client: {},
      connectivity: connection,
    } as unknown as Transport;
    const query = new QueryClient();
    const view = render(
      <QueryClientProvider client={query}>
        <ConnectivityContext value={connection}>
          <TransportContext value={transport}>
            <ComposerDrafts value={new Map([["thread-one", draft]])}>
              <Composer
                threadId="thread-one"
                local
                activity={{ state: "inactive" }}
                queuedInput={
                  lock === "queued input"
                    ? { locked: true, pending: false, submit: vi.fn() }
                    : undefined
                }
                profile={{ display_name: "Alice", color: "#2563eb" }}
                unauthorized={vi.fn()}
                reconcile={vi.fn()}
              />
            </ComposerDrafts>
          </TransportContext>
        </ConnectivityContext>
      </QueryClientProvider>,
    );
    expect(
      view.container
        .querySelector("[data-composer-editor]")
        ?.closest("[inert]"),
    ).toBeTruthy();
    expect(
      screen.getByText(
        "You can keep editing. Chat actions resume when connected.",
      ),
    ).toBeTruthy();
    stop();
    query.clear();
  },
);

it("dispatches prompt metadata synchronously with Send, once per source and only for the Owner", async () => {
  const draft = new ThreadDraft();
  draft.doc.getText("text").insert(0, "Private message text");
  draft.receive({
    draft_id: "draft-one",
    participant_id: "participant-one",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  const listener = vi.fn<(event: PromptSubmitted) => void>();
  const post = vi.fn(
    async (_route: string, request: { body: { source_id: string } }) => {
      expect(listener).toHaveBeenCalledExactlyOnceWith({
        type: "prompt_submitted",
        threadId: "thread-one",
        projectId: "project-one",
        sourceId: request.body.source_id,
      });
      return { data: { thread_id: "thread-one", receipt_id: "receipt-one" } };
    },
  );
  const transport = { client: { POST: post } } as unknown as Transport;
  const stop = observePrompts(transport, listener);
  expect(listener).not.toHaveBeenCalled();
  const accepted = await submitDraft(draft, transport, "thread-one", "send", {
    projectId: () => "project-one",
  });
  expect(accepted).toBe(true);
  const { sourceId } = listener.mock.calls[0]![0];
  promptSubmitted(transport, { threadId: "thread-one", sourceId });
  expect(listener).toHaveBeenCalledOnce();
  const guest = { ...transport, shareId: "share-guest" };
  const stopGuest = observePrompts(guest, listener);
  promptSubmitted(guest, { threadId: "thread-one", sourceId: "guest-input" });
  expect(listener).toHaveBeenCalledOnce();
  stopGuest();
  stop();
  draft.doc.destroy();
});

it("intercepts /btw before Steer and keeps the draft if side admission fails", async () => {
  const draft = new ThreadDraft();
  draft.doc.getText("text").insert(0, "/btw who owns the migration?");
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const post = vi.fn();
  const transport = {
    client: { GET: vi.fn().mockResolvedValue({ data: {} }), POST: post },
  } as unknown as Transport;
  const open = vi
    .fn()
    .mockRejectedValueOnce(new Error("Side unavailable"))
    .mockResolvedValue(undefined);
  const view = render(
    <QueryClientProvider client={query}>
      <TransportContext value={transport}>
        <ComposerDrafts value={new Map([["thread-one", draft]])}>
          <OpenSideQuestion value={open}>
            <Composer
              threadId="thread-one"
              local
              preThread={false}
              activity={{ state: "running", available_actions: ["cancel"] }}
              profile={{ display_name: "Alice", color: "#2563eb" }}
              unauthorized={() => {}}
              reconcile={() => {}}
            />
          </OpenSideQuestion>
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>,
  );
  const editor = view.container.querySelector(".cm-content")!;
  const button = screen.getByRole("button", { name: "Ask a side question" });
  fireEvent.compositionStart(editor);
  fireEvent.click(button);
  expect(open).not.toHaveBeenCalled();
  fireEvent.compositionEnd(editor);
  fireEvent.click(button);
  await screen.findByText("Side unavailable");
  expect(draft.doc.getText("text").toString()).toBe(
    "/btw who owns the migration?",
  );
  expect(open).toHaveBeenLastCalledWith(
    "thread-one",
    "who owns the migration?",
    true,
  );
  fireEvent.click(button);
  await waitFor(() => expect(draft.doc.getText("text").toString()).toBe(""));
  expect(post).not.toHaveBeenCalled();
  expect(draft.localInputs).toEqual([]);
});

function renderWaitingGoalComposer(mode: "goal" | "worktree") {
  const draft = new ThreadDraft();
  vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
  draft.doc.getText("text").insert(0, "An unsent reply");
  draft.receive({
    draft_id: "draft-one",
    participant_id: "participant-one",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  const end = vi.fn();
  const submit = vi.fn().mockResolvedValue({ data: { receipt_id: "new-run" } });
  const query = new QueryClient();
  render(
    <QueryClientProvider client={query}>
      <TransportContext
        value={{ client: { POST: submit } } as unknown as Transport}
      >
        <ComposerDrafts value={new Map([["thread-one", draft]])}>
          <SendShortcutContext value="enter">
            <Composer
              threadId="thread-one"
              activity={{ state: "inactive" }}
              profile={{ display_name: "Alice", color: "#2563eb" }}
              unauthorized={vi.fn()}
              reconcile={vi.fn()}
              waitingGoal
              worktreeAvailable
              onCancelGoal={end}
            />
          </SendShortcutContext>
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>,
  );
  act(() => {
    draft.mode = mode;
  });
  return { draft, end, submit, query };
}

it.each(["goal", "worktree"] as const)(
  "keeps the waiting Goal and blocks a concurrently staged %s until explicitly cleared",
  async (mode) => {
    const { draft, end, submit, query } = renderWaitingGoalComposer(mode);
    const send = screen.getByRole<HTMLButtonElement>("button", {
      name: "Send",
    });
    const editor = screen.getByRole("textbox", { name: "Shared prompt" });
    expect(send.disabled).toBe(true);
    fireEvent.click(send);
    fireEvent.keyDown(editor, { key: "Enter" });
    fireEvent.keyDown(editor, { key: "Enter", ctrlKey: true });
    expect(submit).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "End Goal" }));
    expect(end).toHaveBeenCalledOnce();
    expect(draft.mode).toBe(mode);
    fireEvent.click(screen.getByRole("button", { name: "Chat options" }));
    const goalSwitch = screen.getByRole("switch", { name: "Goal" });
    expect(goalSwitch.getAttribute("aria-checked")).toBe("true");
    expect(
      screen
        .getByRole("switch", { name: "Worktree" })
        .getAttribute("aria-disabled"),
    ).toBe("true");
    fireEvent.click(goalSwitch);
    expect(end).toHaveBeenCalledTimes(2);
    expect(draft.mode).toBe(mode);
    fireEvent.click(screen.getByRole("button", { name: "Clear draft mode" }));
    expect(draft.mode).toBe("normal");
    expect(send.disabled).toBe(false);
    fireEvent.click(send);
    await waitFor(() => expect(submit).toHaveBeenCalledOnce());
    expect(submit.mock.calls[0]?.[1].body.mode).toBe("normal");
    query.clear();
  },
);

it.each(["goal", "worktree"] as const)(
  "can clear rejected %s mode without ending the waiting Goal",
  async (mode) => {
    const { draft, end, submit, query } = renderWaitingGoalComposer(mode);
    const message =
      "End the waiting Goal before starting Goal or Worktree mode.";
    act(() => {
      draft.submission = { kind: "rejected", message, raw: true };
      draft.notify();
    });
    expect(screen.getByText(message)).toBeTruthy();
    const send = screen.getByRole<HTMLButtonElement>("button", {
      name: "Send",
    });
    expect(send.disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Clear draft mode" }));
    expect(draft.mode).toBe("normal");
    expect(end).not.toHaveBeenCalled();
    expect(send.disabled).toBe(false);
    fireEvent.click(send);
    await waitFor(() => expect(submit).toHaveBeenCalledOnce());
    expect(submit.mock.calls[0]?.[1].body.mode).toBe("normal");
    query.clear();
  },
);

it.each(["pending", "unknown", "error"] as const)(
  "does not clear staged mode while the draft is locked by %s",
  (kind) => {
    const { draft, end, query } = renderWaitingGoalComposer("worktree");
    const previouslyAvailable = screen.getByRole("button", {
      name: "Clear draft mode",
    });
    act(() => {
      if (kind === "error") draft.error = "Draft connection failed";
      else
        draft.submission =
          kind === "pending"
            ? { kind, action: "send" }
            : { kind, action: "send", message: "Message delivery is unknown" };
      // Admission or a draft error can arrive before React removes the previous button.
      previouslyAvailable.click();
      draft.notify();
    });
    expect(screen.getByText("Worktree staged for next send")).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Clear draft mode" }),
    ).toBeNull();
    expect(draft.mode).toBe("worktree");
    expect(end).not.toHaveBeenCalled();
    query.clear();
  },
);

it("publishes composer controls only when the input state changes", () => {
  const draft = new ThreadDraft();
  const text = draft.doc.getText("text");
  const empty = draft.getComposerSnapshot();
  text.insert(0, "hi");
  const plain = draft.getComposerSnapshot();
  expect(plain).not.toBe(empty);
  text.insert(2, " there");
  draft.notify();
  expect(draft.getComposerSnapshot()).toBe(plain);
  text.insert(0, "/btw ");
  const side = draft.getComposerSnapshot();
  expect(side).not.toBe(plain);
  const key = draft.addAttachment("pending");
  const pending = draft.getComposerSnapshot();
  expect(pending).not.toBe(side);
  draft.doc.getMap("attachments").set(key, "failed");
  expect(draft.getComposerSnapshot()).not.toBe(pending);
  draft.doc.destroy();
});

it.each([true, false])(
  "waits for ACP steer admission and reconciles exact early evidence (%s)",
  async (early) => {
    const draft = new ThreadDraft();
    const text = draft.doc.getText("text");
    text.insert(0, "Check this");
    draft.status = "Connected";
    draft.receive({
      draft_id: "d",
      participant_id: "p",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    });
    let resolve!: (value: object) => void;
    const POST = vi.fn().mockReturnValue(
      new Promise<object>((done) => {
        resolve = done;
      }),
    );
    const attempt = submitDraft(
      draft,
      { client: { POST } } as unknown as Transport,
      "t",
      "steer",
      { receipt: "r", preview: "accepted" },
    );
    const id = POST.mock.calls[0][1].body.source_id;
    expect(draft.localInputs).toEqual([]);
    expect(text.toString()).toBe("Check this");
    draft.confirmSubmission(new Set([early ? id : "unrelated"]));
    text.insert(text.length, " next");
    resolve({ data: { receipt_id: "r", accepted: true } });
    expect(await attempt).toBe(true);
    expect(draft.observedSteer).toBeUndefined();
    if (!early) {
      expect(draft.localInputs).toMatchObject([
        {
          id,
          steerReceipt: "r",
          state: "accepted",
          parts: [{ text: "Check this" }],
        },
      ]);
      draft.finishSteers("r");
      expect(draft.localInputs[0].state).toBe("accepted");
      draft.finishSteers("next-receipt");
      expect(draft.localInputs[0].state).toBe("unconfirmed");
      draft.confirmSubmission(new Set([id]));
    }
    expect(draft.localInputs).toEqual([]);
    expect(text.toString()).toBe(" next");
    draft.doc.destroy();
  },
);
