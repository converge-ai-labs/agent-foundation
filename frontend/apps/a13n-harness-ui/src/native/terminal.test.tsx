// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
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
import { useState, type ReactNode } from "react";
import { TransportContext } from "../transport/context";
import { ApiError, type Schema, type Transport } from "../transport/client";
import TerminalScreen from "./terminal-screen";
import { AppearanceProvider } from "../appearance/react";
import { AppearanceStore } from "../appearance/store";
import { TerminalPanel } from "./terminal";
import { ComposerDrafts } from "../conversations/composer";
import { ThreadDraft, encode } from "../conversations/draft";
import * as Y from "yjs";

const emulator = vi.hoisted(() => ({
  input: (_: string) => {},
  disposed: vi.fn(),
  focused: vi.fn(),
  pasted: vi.fn(),
  resized: vi.fn(),
  selection: "",
  select: () => {},
  binary: () => {},
  searchResults: (_: { resultIndex: number; resultCount: number }) => {},
  findNext: vi.fn(() => true),
  findPrevious: vi.fn(() => true),
}));
vi.mock("@xterm/xterm", () => ({
  Terminal: class {
    options = { disableStdin: true, theme: {} };
    loadAddon() {}
    open() {}
    focus = emulator.focused;
    paste = emulator.pasted;
    reset() {}
    buffer = { active: { getLine: () => undefined } };
    registerLinkProvider() {
      return { dispose() {} };
    }
    getSelection() {
      return emulator.selection;
    }
    onSelectionChange(fn: () => void) {
      emulator.select = fn;
      return { dispose() {} };
    }
    resize = emulator.resized;
    onData(fn: (text: string) => void) {
      emulator.input = fn;
      return { dispose() {} };
    }
    onBinary(fn: () => void) {
      emulator.binary = fn;
      return { dispose() {} };
    }
    write(_text: string, done: () => void) {
      done();
    }
    dispose = emulator.disposed;
  },
}));
vi.mock("@xterm/addon-fit", () => ({
  FitAddon: class {
    proposeDimensions() {
      return { rows: 20, cols: 90 };
    }
  },
}));
vi.mock("@xterm/addon-search", () => ({
  SearchAddon: class {
    findNext = emulator.findNext;
    findPrevious = emulator.findPrevious;
    clearDecorations() {}
    onDidChangeResults(fn: typeof emulator.searchResults) {
      emulator.searchResults = fn;
      return { dispose() {} };
    }
  },
}));
vi.mock("@xterm/addon-web-links", () => ({ WebLinksAddon: class {} }));
class Socket {
  static OPEN = 1;
  static all: Socket[] = [];
  readyState = 1;
  bufferedAmount = 0;
  onopen = () => {};
  onmessage = (_: { data: string }) => {};
  onclose = (_: { code: number }) => {};
  send = vi.fn();
  close = vi.fn();
  constructor() {
    Socket.all.push(this);
  }
}
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  emulator.selection = "";
  localStorage.clear();
});
function setup(sessions: Schema<"TerminalView">[] = [view]) {
  Socket.all = [];
  // jsdom has no Web Animations implementation used by the shared modal viewport.
  Object.defineProperty(Element.prototype, "getAnimations", {
    configurable: true,
    value: () => [],
  });
  vi.stubGlobal("WebSocket", Socket);
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
  const get = vi.fn(async (url: string) => ({
    data: url === "/api/projects" ? [] : [...sessions],
  }));
  const post = vi.fn();
  const remove = vi.fn();
  const transport = {
    client: { GET: get, POST: post, DELETE: remove },
    key: "test-only",
  } as unknown as Transport;
  const appearance = new AppearanceStore(window);
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <AppearanceProvider store={appearance}>
        <QueryClientProvider client={queries}>
          <TransportContext value={transport}>{children}</TransportContext>
        </QueryClientProvider>
      </AppearanceProvider>
    );
  }
  return { Wrapper, get, post, remove, appearance, queries };
}
const view: Schema<"TerminalView"> = {
  terminal_id: "terminal-one",
  cwd: "/native/code",
  project_id: "project-one",
  shell: "/bin/sh",
  state: "running",
  exit_code: null,
  controller: null,
  control_epoch: 0,
  participants: ["participant-me"],
  output_start: 0,
  output_end: 0,
  rows: 24,
  columns: 80,
};
function emit(
  socket: Socket,
  controller: string | null,
  epoch: number,
  patch?: Partial<Schema<"TerminalView">>,
) {
  const frame: Schema<"TerminalFrame"> = {
    kind: "terminal",
    participant_id: "participant-me",
    terminal: { ...view, controller, control_epoch: epoch, ...patch },
    start: 0,
    end: 0,
    gap: false,
    data_base64: "",
  };
  fireEvent(window, new Event("focus"));
  socket.onmessage({ data: JSON.stringify(frame) });
}

