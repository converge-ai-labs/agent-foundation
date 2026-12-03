// @vitest-environment jsdom
import { i18n } from "../i18n";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { TransportContext } from "../transport/context";
import {
  isConnectionError,
  NetworkError,
  type Transport,
} from "../transport/client";
import { ConnectivityStore } from "../transport/connectivity";
import { Desktop, type BrowserScale } from "./desktop";
import { ReturnToChat } from "../native/capture";

vi.mock("./annotation-editor", () => ({
  default: ({
    onClose,
    onCopied,
  }: {
    onClose: () => void;
    onCopied: () => void;
  }) => (
    <div role="dialog" aria-label="Screenshot editor">
      <button onClick={onClose}>Cancel screenshot</button>
      <button onClick={onCopied}>Copy screenshot</button>
    </div>
  ),
}));

const preview = vi.hoisted(() => ({ connect: vi.fn() }));
vi.mock("./window-preview", () => ({ connectWindowPreview: preview.connect }));

const { connections, controls } = vi.hoisted(() => ({
  controls: { autoConnect: true, painted: true },
  connections: [] as (EventTarget & {
    viewOnly: boolean;
    disconnect: ReturnType<typeof vi.fn>;
    sendKey: ReturnType<typeof vi.fn>;
    clipboardPasteFrom: ReturnType<typeof vi.fn>;
    canvas: HTMLCanvasElement;
    getImageData: () => {
      width: number;
      height: number;
      data: Uint8ClampedArray;
    };
  })[],
}));
vi.mock("@novnc/novnc", () => ({
  default: class extends EventTarget {
    viewOnly = false;
    disconnect = vi.fn();
    focus = vi.fn();
    clipboardPasteFrom = vi.fn();
    sendKey = vi.fn();
    getImageData = () => ({
      width: 800,
      height: 600,
      data: new Uint8ClampedArray([0, 0, 0, 255]),
    });
    canvas: HTMLCanvasElement;
    constructor(root: HTMLElement) {
      super();
      this.canvas = document.createElement("canvas");
      this.canvas.width = 800;
      this.canvas.height = 600;
      root.appendChild(this.canvas);
      connections.push(this);
      if (controls.autoConnect)
        setTimeout(() => this.dispatchEvent(new Event("connect")), 0);
    }
  },
}));
beforeEach(() => {
  controls.autoConnect = controls.painted = true;
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
    putImageData: vi.fn(),
    getImageData: () => ({ data: [0, 0, 0, controls.painted ? 255 : 0] }),
  } as unknown as CanvasRenderingContext2D);
});
afterEach(async () => {
  cleanup();
  await i18n.changeLanguage("en");
  connections.length = 0;
  vi.useRealTimers();
  vi.restoreAllMocks();
});

async function show(
  returnToChat = vi.fn(),
  platform: "linux" | "macos" = "linux",
  onReconnectControl = vi.fn(),
  connectivity?: ConnectivityStore,
) {
  const post = vi.fn(
    async (
      _url: string,
      options: { body: { control_token: string }; signal?: AbortSignal },
    ) => ({
      data: {
        protocol: platform === "macos" ? "jpeg" : "vnc",
        ticket: "fixture-ticket",
        password: "fixture-password",
        control: !!options.body.control_token,
      },
    }),
  );
  // The transport identity must remain stable across ordinary local updates.
  const client = { POST: post };
  const renderView = (
    token = "",
    scale: BrowserScale = "fit",
    busy = false,
  ) => (
    <TransportContext value={{ client, connectivity } as unknown as Transport}>
      <ReturnToChat value={returnToChat}>
        <Desktop
          threadId="thread-a"
          session={{
            platform,
            session_id: "binding-a",
            status: "ready",
            control: token ? "human" : "agent",
          }}
          controlToken={token}
          busy={busy}
          onReconnectControl={onReconnectControl}
          scale={scale}
        />
      </ReturnToChat>
    </TransportContext>
  );
  const rendered = render(renderView());
  await waitFor(() =>
    expect(screen.getByRole("status").textContent).toBe("Watching"),
  );
  return {
    post,
    update: (token = "", scale: BrowserScale = "fit", busy = false) =>
      rendered.rerender(renderView(token, scale, busy)),
    unmount: rendered.unmount,
  };
}

