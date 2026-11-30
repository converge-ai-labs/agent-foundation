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
import { MemoryRouter } from "react-router";
import { TransportContext } from "../transport/context";
import type { Transport } from "../transport/client";
import { TEXT_PREVIEW_LIMIT } from "./attachment-preview-policy";
import { CopyMessage } from "./copy-message";
import { InputContent, type InputPart } from "./input-content";
import { MessageText } from "./message-text";

const reference =
  "The user's submitted text is saved in a retained input file.";
const original =
  "# Worker findings\n\nThe full report includes [details](https://example.com).";
const preview =
  "The worker reviewed the checkout flow.\nIt found a duplicate request.";
const threadMessage = {
  source_thread_id: "thread-worker",
  source_thread_title: "Worker",
};

function longPart({
  body = original,
  retainedPreview = preview,
  source = false,
  composer = false,
  size = new TextEncoder().encode(body).length,
}: {
  body?: string;
  retainedPreview?: string | null;
  source?: boolean;
  composer?: boolean;
  size?: number;
} = {}): InputPart {
  return {
    kind: "user",
    text: reference,
    metadata: {
      ...(composer ? { source_id: "input-composer" } : {}),
      preview: retainedPreview,
      harness_ui: {
        long_text: true,
        characters: 12450,
        attachment: {
          attachment_id: "att-long",
          name: "input-text-2.txt",
          media_type: "text/plain",
          size,
        },
        ...(source ? { thread_message: threadMessage } : {}),
        ...(composer ? { composer: { index: 1 } } : {}),
      },
    },
  };
}

function uploaded(name: string, type: string): InputPart {
  return {
    kind: "user",
    text: "File reference",
    metadata: {
      harness_ui: {
        attachment: { attachment_id: name, name, media_type: type, size: 12 },
      },
    },
  };
}

function mount(
  parts: InputPart[],
  fetch = vi.fn().mockImplementation(async () => new Response(original)),
  threadId: string | null = "thread-lead",
) {
  return {
    fetch,
    ...render(
      <MemoryRouter>
        <TransportContext value={{ fetch } as unknown as Transport}>
          <InputContent
            parts={parts}
            threadId={threadId ?? undefined}
            renderText={(text) => <MessageText text={text} />}
          />
        </TransportContext>
      </MemoryRouter>,
    ),
  };
}

function disclose(name = "Show full message", expanded = false) {
  const button = screen.getByRole("button", { name, expanded });
  fireEvent.click(button);
  return button;
}

beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("prefetches an attributed message on hover and opens Markdown and the file viewer with one disclosure", async () => {
  const { fetch } = mount([
    longPart({ source: true }),
    uploaded("notes.txt", "text/plain"),
  ]);
  expect(
    screen.getByText(/The worker reviewed the checkout flow/),
  ).toBeTruthy();
  expect(screen.getByText("12,450 chars")).toBeTruthy();
  expect(screen.queryByText(/input-text-2.txt/)).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
  const toggle = screen.getByRole("button", {
    name: "Show message",
    expanded: false,
  });
  fireEvent.pointerEnter(toggle);
  expect(fetch.mock.calls[0][0]).toBe(
    "/api/threads/thread-lead/attachments/att-long",
  );
  fireEvent.click(toggle);
  const reader = await screen.findByRole("region", { name: "Full message" });
  expect(
    within(reader).getByRole("heading", { name: "Worker findings" }),
  ).toBeTruthy();
  expect(within(reader).getByRole("link", { name: "details" })).toBeTruthy();
  expect(toggle.getAttribute("aria-expanded")).toBe("true");
  expect(
    screen.queryByRole("button", { name: "Show full message" }),
  ).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Open in viewer" }));
  const dialog = await screen.findByRole("dialog", {
    name: "input-text-2.txt",
  });
  expect(within(dialog).getByText("What the model sees")).toBeTruthy();
  fireEvent.click(
    within(dialog).getByRole("button", { name: "Next attachment" }),
  );
  expect(await screen.findByRole("dialog", { name: "notes.txt" })).toBeTruthy();
});