it("controller controls stay disabled until acknowledgement; collapse detaches without disposing the emulator or recreating a session", async () => {
  const f = setup();
  const unauthorized = vi.fn();
  const component = render(
    <TerminalScreen id="terminal-one" visible unauthorized={unauthorized} />,
    { wrapper: f.Wrapper },
  );
  const socket = Socket.all[0];
  act(() => emit(socket, null, 0));
  fireEvent.click(screen.getByRole("button", { name: "Take control" }));
  expect(
    screen
      .getByRole("button", { name: "Confirming…" })
      .hasAttribute("disabled"),
  ).toBe(true);
  emulator.input("no pending input");
  expect(socket.send).toHaveBeenCalledTimes(1);
  emit(socket, "participant-me", 1);
  await screen.findByText(/You have control/);
  emulator.input("echo once\r");
  expect(JSON.parse(socket.send.mock.calls.at(-1)![0])).toMatchObject({
    kind: "input",
    text: "echo once\r",
    control_epoch: 1,
  });
  emit(socket, "participant-other", 2);
  await screen.findByRole("button", { name: "Take over input" });
  const count = socket.send.mock.calls.length;
  emulator.input("stale");
  expect(socket.send).toHaveBeenCalledTimes(count);
  component.rerender(
    <TerminalScreen
      id="terminal-one"
      visible={false}
      unauthorized={unauthorized}
    />,
  );
  await waitFor(() => expect(socket.close).toHaveBeenCalledTimes(1));
  expect(emulator.disposed).not.toHaveBeenCalled();
  component.rerender(
    <TerminalScreen id="terminal-one" visible unauthorized={unauthorized} />,
  );
  expect(Socket.all).toHaveLength(2);
  emit(Socket.all[1], null, 3);
  await screen.findByRole("button", { name: "Take control" });
  expect(Socket.all[1].send).not.toHaveBeenCalled();
  expect(f.post).not.toHaveBeenCalled();
});

it("creation uses the reviewed native cwd, uncertain create cannot be repeated, and process closure requires explicit confirmation", async () => {
  const sessions = [view];
  const f = setup(sessions);
  const selected = vi.fn();
  f.post.mockRejectedValue(new Error("Response lost"));
  const props = {
    visible: true,
    directory: "/native/start",
    projectId: "project-one",
    selected: "",
    select: selected,
    unauthorized: vi.fn(),
  };
  const component = render(<TerminalPanel {...props} />, {
    wrapper: f.Wrapper,
  });
  expect(screen.queryByRole("button", { name: "Choose folder…" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "New terminal" }));
  await screen.findByText("Response lost");
  expect(
    screen
      .getByRole("button", { name: "New terminal" })
      .hasAttribute("disabled"),
  ).toBe(true);
  expect(f.post.mock.calls[0]).toEqual([
    "/api/host/terminals",
    { body: { cwd: "/native/start", project_id: "project-one" } },
  ]);
  expect(selected).not.toHaveBeenCalled();
  const refresh = screen.getByRole("button", {
    name: "Refresh terminal sessions",
  });
  f.get.mockRejectedValueOnce(new Error("Refresh lost"));
  fireEvent.click(refresh);
  await screen.findByText("Refresh lost");
  expect(screen.getByRole("button", { name: "New terminal" })).toHaveProperty(
    "disabled",
    true,
  );
  fireEvent.click(refresh);
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "New terminal" })).toHaveProperty(
      "disabled",
      false,
    ),
  );
  component.rerender(<TerminalPanel {...props} selected="terminal-one" />);
  const trigger = await screen.findByRole("button", {
    name: "End session: code",
  });
  trigger.focus();
  fireEvent.click(trigger);
  const dialog = screen.getByRole("dialog", {
    name: "End this terminal session?",
  });
  const cancel = within(dialog).getByRole("button", { name: "Cancel" });
  await waitFor(() => expect(document.activeElement).toBe(cancel));
  expect(
    within(dialog).getByText(/code .*inal-one.*for everyone/),
  ).toBeTruthy();
  expect(f.remove).not.toHaveBeenCalled();
  f.remove.mockImplementation(async () => {
    sessions.length = 0;
    return { data: { ...view, state: "closed" } };
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "End session" }));
  await waitFor(() => expect(f.remove).toHaveBeenCalledTimes(1));
  expect(f.remove.mock.calls[0]).toEqual([
    "/api/host/terminals/{terminal_id}",
    { params: { path: { terminal_id: "terminal-one" } } },
  ]);
  await waitFor(() =>
    expect(
      screen
        .getAllByRole("button", { name: "New terminal" })[0]
        .hasAttribute("disabled"),
    ).toBe(false),
  );
  expect(selected).toHaveBeenLastCalledWith("");
  await waitFor(() =>
    expect(document.activeElement).toBe(
      screen.getAllByRole("button", { name: "New terminal" })[0],
    ),
  );
  f.post.mockResolvedValue({ data: view });
  fireEvent.click(
    screen.getAllByRole("button", { name: "New terminal" }).at(-1)!,
  );
  await waitFor(() => expect(f.post).toHaveBeenCalledTimes(2));
});