it("uses noVNC for read-only viewing and shows the temporary control hint only on click", async () => {
  await show();
  expect(connections[0].viewOnly).toBe(true);
  const guard = screen.getByRole("button", { name: "Read-only browser" });
  vi.useFakeTimers();
  fireEvent.pointerEnter(guard);
  fireEvent.focus(guard);
  expect(screen.queryByText("Take control to interact")).toBeNull();
  fireEvent.click(guard);
  expect(screen.getByText("Take control to interact")).toBeTruthy();
  act(() => vi.advanceTimersByTime(3000));
  expect(screen.queryByText("Take control to interact")).toBeNull();
});

it("resizes the local viewing surface without reconnecting or changing native input authority", async () => {
  const view = await show();
  view.update("", "200");
  await waitFor(() =>
    expect(
      document.querySelector<HTMLElement>("[data-browser-screen]")?.style.width,
    ).toBe("1600px"),
  );
  expect(connections).toHaveLength(1);
  expect(connections[0].disconnect).not.toHaveBeenCalled();
  view.update("", "fit");
  expect(
    document.querySelector<HTMLElement>("[data-browser-screen]")?.style.width,
  ).toBe("");
});

it.each([
  ["disconnect", "Disconnected"],
  ["securityfailure", "Connection rejected"],
])("reconnects with fresh viewer access after %s", async (event, message) => {
  const view = await show();
  act(() => connections[0].dispatchEvent(new Event(event)));
  expect(screen.getByRole("status").textContent).toBe(message);
  fireEvent.click(screen.getByRole("button", { name: "Reconnect" }));
  await waitFor(() => expect(connections).toHaveLength(2));
  await waitFor(() =>
    expect(screen.getByRole("status").textContent).toBe("Watching"),
  );
  expect(view.post).toHaveBeenCalledTimes(2);
  expect(view.post).toHaveBeenLastCalledWith(
    expect.stringContaining("/access"),
    expect.objectContaining({
      body: { session_id: "binding-a", control_token: "" },
    }),
  );
});

it("requests fresh native control access on takeover and revokes the old connection on handback", async () => {
  const view = await show();
  view.update("controller-a");
  await waitFor(() => expect(connections).toHaveLength(2));
  await waitFor(() => expect(connections[1].viewOnly).toBe(false));
  expect(connections[0].disconnect).toHaveBeenCalledOnce();
  expect(view.post).toHaveBeenLastCalledWith(
    expect.stringContaining("/access"),
    expect.objectContaining({
      body: { session_id: "binding-a", control_token: "controller-a" },
    }),
  );
  view.update();
  await waitFor(() => expect(connections).toHaveLength(3));
  expect(connections[2].viewOnly).toBe(true);
  expect(connections[1].disconnect).toHaveBeenCalledOnce();
});

it("focuses the local IME input on takeover and removes it on handback", async () => {
  const view = await show();
  expect(
    screen.queryByRole("textbox", { name: "Remote browser keyboard input" }),
  ).toBeNull();
  view.update("controller-a");
  const input = await screen.findByRole("textbox", {
    name: "Remote browser keyboard input",
  });
  await waitFor(() => expect(document.activeElement).toBe(input));
  fireEvent.compositionStart(input);
  fireEvent.compositionEnd(input, { data: "你好" });
  await waitFor(() =>
    expect(connections[1].clipboardPasteFrom).toHaveBeenCalledWith("你好"),
  );
  expect(connections[1].sendKey).toHaveBeenCalledWith(118, "KeyV");
  const count = connections[1].clipboardPasteFrom.mock.calls.length;
  view.update();
  await waitFor(() => expect(connections).toHaveLength(3));
  expect(
    screen.queryByRole("textbox", { name: "Remote browser keyboard input" }),
  ).toBeNull();
  fireEvent.compositionEnd(input, { data: "不要发送" });
  expect(connections[1].clipboardPasteFrom).toHaveBeenCalledTimes(count);
});

it("captures a read-only framebuffer without acquiring control or reconnecting", async () => {
  const view = await show();
  const capture = screen.getByRole("button", {
    name: "Capture and annotate screenshot",
  });
  fireEvent.click(capture);
  await screen.findByRole("dialog", { name: "Screenshot editor" });
  expect(view.post).toHaveBeenCalledOnce();
  expect(connections).toHaveLength(1);
  expect(connections[0].viewOnly).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Cancel screenshot" }));
  await waitFor(() => expect(document.activeElement).toBe(capture));
  expect(connections[0].viewOnly).toBe(true);
});
it("reports capture failures without needing remote input authority", async () => {
  await show();
  vi.spyOn(connections[0], "getImageData").mockReturnValue({
    width: 0,
    height: 0,
    data: new Uint8ClampedArray(),
  });
  fireEvent.click(
    screen.getByRole("button", { name: "Capture and annotate screenshot" }),
  );
  expect(
    screen.getByText("Wait for a browser frame before capturing."),
  ).toBeTruthy();
});