it.each([false, true])(
  "shows composer text verbatim and preserves surrounding parts (mixed: %s)",
  async (mixed) => {
    const parts = [longPart({ composer: true })];
    if (mixed) {
      parts.unshift({ kind: "user", text: "Short input" });
      parts.push(uploaded("photo.png", "image/png"));
    }
    mount(parts);
    const teaser = screen.getByText(/The worker reviewed/);
    if (mixed) {
      expect(
        screen.getByText("Short input").compareDocumentPosition(teaser) &
          Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
      expect(
        teaser.compareDocumentPosition(
          screen.getByRole("button", { name: "Preview photo.png" }),
        ) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
    }
    const toggle = disclose();
    const reader = await screen.findByRole("region", { name: "Full message" });
    expect(reader.textContent).toBe(original);
    expect(within(reader).queryByRole("heading")).toBeNull();
    expect(screen.getByRole("button", { name: "Open in viewer" })).toBeTruthy();
    expect(disclose("Show less", true)).toBe(toggle);
    expect(screen.queryByRole("region", { name: "Full message" })).toBeNull();
    disclose();
    fireEvent.click(screen.getByRole("button", { name: "Open in viewer" }));
    expect(
      await screen.findByRole("dialog", { name: "input-text-2.txt" }),
    ).toBeTruthy();
  },
);

it("lets the keyboard enter the reader and viewer immediately after opening", async () => {
  const user = userEvent.setup();
  mount([longPart({ composer: true })]);
  const toggle = screen.getByRole("button", { name: "Show full message" });
  toggle.focus();
  await user.keyboard("{Enter}");
  const reader = await screen.findByRole("region", { name: "Full message" });
  await user.tab();
  expect(document.activeElement).toBe(reader);
  await user.tab();
  expect(document.activeElement).toBe(
    screen.getByRole("button", { name: "Open in viewer" }),
  );
});

it("fetches legacy previews only when visible and uses a bounded Unicode excerpt", async () => {
  let intersect!: (visible: boolean) => void;
  const observed = vi.fn();
  const disconnect = vi.fn();
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
        intersect = (visible) => callback([{ isIntersecting: visible }]);
      }
      observe = observed;
      disconnect = disconnect;
    },
  );
  const body = " \u0000" + "🚀".repeat(420) + "\nLegacy ending";
  const fetch = vi.fn().mockImplementation(async () => new Response(body));
  const view = mount(
    [longPart({ body, retainedPreview: null, source: true })],
    fetch,
  );
  expect(screen.getByText("Long text · 12,450 chars")).toBeTruthy();
  expect(observed).toHaveBeenCalledOnce();
  act(() => intersect(false));
  expect(fetch).not.toHaveBeenCalled();
  act(() => intersect(true));
  expect(await screen.findByText("🚀".repeat(399) + "…")).toBeTruthy();
  disclose("Show message");
  expect(
    (await screen.findByRole("region", { name: "Full message" })).textContent,
  ).toContain("Legacy ending");
  expect(fetch).toHaveBeenCalledOnce();
  view.unmount();
  expect(disconnect).toHaveBeenCalled();
});

it("aborts a legacy fetch after unmount and uses a label when no Thread is available", () => {
  const fetch = vi.fn(() => new Promise<Response>(() => {}));
  let intersect!: () => void;
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
        intersect = () => callback([{ isIntersecting: true }]);
      }
      observe() {}
      disconnect() {}
    },
  );
  const part = longPart({ retainedPreview: null });
  const mounted = mount([part], fetch);
  act(intersect);
  const signal = (fetch.mock.calls as unknown as [string, RequestInit][])[0][1]
    .signal!;
  expect(signal.aborted).toBe(false);
  mounted.unmount();
  expect(signal.aborted).toBe(true);
  mount([part], fetch, null);
  expect(screen.getByText("Long text · 12,450 chars")).toBeTruthy();
  disclose();
  expect(screen.getByText("Long text is unavailable here.")).toBeTruthy();
  expect(fetch).toHaveBeenCalledOnce();
});