it("the creator claims input once after attachment, waits for acknowledgement and never reclaims on reconnect", async () => {
  const f = setup();
  f.post.mockResolvedValue({ data: view });
  const unauthorized = vi.fn();
  function Panel() {
    const [selected, select] = useState("");
    return (
      <TerminalPanel
        visible
        directory="/native/start"
        projectId="project-one"
        selected={selected}
        select={select}
        unauthorized={unauthorized}
      />
    );
  }
  render(<Panel />, { wrapper: f.Wrapper });
  fireEvent.click(screen.getByRole("button", { name: "New terminal" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  await waitFor(() => expect(Socket.all).toHaveLength(1));
  const socket = Socket.all[0];
  expect(socket.send).not.toHaveBeenCalled();
  emit(socket, null, 0);
  await screen.findByRole("button", { name: "Confirming…" });
  expect(JSON.parse(socket.send.mock.calls[0][0])).toEqual({
    kind: "control",
    control_epoch: 0,
    release: false,
  });
  emulator.input("not yet");
  expect(socket.send).toHaveBeenCalledTimes(1);
  emit(socket, "participant-me", 1);
  await screen.findByText("You have control");
  fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
  fireEvent.click(screen.getByRole("button", { name: "Reconnect" }));
  const reconnected = Socket.all[1];
  emit(reconnected, null, 2);
  await screen.findByText("Viewing only");
  expect(reconnected.send).not.toHaveBeenCalled();
  expect(f.post).toHaveBeenCalledTimes(1);
});

it("a creator attachment does not take over from someone who already claimed the new session", async () => {
  const f = setup();
  const claimCreated = vi.fn(() => true);
  render(
    <TerminalScreen
      id="terminal-one"
      visible
      claimCreated={claimCreated}
      unauthorized={vi.fn()}
    />,
    { wrapper: f.Wrapper },
  );
  emit(Socket.all[0], "participant-other", 1);
  await screen.findByRole("button", { name: "Take over input" });
  expect(claimCreated).toHaveBeenCalledTimes(1);
  expect(Socket.all[0].send).not.toHaveBeenCalled();
});

it("only shows the current Project's terminals and never ends another Project's sessions on navigation", async () => {
  const other = {
    ...view,
    terminal_id: "terminal-other",
    project_id: "project-two",
    cwd: "/other/work",
  };
  const f = setup([
    view,
    other,
    {
      ...view,
      terminal_id: "terminal-unassigned",
      project_id: null,
      cwd: "/unassigned",
    },
  ]);
  const props = {
    visible: true,
    directory: "/native",
    projectId: "project-one",
    selected: "",
    select: vi.fn(),
    unauthorized: vi.fn(),
  };
  const component = render(<TerminalPanel {...props} />, {
    wrapper: f.Wrapper,
  });
  await screen.findByRole("button", { name: "code" });
  expect(screen.queryByRole("button", { name: "work" })).toBeNull();
  expect(screen.queryByRole("button", { name: "unassigned" })).toBeNull();
  component.rerender(
    <TerminalPanel
      {...props}
      projectId="project-two"
      directory="/other"
      selected="terminal-one"
    />,
  );
  await screen.findByRole("button", { name: "work" });
  expect(screen.queryByRole("button", { name: "code" })).toBeNull();
  expect(screen.queryByRole("button", { name: "End session" })).toBeNull();
  expect(f.remove).not.toHaveBeenCalled();
  expect(f.post).not.toHaveBeenCalled();
  component.rerender(<TerminalPanel {...props} projectId="" directory="" />);
  expect(
    screen
      .getByRole("button", { name: "New terminal" })
      .hasAttribute("disabled"),
  ).toBe(true);
});

it("a terminal creation completing after a Project switch cannot select a terminal in the new Project", async () => {
  const f = setup();
  let finish!: (value: { data: Schema<"TerminalView"> }) => void;
  f.post.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const props = {
    visible: true,
    directory: "/native",
    projectId: "project-one",
    selected: "",
    select: vi.fn(),
    unauthorized: vi.fn(),
  };
  const component = render(<TerminalPanel {...props} />, {
    wrapper: f.Wrapper,
  });
  fireEvent.click(screen.getByRole("button", { name: "New terminal" }));
  component.rerender(
    <TerminalPanel {...props} projectId="project-two" directory="/other" />,
  );
  finish({ data: view });
  await waitFor(() =>
    expect(
      screen
        .getAllByRole("button", { name: "New terminal" })[0]
        .hasAttribute("disabled"),
    ).toBe(false),
  );
  expect(props.select).not.toHaveBeenCalled();
  expect(f.remove).not.toHaveBeenCalled();
});

it.each(["project-two", ""])(
  "a terminal link outside Project %s cannot attach or report active focus",
  async (projectId) => {
    const f = setup();
    const onActive = vi.fn();
    render(
      <TerminalPanel
        visible
        directory="/other"
        projectId={projectId}
        selected="terminal-one"
        select={vi.fn()}
        onActive={onActive}
        unauthorized={vi.fn()}
      />,
      { wrapper: f.Wrapper },
    );
    await screen.findByText(
      "This terminal belongs to another project. Open a chat in that project to view it.",
    );
    expect(onActive).toHaveBeenLastCalledWith("");
    expect(onActive.mock.calls.some(([id]) => id)).toBe(false);
    expect(Socket.all).toHaveLength(0);
    expect(f.post).not.toHaveBeenCalled();
  },
);

it("keeps explicit disconnect across hide/show without recreating a screen", async () => {
  const f = setup();
  const unauthorized = vi.fn();
  const component = render(
    <TerminalScreen id="terminal-one" visible unauthorized={unauthorized} />,
    { wrapper: f.Wrapper },
  );
  emit(Socket.all[0], null, 0);
  fireEvent.click(await screen.findByRole("button", { name: "Disconnect" }));
  component.rerender(
    <TerminalScreen
      id="terminal-one"
      visible={false}
      unauthorized={unauthorized}
    />,
  );
  component.rerender(
    <TerminalScreen id="terminal-one" visible unauthorized={unauthorized} />,
  );
  expect(Socket.all).toHaveLength(1);
  expect(emulator.disposed).not.toHaveBeenCalled();
  expect(screen.getAllByRole("button", { name: "Reconnect" })).toHaveLength(1);
  const toolbar = screen.getByRole("button", {
    name: "Find in output",
  }).parentElement!;
  expect(
    within(toolbar).queryByRole("button", { name: "Reconnect" }),
  ).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Find in output" }));
  const dismiss = screen.getByRole("button", { name: "Dismiss notice" });
  dismiss.focus();
  fireEvent.click(dismiss);
  expect(document.activeElement).toBe(
    screen.getByRole("textbox", { name: "Find in terminal output" }),
  );
  expect(
    within(toolbar).getByRole("button", { name: "Reconnect" }),
  ).toBeTruthy();
});

it("searches retained output and appends selection only to the currently selected Thread", async () => {
  const f = setup();
  const one = new ThreadDraft();
  const two = new ThreadDraft();
  for (const [id, draft] of [
    ["one", one],
    ["two", two],
  ] as const) {
    draft.doc.getText("text").insert(0, `Draft ${id}`);
    draft.receive({
      draft_id: `draft-${id}`,
      participant_id: "me",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    });
  }
  const unauthorized = vi.fn();
  const drafts = new Map([
    ["one", one],
    ["two", two],
  ]);
  const content = (threadId: string) => (
    <ComposerDrafts value={drafts}>
      <TerminalScreen
        id="terminal-one"
        visible
        threadId={threadId}
        unauthorized={unauthorized}
      />
    </ComposerDrafts>
  );
  const component = render(content("one"), { wrapper: f.Wrapper });
  act(() => {
    emulator.selection = "hello ``` output";
    emulator.select();
  });
  component.rerender(content("two"));
  fireEvent.click(screen.getByRole("button", { name: "Attach selection" }));
  expect(one.doc.getText("text").toString()).toBe("Draft one");
  expect(two.doc.getText("text").toString()).toContain(
    "Draft two\n\nSelected output from Server terminal terminal-one",
  );
  expect(two.doc.getText("text").toString()).toContain(
    "````text\nhello ``` output\n````",
  );
  expect(f.post).not.toHaveBeenCalled();
  expect(Socket.all).toHaveLength(1);
  expect(
    screen.getByRole("button", { name: "Return to chat" }).textContent,
  ).toBe(" Return to chat");
  fireEvent.click(screen.getByRole("button", { name: "Find in output" }));
  fireEvent.change(screen.getByLabelText("Find in terminal output"), {
    target: { value: "hello" },
  });
  expect(emulator.findNext).toHaveBeenLastCalledWith(
    "hello",
    expect.objectContaining({ incremental: true }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Previous match" }));
  expect(emulator.findPrevious).toHaveBeenLastCalledWith(
    "hello",
    expect.objectContaining({ decorations: expect.any(Object) }),
  );
});

it("handles find and clipboard shortcuts only in their terminal context, leaving shell controls untouched", async () => {
  const f = setup();
  const writeText = vi.fn().mockResolvedValue(undefined);
  const readText = vi.fn().mockResolvedValue("echo pasted\n");
  vi.stubGlobal("navigator", {
    platform: "Linux",
    clipboard: { writeText, readText },
  });
  render(<TerminalScreen id="terminal-one" visible unauthorized={vi.fn()} />, {
    wrapper: f.Wrapper,
  });
  act(() => emit(Socket.all[0], "participant-me", 1));
  const output = screen.getByLabelText("Native terminal output and input");
  const nativeKey = vi.fn();
  output.addEventListener("keydown", nativeKey);
  fireEvent.keyDown(output, { key: "c", ctrlKey: true });
  fireEvent.keyDown(output, { key: "d", ctrlKey: true });
  expect(nativeKey).toHaveBeenCalledTimes(2);
  fireEvent.keyDown(output, { key: "f", ctrlKey: true });
  const input = screen.getByLabelText("Find in terminal output");
  expect(document.activeElement).toBe(input);
  expect(nativeKey).toHaveBeenCalledTimes(2);
  fireEvent.change(input, { target: { value: "hello" } });
  fireEvent.keyDown(input, { key: "Enter", shiftKey: true });
  expect(emulator.findPrevious).toHaveBeenCalledWith(
    "hello",
    expect.any(Object),
  );
  fireEvent.keyDown(input, { key: "Enter" });
  expect(emulator.findNext).toHaveBeenCalledWith("hello", expect.any(Object));
  fireEvent.keyDown(input, { key: "v", ctrlKey: true, shiftKey: true });
  expect(readText).not.toHaveBeenCalled();
  output.focus();
  fireEvent.keyDown(output, { key: "f", ctrlKey: true });
  expect(document.activeElement).toBe(input);
  fireEvent.keyDown(input, { key: "Escape" });
  expect(screen.queryByLabelText("Find in terminal output")).toBeNull();
  expect(emulator.focused).toHaveBeenCalled();
  act(() => {
    emulator.selection = "selected output";
    emulator.select();
  });
  fireEvent.keyDown(output, { key: "C", ctrlKey: true, shiftKey: true });
  await waitFor(() =>
    expect(writeText).toHaveBeenCalledWith("selected output"),
  );
  fireEvent.keyDown(output, { key: "V", ctrlKey: true, shiftKey: true });
  await waitFor(() =>
    expect(emulator.pasted).toHaveBeenCalledWith("echo pasted\n"),
  );
  expect(nativeKey).toHaveBeenCalledTimes(2);
  readText.mockRejectedValue(new Error("denied"));
  fireEvent.click(screen.getByRole("button", { name: "Paste" }));
  await screen.findByText(
    "Paste unavailable. Use your browser's paste action.",
  );
});

it.each(["hide", "transfer", "disconnect"])(
  "does not deliver a pending clipboard read after %s",
  async (change) => {
    const f = setup();
    let resolve!: (value: string) => void;
    const readText = vi.fn(
      () =>
        new Promise<string>((done) => {
          resolve = done;
        }),
    );
    vi.stubGlobal("navigator", { platform: "Linux", clipboard: { readText } });
    const unauthorized = vi.fn();
    const component = render(
      <TerminalScreen id="terminal-one" visible unauthorized={unauthorized} />,
      { wrapper: f.Wrapper },
    );
    act(() => emit(Socket.all[0], null, 0));
    expect(
      screen.getByRole("button", { name: "Paste" }).hasAttribute("disabled"),
    ).toBe(true);
    act(() => emit(Socket.all[0], "participant-me", 1));
    fireEvent.click(screen.getByRole("button", { name: "Paste" }));
    if (change === "hide")
      component.rerender(
        <TerminalScreen
          id="terminal-one"
          visible={false}
          unauthorized={unauthorized}
        />,
      );
    else if (change === "transfer")
      act(() => {
        emit(Socket.all[0], "participant-other", 2);
        emit(Socket.all[0], "participant-me", 3);
      });
    else fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
    await act(async () => resolve("never send"));
    expect(emulator.pasted).not.toHaveBeenCalled();
  },
);

it("cycles only the current Project's sessions without creating or ending them", async () => {
  const f = setup([
    view,
    { ...view, terminal_id: "terminal-two" },
    { ...view, terminal_id: "other", project_id: "other-project" },
  ]);
  const select = vi.fn();
  render(
    <TerminalPanel
      visible
      directory="/native"
      projectId="project-one"
      selected="terminal-one"
      select={select}
      unauthorized={vi.fn()}
    />,
    { wrapper: f.Wrapper },
  );
  await screen.findByRole("button", { name: "End session: code · 1" });
  const panel = screen.getByRole("region", { name: "Shared native terminals" });
  fireEvent.keyDown(panel, { key: "PageDown", ctrlKey: true });
  expect(select).toHaveBeenLastCalledWith("terminal-two");
  fireEvent.keyDown(panel, { key: "PageUp", ctrlKey: true });
  expect(select).toHaveBeenLastCalledWith("terminal-two");
  expect(f.post).not.toHaveBeenCalled();
  expect(f.remove).not.toHaveBeenCalled();
});

it("hides closed sessions from tabs and cycling while keeping an unavailable selected session and the primary create action", async () => {
  const closed = {
    ...view,
    terminal_id: "terminal-closed",
    cwd: "/native/closed",
    state: "closed" as const,
  };
  const other = {
    ...view,
    terminal_id: "terminal-other",
    cwd: "/native/tools",
  };
  const f = setup([view, closed, other]);
  const props = {
    visible: true,
    directory: "/native",
    projectId: "project-one",
    select: vi.fn(),
    unauthorized: vi.fn(),
  };
  const panel = render(
    <TerminalPanel {...props} selected={view.terminal_id} />,
    { wrapper: f.Wrapper },
  );
  const group = await screen.findByRole("group", { name: "Terminal sessions" });
  expect(within(group).queryByRole("button", { name: /closed/i })).toBeNull();

  const region = screen.getByRole("region", {
    name: "Shared native terminals",
  });
  fireEvent.keyDown(region, { key: "PageDown", ctrlKey: true });
  expect(props.select).toHaveBeenLastCalledWith(other.terminal_id);
  props.select.mockClear();

  f.get.mockResolvedValue({ data: [closed] });
  panel.rerender(<TerminalPanel {...props} selected={closed.terminal_id} />);
  fireEvent.click(
    screen.getByRole("button", { name: "Refresh terminal sessions" }),
  );
  await screen.findByRole("heading", { name: "Open a terminal" });
  expect(screen.queryByRole("group", { name: "Terminal sessions" })).toBeNull();
  expect(
    screen.getByText("This terminal session is no longer available."),
  ).toBeTruthy();
  expect(screen.getAllByRole("button", { name: "New terminal" })).toHaveLength(
    2,
  );
  fireEvent.keyDown(region, { key: "PageDown", ctrlKey: true });
  expect(props.select).not.toHaveBeenCalled();
});

it("scrolls the whole newly active tab into view, including its close button", async () => {
  const other = {
    ...view,
    terminal_id: "terminal-other",
    cwd: "/native/tools",
  };
  const f = setup([view, other]);
  const props = {
    visible: true,
    directory: "/native",
    projectId: "project-one",
    select: vi.fn(),
    unauthorized: vi.fn(),
  };
  const panel = render(
    <TerminalPanel {...props} selected={view.terminal_id} />,
    { wrapper: f.Wrapper },
  );
  const label = await screen.findByRole("button", { name: "tools" });
  const tab = label.parentElement!;
  expect(
    within(tab).getByRole("button", { name: "End session: tools" }),
  ).toBeTruthy();
  const scrollIntoView = vi.fn();
  tab.scrollIntoView = scrollIntoView;
  panel.rerender(<TerminalPanel {...props} selected={other.terminal_id} />);
  expect(scrollIntoView).toHaveBeenCalledWith({
    block: "nearest",
    inline: "nearest",
  });
  expect(scrollIntoView.mock.contexts[0]).toBe(tab);
});

it("changes terminal size in place and resizes the PTY only with control", async () => {
  const f = setup();
  const width = vi
    .spyOn(HTMLElement.prototype, "clientWidth", "get")
    .mockReturnValue(600);
  const height = vi
    .spyOn(HTMLElement.prototype, "clientHeight", "get")
    .mockReturnValue(400);
  const unauthorized = vi.fn();
  render(
    <TerminalScreen id="terminal-one" visible unauthorized={unauthorized} />,
    { wrapper: f.Wrapper },
  );
  const socket = Socket.all[0];
  act(() => emit(socket, null, 0));
  await waitFor(() => expect(emulator.resized).toHaveBeenCalledWith(80, 24));
  socket.send.mockClear();
  emulator.resized.mockClear();
  act(() => f.appearance.setSize("terminal", 20));
  await waitFor(() => expect(emulator.resized).toHaveBeenCalledWith(80, 24));
  expect(socket.send).not.toHaveBeenCalled();
  expect(Socket.all).toHaveLength(1);
  expect(socket.close).not.toHaveBeenCalled();
  expect(emulator.disposed).not.toHaveBeenCalled();
  act(() => emit(socket, "participant-me", 1));
  await waitFor(() =>
    expect(
      socket.send.mock.calls.some(
        ([text]) => JSON.parse(text).kind === "resize",
      ),
    ).toBe(true),
  );
  expect(emulator.resized).toHaveBeenCalledWith(90, 20);
  expect(Socket.all).toHaveLength(1);
  expect(f.post).not.toHaveBeenCalled();
  width.mockRestore();
  height.mockRestore();
});

it("restores control after view hide/show and auto-reconnects on unexpected socket drop when no other participant took control", async () => {
  const f = setup();
  const unauthorized = vi.fn();
  const component = render(
    <TerminalScreen id="terminal-one" visible unauthorized={unauthorized} />,
    { wrapper: f.Wrapper },
  );
  const first = Socket.all[0];
  act(() => emit(first, "participant-me", 1));
  await screen.findByText("You have control");

  // Switching away from the terminal view and back automatically reattaches and reclaims control when unowned.
  component.rerender(
    <TerminalScreen
      id="terminal-one"
      visible={false}
      unauthorized={unauthorized}
    />,
  );
  await waitFor(() => expect(first.close).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole("button", { name: "Dismiss notice" })).toBeNull();
  component.rerender(
    <TerminalScreen id="terminal-one" visible unauthorized={unauthorized} />,
  );
  expect(Socket.all).toHaveLength(2);
  expect(screen.queryByRole("button", { name: "Dismiss notice" })).toBeNull();
  const second = Socket.all[1];
  act(() => emit(second, null, 2));
  expect(JSON.parse(second.send.mock.calls.at(-1)![0])).toEqual({
    kind: "control",
    control_epoch: 2,
    release: false,
  });
  act(() => emit(second, "participant-me", 3));
  await screen.findByText("You have control");

  // An unexpected transport close while visible auto-reconnects on window focus and reclaims control.
  act(() => second.onclose({ code: 1006 }));
  await screen.findByText("Disconnected");
  act(() => {
    fireEvent(window, new Event("focus"));
  });
  await waitFor(() => expect(Socket.all).toHaveLength(3));
  const third = Socket.all[2];
  act(() => emit(third, null, 4));
  expect(JSON.parse(third.send.mock.calls.at(-1)![0])).toEqual({
    kind: "control",
    control_epoch: 4,
    release: false,
  });
  act(() => emit(third, "participant-me", 5));
  await screen.findByText("You have control");

  // Toggling the terminal theme switches the terminal surface to dark while keeping the global app theme light.
  expect(f.appearance.getSnapshot().dark).toBe(false);
  expect(f.appearance.getSnapshot().terminalDark).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Terminal theme" }));
  expect(f.appearance.getSnapshot().dark).toBe(false);
  expect(f.appearance.getSnapshot().terminalDark).toBe(true);
  expect(f.appearance.getSnapshot().terminalSkin).toBe("core:dark");
  const viewport = screen.getByLabelText(
    "Native terminal output and input",
  ).parentElement;
  expect(viewport?.getAttribute("data-terminal-theme")).toBe("dark");
  expect(viewport?.getAttribute("data-terminal-skin")).toBe("core:dark");

  // Applying a named built-in terminal preset scopes its skin to the viewport without changing page polarity.
  act(() => f.appearance.setTerminalTheme("core:dracula"));
  expect(f.appearance.getSnapshot().dark).toBe(false);
  expect(f.appearance.getSnapshot().terminalDark).toBe(true);
  expect(viewport?.getAttribute("data-terminal-theme")).toBe("dark");
  expect(viewport?.getAttribute("data-terminal-skin")).toBe("core:dracula");
});

it("closes exited sessions without confirmation, handles 404, and preserves the latest selection during an in-flight delete", async () => {
  const exited = { ...view, state: "exited" as const, exit_code: 0 };
  const neighbor = {
    ...view,
    terminal_id: "terminal-two",
    cwd: "/native/tools",
  };
  const sessions = [exited, neighbor];
  const f = setup(sessions);
  const select = vi.fn();
  const props = {
    visible: true,
    directory: "/native",
    projectId: "project-one",
    select,
    unauthorized: vi.fn(),
  };
  const panel = render(
    <TerminalPanel {...props} selected={view.terminal_id} />,
    { wrapper: f.Wrapper },
  );
  const close = await screen.findByRole("button", {
    name: "Close exited session: code",
  });

  f.remove.mockRejectedValueOnce(new Error("Delete response lost"));
  fireEvent.click(close);
  expect(screen.queryByRole("dialog")).toBeNull();
  await screen.findByRole("alert");
  expect(screen.getByRole("button", { name: "New terminal" })).toHaveProperty(
    "disabled",
    false,
  );

  let fail!: (error: unknown) => void;
  f.remove.mockImplementationOnce(
    () =>
      new Promise((_resolve, reject) => {
        fail = reject;
      }),
  );
  const exitedTab = within(
    screen.getByRole("group", { name: "Terminal sessions" }),
  ).getByRole("button", { name: "code" });
  const middleClick = () =>
    fireEvent(
      exitedTab,
      new MouseEvent("auxclick", { bubbles: true, button: 1 }),
    );
  middleClick();
  middleClick();
  expect(f.remove).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole("dialog")).toBeNull();

  panel.rerender(<TerminalPanel {...props} selected={neighbor.terminal_id} />);
  await screen.findByRole("button", { name: "Find in output" });
  emulator.focused.mockClear();
  sessions.shift();
  fail(new ApiError("Already closed", 404));
  await waitFor(() => expect(close.isConnected).toBe(false));
  expect(select).not.toHaveBeenCalled();
  expect(emulator.focused).not.toHaveBeenCalled();
  expect(
    screen.getByRole("button", { name: "tools", pressed: true }),
  ).toBeTruthy();
});

it("reports an exited-session close failure without replacing or unlocking an uncertain create", async () => {
  const f = setup([{ ...view, state: "exited", exit_code: 0 }]);
  f.post.mockRejectedValueOnce(new Error("Create response lost"));
  f.remove.mockRejectedValueOnce(new ApiError("Terminal close forbidden", 403));
  render(
    <TerminalPanel
      visible
      directory="/native"
      projectId="project-one"
      selected=""
      select={vi.fn()}
      unauthorized={vi.fn()}
    />,
    { wrapper: f.Wrapper },
  );
  const close = await screen.findByRole("button", {
    name: "Close exited session: code",
  });
  const create = screen.getByRole("button", { name: "New terminal" });
  fireEvent.click(create);
  const createStatus = await screen.findByText(
    /Refresh the session list before starting another terminal/,
  );
  expect(create).toHaveProperty("disabled", true);

  fireEvent.click(close);
  expect(await screen.findByText("Terminal close forbidden")).toBeTruthy();
  expect(screen.getByText("Create response lost")).toBeTruthy();
  expect(createStatus.isConnected).toBe(true);
  expect(create).toHaveProperty("disabled", true);
  expect(f.remove).toHaveBeenCalledTimes(1);

  fireEvent.click(
    screen.getByRole("button", { name: "Refresh terminal sessions" }),
  );
  await waitFor(() => expect(create).toHaveProperty("disabled", false));
  expect(screen.queryByText("Terminal close forbidden")).toBeNull();
  expect(createStatus.isConnected).toBe(false);
});

it("confirms a middle-click on a running session and selects the adjacent remaining session", async () => {
  const one = { ...view, terminal_id: "terminal-first", cwd: "/a/code" };
  const two = { ...view, terminal_id: "terminal-second", cwd: "/b/code" };
  const three = { ...two, terminal_id: "terminal-third" };
  const closed = {
    ...view,
    terminal_id: "terminal-closed",
    state: "closed" as const,
  };
  const fourth = { ...view, terminal_id: "terminal-fourth" };
  const sessions = [closed, one, two, three, fourth];
  const f = setup(sessions);
  const select = vi.fn();
  render(
    <TerminalPanel
      visible
      directory="/a/code"
      projectId="project-one"
      selected={two.terminal_id}
      select={select}
      unauthorized={vi.fn()}
    />,
    { wrapper: f.Wrapper },
  );
  const tab = await screen.findByRole("button", { name: "b/code · 1" });
  expect(screen.getByRole("button", { name: "a/code" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "b/code · 2" })).toBeTruthy();
  fireEvent(tab, new MouseEvent("auxclick", { bubbles: true, button: 1 }));
  expect(f.remove).not.toHaveBeenCalled();
  const dialog = await screen.findByRole("dialog");
  f.remove.mockImplementationOnce(async () => {
    sessions.splice(2, 1);
    return { data: { ...two, state: "closed" } };
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "End session" }));
  await waitFor(() =>
    expect(select).toHaveBeenLastCalledWith(three.terminal_id),
  );
});

it("reports a missing selected session and offers a primary creation action when the list is empty", async () => {
  const f = setup([]);
  render(
    <TerminalPanel
      visible
      directory="/native"
      projectId="project-one"
      selected="gone"
      select={vi.fn()}
      unauthorized={vi.fn()}
    />,
    { wrapper: f.Wrapper },
  );
  await screen.findByText("This terminal session is no longer available.");
  expect(screen.queryByText(/belongs to another project/)).toBeNull();
  const primary = screen
    .getAllByRole("button", { name: "New terminal" })
    .find((button) => button.textContent?.includes("New terminal"))!;
  f.post.mockResolvedValue({ data: view });
  fireEvent.click(primary);
  expect(f.post).toHaveBeenCalledTimes(1);
});

it("keeps one reconnect action and waits before showing recoverable transport notices", () => {
  vi.useFakeTimers();
  const f = setup();
  render(<TerminalScreen id="terminal-one" visible unauthorized={vi.fn()} />, {
    wrapper: f.Wrapper,
  });
  const banner = "Disconnected. The terminal may still be running.";
  act(() => emit(Socket.all[0], null, 0));
  act(() => Socket.all[0].onclose({ code: 1006 }));
  expect(screen.getAllByRole("button", { name: "Reconnect" })).toHaveLength(1);
  expect(screen.queryByText(banner)).toBeNull();
  act(() => vi.advanceTimersByTime(250));
  expect(Socket.all).toHaveLength(2);
  act(() => emit(Socket.all[1], null, 0));
  act(() => vi.advanceTimersByTime(500));
  expect(screen.queryByText(banner)).toBeNull();

  act(() => Socket.all[1].onclose({ code: 1006 }));
  act(() => vi.advanceTimersByTime(250));
  act(() => Socket.all[2].onclose({ code: 1006 }));
  act(() => vi.advanceTimersByTime(450));
  expect(screen.getByText(banner)).toBeTruthy();
  expect(screen.getAllByRole("button", { name: "Reconnect" })).toHaveLength(1);
});

it.each(["closed", "missing"] as const)(
  "refreshes the list instead of reconnecting when the session is %s",
  (reason) => {
    const f = setup();
    const invalidate = vi.spyOn(f.queries, "invalidateQueries");
    render(
      <TerminalScreen id="terminal-one" visible unauthorized={vi.fn()} />,
      { wrapper: f.Wrapper },
    );
    const socket = Socket.all[0];
    act(() => {
      if (reason === "closed") {
        emit(socket, null, 1, { state: "closed" });
        socket.onclose({ code: 1000 });
      } else {
        socket.onmessage({
          data: JSON.stringify({
            error: { code: "host_terminal_not_found", message: "Missing" },
          }),
        });
      }
    });
    expect(invalidate).toHaveBeenCalledWith({
      queryKey: ["native", "terminals"],
    });
    expect(screen.queryByRole("button", { name: "Reconnect" })).toBeNull();
  },
);

it("resets repeated copy feedback and only resumes dismissal after both hover and focus leave", async () => {
  vi.useFakeTimers();
  const f = setup();
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  render(<TerminalScreen id="terminal-one" visible unauthorized={vi.fn()} />, {
    wrapper: f.Wrapper,
  });
  act(() => {
    emulator.selection = "output";
    emulator.select();
  });
  const copy = screen.getByRole("button", { name: "Copy selection" });
  await act(async () => {
    fireEvent.click(copy);
  });
  const text = "Selection copied.";
  const banner = screen.getByText(text).parentElement!;
  const dismiss = within(banner).getByRole("button", {
    name: "Dismiss notice",
  });
  act(() => vi.advanceTimersByTime(1700));
  await act(async () => {
    fireEvent.click(copy);
  });
  act(() => vi.advanceTimersByTime(400));
  fireEvent.mouseEnter(banner);
  act(() => dismiss.focus());
  fireEvent.mouseLeave(banner);
  act(() => vi.advanceTimersByTime(3000));
  expect(screen.getByText(text)).toBeTruthy();
  fireEvent.mouseEnter(banner);
  act(() => copy.focus());
  act(() => vi.advanceTimersByTime(3000));
  expect(screen.getByText(text)).toBeTruthy();
  fireEvent.mouseLeave(banner);
  act(() => vi.advanceTimersByTime(1900));
  expect(screen.queryByText(text)).toBeNull();
  expect(writeText).toHaveBeenCalledTimes(2);
});

it("does not publish a clipboard completion from before a hide/show cycle or Thread switch", async () => {
  const f = setup();
  const pending: (() => void)[] = [];
  vi.stubGlobal("navigator", {
    clipboard: {
      writeText: () => new Promise<void>((resolve) => pending.push(resolve)),
    },
  });
  const unauthorized = vi.fn();
  const props = {
    id: "terminal-one",
    visible: true,
    threadId: "first",
    unauthorized,
  };
  const component = render(<TerminalScreen {...props} />, {
    wrapper: f.Wrapper,
  });
  act(() => {
    emulator.selection = "output";
    emulator.select();
  });
  const copy = screen.getByRole("button", { name: "Copy selection" });
  fireEvent.click(copy);
  component.rerender(<TerminalScreen {...props} visible={false} />);
  component.rerender(<TerminalScreen {...props} />);
  await act(async () => pending.shift()!());
  expect(screen.queryByText("Selection copied.")).toBeNull();
  fireEvent.click(copy);
  component.rerender(<TerminalScreen {...props} threadId="second" />);
  await act(async () => pending.shift()!());
  expect(screen.queryByText("Selection copied.")).toBeNull();
});

it("keeps binary warnings through metadata updates, dismisses them, and allows the same warning again", () => {
  const f = setup();
  render(<TerminalScreen id="terminal-one" visible unauthorized={vi.fn()} />, {
    wrapper: f.Wrapper,
  });
  const socket = Socket.all[0];
  act(() => emit(socket, "participant-me", 1));
  act(() => emulator.binary());
  const warning = /Older binary mouse input/;
  act(() =>
    emit(socket, "participant-me", 1, {
      participants: ["participant-me", "other"],
    }),
  );
  expect(screen.getByText(warning)).toBeTruthy();
  const dismiss = screen.getByRole("button", { name: "Dismiss notice" });
  dismiss.focus();
  emulator.focused.mockClear();
  fireEvent.click(dismiss);
  expect(emulator.focused).toHaveBeenCalled();
  act(() => emit(socket, "participant-me", 1));
  expect(screen.queryByText(warning)).toBeNull();
  act(() => emulator.binary());
  expect(screen.getByText(warning)).toBeTruthy();
});

it("routes Enter to the focused search control and reapplies search after terminal skin changes", async () => {
  const f = setup();
  const user = userEvent.setup();
  render(<TerminalScreen id="terminal-one" visible unauthorized={vi.fn()} />, {
    wrapper: f.Wrapper,
  });
  act(() => emit(Socket.all[0], null, 0));
  expect(screen.getByRole("button", { name: "Take control" }).textContent).toBe(
    "Take control",
  );
  const find = screen.getByRole("button", { name: "Find in output" });
  fireEvent.click(find);
  const input = screen.getByRole<HTMLInputElement>("textbox", {
    name: "Find in terminal output",
  });
  fireEvent.change(input, { target: { value: "needle" } });
  fireEvent.click(find);
  expect(input.selectionStart).toBe(0);
  expect(input.selectionEnd).toBe(6);
  emulator.findNext.mockClear();
  fireEvent.keyDown(input, { key: "Enter", isComposing: true });
  expect(emulator.findNext).not.toHaveBeenCalled();
  const previous = screen.getByRole("button", { name: "Previous match" });
  previous.focus();
  await user.keyboard("{Enter}");
  expect(emulator.findPrevious).toHaveBeenCalledTimes(1);
  expect(emulator.findNext).not.toHaveBeenCalled();
  act(() => f.appearance.setTerminalTheme("core:dracula"));
  expect(emulator.findNext).toHaveBeenCalledWith(
    "needle",
    expect.objectContaining({ incremental: true }),
  );
  act(() => emulator.searchResults({ resultIndex: -1, resultCount: 0 }));
  expect(previous).toHaveProperty("disabled", true);
  expect(screen.getByRole("button", { name: "Next match" })).toHaveProperty(
    "disabled",
    true,
  );
  screen.getByRole("button", { name: "Close search" }).focus();
  await user.keyboard("{Enter}");
  expect(input.isConnected).toBe(false);
});