it("suspends controller input while editing and returns to chat after copy", async () => {
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
    putImageData: vi.fn(),
    getImageData: () => ({ data: [0, 0, 0, controls.painted ? 255 : 0] }),
  } as unknown as CanvasRenderingContext2D);
  const returnToChat = vi.fn();
  const view = await show(returnToChat);
  view.update("controller-a");
  const input = await screen.findByRole("textbox", {
    name: "Remote browser keyboard input",
  });
  await waitFor(() => expect(document.activeElement).toBe(input));
  fireEvent.click(
    screen.getByRole("button", { name: "Capture and annotate screenshot" }),
  );
  await screen.findByRole("dialog", { name: "Screenshot editor" });
  expect(connections[1].viewOnly).toBe(true);
  connections[1].sendKey.mockClear();
  fireEvent.compositionEnd(input, { data: "local annotation" });
  fireEvent.keyDown(input, { key: "a", code: "KeyA" });
  await Promise.resolve();
  expect(connections[1].sendKey).not.toHaveBeenCalled();
  const focus = vi.spyOn(input, "focus");
  fireEvent.click(screen.getByRole("button", { name: "Copy screenshot" }));
  await waitFor(() => expect(returnToChat).toHaveBeenCalledOnce());
  expect(focus).not.toHaveBeenCalled();
  expect(connections[1].viewOnly).toBe(false);
  expect(connections).toHaveLength(2);
  expect(connections[1].disconnect).not.toHaveBeenCalled();
});

it("keeps Mac preview read-only during pause, supports capture and clears it on reconnect", async () => {
  const stops: ReturnType<typeof vi.fn>[] = [];
  let fail!: () => void;
  preview.connect.mockImplementation((_url, canvas, rendered, failed) => {
    canvas.width = 800;
    canvas.height = 600;
    fail = failed;
    rendered();
    const stop = vi.fn(() => {
      canvas.width = canvas.height = 0;
    });
    stops.push(stop);
    return stop;
  });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
    putImageData: vi.fn(),
    getImageData: () => ({ width: 800, height: 600, data: [0, 0, 0, 255] }),
  } as unknown as CanvasRenderingContext2D);
  const view = await show(vi.fn(), "macos");
  expect(connections).toHaveLength(0);
  expect(
    screen.queryByRole("button", { name: "Read-only browser" }),
  ).toBeNull();
  const first = document.querySelector<HTMLCanvasElement>(
    "[data-browser-screen] canvas",
  )!;
  fireEvent.click(
    screen.getByRole("button", { name: "Capture and annotate screenshot" }),
  );
  await screen.findByRole("dialog", { name: "Screenshot editor" });
  fireEvent.click(screen.getByRole("button", { name: "Cancel screenshot" }));
  view.update("pause-token");
  await waitFor(() => expect(stops).toHaveLength(2));
  expect(stops[0]).toHaveBeenCalledOnce();
  expect(first.width).toBe(0);
  expect(connections).toHaveLength(0);
  expect(
    screen.queryByRole("textbox", { name: "Remote browser keyboard input" }),
  ).toBeNull();
  act(() => fail());
  expect(screen.getByRole("status").textContent).toContain(
    "Automation can continue",
  );
  fireEvent.click(screen.getByRole("button", { name: "Reconnect" }));
  await waitFor(() => expect(stops).toHaveLength(3));
  expect(view.post).toHaveBeenCalledTimes(3);
});

it("keeps a retained picture visibly pending and blocks input until the new frame arrives", async () => {
  const view = await show();
  controls.painted = false;
  view.update("controller-a");
  await waitFor(() => expect(connections).toHaveLength(2));
  await waitFor(() =>
    expect(screen.getByRole("status").textContent).toBe(
      "Waiting for the first frame…",
    ),
  );
  expect(
    document
      .querySelector('[data-browser-frame="retained"]')
      ?.hasAttribute("hidden"),
  ).toBe(false);
  expect(
    document.querySelector("[data-browser-screen]")?.hasAttribute("inert"),
  ).toBe(true);
  expect(connections[1].viewOnly).toBe(true);
  controls.painted = true;
  await waitFor(() =>
    expect(screen.getByRole("status").textContent).toBe("You have control"),
  );
  await waitFor(() => expect(connections[1].viewOnly).toBe(false));
  expect(
    document
      .querySelector('[data-browser-frame="retained"]')
      ?.hasAttribute("hidden"),
  ).toBe(true);
});