it("discloses the size limit without fetching, then supports explicit download", async () => {
  const observer = vi.fn();
  vi.stubGlobal("IntersectionObserver", observer);
  const writeText = vi.fn();
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  const click = vi
    .spyOn(HTMLAnchorElement.prototype, "click")
    .mockImplementation(() => {});
  vi.stubGlobal(
    "URL",
    class extends URL {
      static createObjectURL = vi.fn(() => "blob:long-text");
      static revokeObjectURL = vi.fn();
    },
  );
  const { fetch } = mount([
    longPart({ size: TEXT_PREVIEW_LIMIT + 1, retainedPreview: null }),
  ]);
  expect(screen.getByText("Long text · 12,450 chars")).toBeTruthy();
  const toggle = screen.getByRole("button", { name: "Show full message" });
  fireEvent.focus(toggle);
  disclose();
  expect(observer).not.toHaveBeenCalled();
  expect(fetch).not.toHaveBeenCalled();
  expect(screen.getByText(/Inline preview is limited to 512 KiB/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Copy message" }));
  expect((await screen.findByRole("alert")).textContent).toMatch(
    /too large to copy/,
  );
  expect(writeText).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "Open details" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Download" }));
  await waitFor(() => expect(click).toHaveBeenCalledOnce());
  expect((click.mock.contexts[0] as HTMLAnchorElement).download).toBe(
    "input-text-2.txt",
  );
  expect(fetch).toHaveBeenCalledOnce();
});

it("recovers from an inline load error and skips Markdown for heavier text", async () => {
  const text = `${original}\n${"x".repeat(129 * 1024)}`;
  const fetch = vi
    .fn()
    .mockRejectedValueOnce(new Error("Unavailable"))
    .mockImplementation(async () => new Response(text));
  mount([longPart({ body: text, source: true })], fetch);
  disclose("Show message");
  expect(screen.getByRole("status").textContent).toBe("Loading message…");
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Could not load the full message.",
  );
  expect(screen.getByRole("button", { name: "Download" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  const region = await screen.findByRole("region", { name: "Full message" });
  expect(region.textContent).toBe(text);
  expect(within(region).queryByRole("heading")).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("copies the original from a collapsed message without the file reference or ordinary attachment", async () => {
  const text =
    "\uFEFF  Original Markdown\r\n\x00" + "**More text**\n".repeat(40);
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  const fetch = vi
    .fn()
    .mockRejectedValueOnce(new Error("Offline"))
    .mockImplementation(async () => new Response(text));
  mount(
    [
      { kind: "user", text: "Intro" },
      longPart({ body: text, source: true }),
      uploaded("notes.txt", "text/plain"),
    ],
    fetch,
  );
  fireEvent.click(screen.getByRole("button", { name: "Copy message" }));
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Could not load the full message to copy",
  );
  expect(writeText).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Copy message" }));
  expect(await screen.findByRole("button", { name: "Copied" })).toBeTruthy();
  expect(writeText).toHaveBeenCalledExactlyOnceWith(`Intro\n\n${text}`);
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("starts an asynchronous clipboard write within the copy gesture", async () => {
  let finish!: (response: Response) => void;
  const fetch = vi.fn(
    () =>
      new Promise<Response>((resolve) => {
        finish = resolve;
      }),
  );
  class Item {
    constructor(readonly formats: Record<string, Promise<Blob>>) {}
  }
  const write = vi.fn(async ([item]: Item[]) => {
    const data = await item.formats["text/plain"];
    expect(data.type).toBe("text/plain");
  });
  vi.stubGlobal("ClipboardItem", Item);
  vi.stubGlobal("navigator", { clipboard: { write } });
  mount([longPart()], fetch);
  fireEvent.click(screen.getByRole("button", { name: "Copy message" }));
  expect(write).toHaveBeenCalledOnce();
  finish(new Response(original));
  expect(await screen.findByRole("button", { name: "Copied" })).toBeTruthy();
});

it("cancels a pending long-text copy when a newer message is copied", async () => {
  let finish!: (response: Response) => void;
  const fetch = vi.fn(
    (_path: string, _options: RequestInit) =>
      new Promise<Response>((resolve) => {
        finish = resolve;
      }),
  );
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  const older = mount([longPart()], fetch);
  const newer = render(<CopyMessage text="Newer choice" />);
  fireEvent.click(
    within(older.container).getByRole("button", { name: "Copy message" }),
  );
  fireEvent.click(
    within(newer.container).getByRole("button", { name: "Copy message" }),
  );
  expect(fetch.mock.calls[0][1].signal?.aborted).toBe(true);
  finish(new Response(original));
  await within(newer.container).findByRole("button", { name: "Copied" });
  await waitFor(() =>
    expect(
      within(older.container)
        .getByRole("button", { name: "Copy message" })
        .hasAttribute("disabled"),
    ).toBe(false),
  );
  expect(writeText).toHaveBeenCalledExactlyOnceWith("Newer choice");
});