it("does not enable native input while a lifecycle command is pending", async () => {
  const view = await show();
  view.update("controller-a", "fit", true);
  await waitFor(() => expect(connections).toHaveLength(2));
  await waitFor(() =>
    expect(screen.getByRole("status").textContent).toBe("Automation paused"),
  );
  expect(connections[1].viewOnly).toBe(true);
  view.update("controller-a");
  await waitFor(() => expect(connections[1].viewOnly).toBe(false));
});

it.each(["handshake", "first frame"])(
  "bounds a stalled %s and ignores late connect events",
  async (phase) => {
    const retry = vi.fn();
    const view = await show(vi.fn(), "linux", retry);
    controls.autoConnect = false;
    controls.painted = phase !== "first frame";
    view.update("controller-a");
    await waitFor(() => expect(connections).toHaveLength(2));
    if (phase === "first frame")
      act(() => connections[1].dispatchEvent(new Event("connect")));
    vi.useFakeTimers();
    // Start another attempt with fake time so the connection deadline is deterministic.
    view.update("controller-b");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    const connection = connections.at(-1)!;
    if (phase === "first frame")
      act(() => connection.dispatchEvent(new Event("connect")));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15000);
    });
    expect(screen.getByRole("status").textContent).toContain(
      "Connection timed out",
    );
    expect(connection.disconnect).toHaveBeenCalled();
    controls.painted = true;
    act(() => connection.dispatchEvent(new Event("connect")));
    expect(connection.viewOnly).toBe(true);
    expect(
      document.querySelector("[data-browser-screen]")?.hasAttribute("inert"),
    ).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Reconnect control" }));
    expect(retry).toHaveBeenCalledOnce();
  },
);

it("requests renewed control after controller loss instead of reusing revoked credentials", async () => {
  const retry = vi.fn();
  const view = await show(vi.fn(), "linux", retry);
  view.update("controller-a");
  await waitFor(() =>
    expect(screen.getByRole("status").textContent).toBe("You have control"),
  );
  act(() => connections[1].dispatchEvent(new Event("disconnect")));
  const attempts = view.post.mock.calls.length;
  fireEvent.click(screen.getByRole("button", { name: "Reconnect control" }));
  expect(retry).toHaveBeenCalledOnce();
  expect(view.post).toHaveBeenCalledTimes(attempts);
  expect(
    document.querySelector("[data-browser-screen]")?.hasAttribute("inert"),
  ).toBe(true);
  view.update("controller-b");
  await waitFor(() =>
    expect(screen.getByRole("status").textContent).toBe("You have control"),
  );
});

it.each(["timeout", "handback", "unmount"])(
  "aborts pending admission on %s and ignores a late access response",
  async (end) => {
    const view = await show();
    let resolve!: (value: Awaited<ReturnType<typeof view.post>>) => void;
    view.post.mockReturnValueOnce(new Promise((done) => (resolve = done)));
    vi.useFakeTimers();
    view.update("controller-a");
    const signal = view.post.mock.calls.at(-1)![1].signal!;
    expect(signal.aborted).toBe(false);
    if (end === "timeout") {
      await act(async () => vi.advanceTimersByTimeAsync(15000));
      expect(screen.getByRole("status").textContent).toContain(
        "Connection timed out",
      );
    } else if (end === "handback") {
      view.update();
      await act(async () => vi.advanceTimersByTimeAsync(1));
    } else {
      view.unmount();
    }
    expect(signal.aborted).toBe(true);
    const count = connections.length;
    await act(async () => {
      resolve({
        data: {
          protocol: "vnc",
          ticket: "late-ticket",
          password: "late-password",
          control: true,
        },
      });
      await Promise.resolve();
    });
    expect(connections).toHaveLength(count);
    expect(connections.every((connection) => connection.viewOnly)).toBe(true);
  },
);

it("switches language without replaying access or replacing the keyboard draft", async () => {
  const view = await show();
  view.update("controller-token");
  await screen.findByText("You have control");
  const connection = connections.at(-1)!;
  const posts = view.post.mock.calls.length;
  const input = screen.getByRole("textbox", {
    name: "Remote browser keyboard input",
  }) as HTMLTextAreaElement;
  fireEvent.compositionStart(input);
  input.value = "尚未提交";
  await act(async () => {
    await i18n.changeLanguage("zh-CN");
  });
  expect(screen.getByText("你拥有控制权")).toBeTruthy();
  expect(screen.getByRole("textbox", { name: "远程浏览器键盘输入" })).toBe(
    input,
  );
  expect(input.value).toBe("尚未提交");
  expect(view.post).toHaveBeenCalledTimes(posts);
  expect(connection.disconnect).not.toHaveBeenCalled();
  act(() => connection.dispatchEvent(new Event("disconnect")));
  expect(screen.getAllByText("已断开")).toHaveLength(2);
  await act(async () => {
    await i18n.changeLanguage("en");
  });
  expect(screen.getAllByText("Disconnected")).toHaveLength(2);
  expect(view.post).toHaveBeenCalledTimes(posts);
});

it("keeps a third-party clipboard error raw across language changes", async () => {
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const view = await show();
  view.update("controller-a");
  const input = await screen.findByRole("textbox", {
    name: "Remote browser keyboard input",
  });
  await waitFor(() => expect(connections).toHaveLength(2));
  connections[1].clipboardPasteFrom.mockImplementation(() => {
    throw new Error(
      "Clipboard text exceeds 64 Ki characters. Nothing was transferred.",
    );
  });
  fireEvent.compositionStart(input);
  fireEvent.compositionEnd(input, { data: "example" });
  const message =
    "Clipboard text exceeds 64 Ki characters. Nothing was transferred.";
  await screen.findByText(message);
  const requests = view.post.mock.calls.length;
  await act(async () => {
    await i18n.changeLanguage("zh-CN");
  });
  expect(screen.getByText(message)).toBeTruthy();
  expect(view.post).toHaveBeenCalledTimes(requests);
});

it("copies rejected remote text from the notice and removes the action on handback", async () => {
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  try {
    const view = await show();
    view.update("controller-a");
    await screen.findByRole("textbox", {
      name: "Remote browser keyboard input",
    });
    const offer = async (text: string) => {
      writeText.mockRejectedValueOnce(
        new DOMException("blocked", "NotAllowedError"),
      );
      await act(async () => {
        connections[1].dispatchEvent(
          new CustomEvent("clipboard", { detail: { text } }),
        );
      });
      return screen.findByRole("button", { name: "Copy remote text" });
    };
    const copy = await offer("remote text");
    copy.focus();
    fireEvent.click(copy);
    expect(writeText).toHaveBeenLastCalledWith("remote text");
    await waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "Copy remote text" }),
      ).toBeNull(),
    );
    const input = screen.getByRole("textbox", {
      name: "Remote browser keyboard input",
    });
    input.focus();
    const expired = await offer("must stay remote");
    view.update();
    expect(
      screen.queryByRole("button", { name: "Copy remote text" }),
    ).toBeNull();
    const writes = writeText.mock.calls.length;
    fireEvent.click(expired);
    expect(writeText).toHaveBeenCalledTimes(writes);
  } finally {
    vi.unstubAllGlobals();
  }
});

it("reattaches after verified listener recovery as an observer even with a retained control token", async () => {
  const connectivity = new ConnectivityStore(isConnectionError, vi.fn());
  const probe = vi.fn(async () => () => {});
  const stop = connectivity.start(probe, vi.fn());
  const takeover = vi.fn();
  const view = await show(vi.fn(), "linux", takeover, connectivity);
  view.update("explicit-control-token");
  await waitFor(() => expect(connections.at(-1)?.viewOnly).toBe(false));
  probe.mockRejectedValueOnce(new NetworkError(null));
  act(() => connections.at(-1)?.dispatchEvent(new Event("disconnect")));
  await waitFor(() =>
    expect(connectivity.getSnapshot().phase).toBe("unreachable"),
  );
  expect(
    document
      .querySelector("[data-browser-frame=retained]")
      ?.hasAttribute("hidden"),
  ).toBe(false);
  act(() => connectivity.retryNow());
  await waitFor(() => expect(connections.length).toBe(3));
  expect(view.post.mock.calls.at(-1)?.[1].body.control_token).toBeUndefined();
  expect(connections.at(-1)?.viewOnly).toBe(true);
  expect(connections.at(-1)?.sendKey).not.toHaveBeenCalled();
  expect(takeover).not.toHaveBeenCalled();
  stop();
});
