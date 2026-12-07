// @vitest-environment jsdom
import { useContext } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { Link, Route, Routes } from "react-router";
import { BrowserApp } from "./app";
import * as Y from "yjs";
import { ComposerDrafts } from "./conversations/composer";
import { encode, ThreadDraft } from "./conversations/draft";
import { FileBuffer, FileBuffers } from "./native/buffer";
import { setConfirmCloseInAppWindow } from "./shell/exit-confirmation";

// Keep the real application lifetime and buffer ownership, without mounting the
// native file editor. Route changes must not remove its unload protection.
vi.mock("./shell/workbench", () => ({
  Workbench: function Workbench() {
    const files = useContext(FileBuffers);
    const composers = useContext(ComposerDrafts);
    const setDraft = (value: string) => {
      const draft = composers.get("thread-test") ?? new ThreadDraft();
      composers.set("thread-test", draft);
      const text = draft.doc.getText("text");
      draft.doc.transact(() => {
        text.delete(0, text.length);
        text.insert(0, value);
      });
    };
    return (
      <>
        <Link to="/live">Live</Link>
        <Routes>
          <Route
            path="/"
            element={
              <>
                <button onClick={() => setDraft("  ")}>Enter whitespace</button>
                <button onClick={() => setDraft("Unsent message")}>
                  Write draft
                </button>
                <button
                  onClick={() => {
                    const buffer = new FileBuffer({
                      entry: {
                        path: "/note.txt",
                        revision: "one",
                        kind: "file",
                        size: 5,
                        modified_ns: 0,
                        mode: 420,
                      },
                      resolved_path: "/note.txt",
                      presentation: "text",
                      text: "saved",
                    });
                    buffer.value = "unsaved";
                    files.set("/note.txt", buffer);
                  }}
                >
                  Edit file
                </button>
              </>
            }
          />
          <Route
            path="/live"
            element={
              <>
                <h1>Live route</h1>
                <button onClick={() => files.clear()}>Discard buffer</button>
                <button onClick={() => setDraft("Changed message")}>
                  Edit draft
                </button>
                <button onClick={() => setDraft("")}>Clear draft</button>
                <button
                  onClick={() => {
                    const draft = composers.get("thread-test")!;
                    draft.receive({
                      draft_id: "draft-test",
                      participant_id: "participant-test",
                      participants: {},
                      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
                    });
                  }}
                >
                  Acknowledge draft
                </button>
              </>
            }
          />
        </Routes>
      </>
    );
  },
}));
vi.mock("./shell/notifications", () => ({
  NotificationsProvider: ({ children }: { children: React.ReactNode }) =>
    children,
}));
vi.mock("./shell/startup", () => ({ Startup: () => null }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

function unloadPrevented() {
  const event = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
}

function renderApp({ standalone = false, authenticated = true } = {}) {
  window.history.replaceState(null, "", "/");
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: standalone && query === "(display-mode: standalone)",
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  if (authenticated) localStorage.setItem("a13n-harness-ui.api-key", "test");
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      !authenticated
        ? new Response("{}", { status: 401 })
        : new Response(
            JSON.stringify({
              api_version: "1",
              version: "1",
              app: { state: "ready" },
              features: {},
            }),
            { headers: { "Content-Type": "application/json" } },
          ),
    ),
  );
  render(<BrowserApp />);
}

it("retains unsaved file unload protection after navigating to Live", async () => {
  renderApp();
  fireEvent.click(await screen.findByRole("button", { name: "Edit file" }));
  fireEvent.click(screen.getByRole("link", { name: "Live" }));
  await screen.findByRole("heading", { name: "Live route" });
  expect(unloadPrevented()).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Discard buffer" }));
  expect(unloadPrevented()).toBe(false);
});

it("warns only while a meaningful composer edit would be lost on unload", async () => {
  renderApp();
  await screen.findByRole("button", { name: "Write draft" });
  const click = (name: string) =>
    fireEvent.click(screen.getByRole("button", { name }));
  expect(unloadPrevented()).toBe(false);
  click("Enter whitespace");
  expect(unloadPrevented()).toBe(false);
  click("Write draft");
  expect(unloadPrevented()).toBe(true);
  fireEvent.click(screen.getByRole("link", { name: "Live" }));
  await screen.findByRole("heading", { name: "Live route" });
  expect(unloadPrevented()).toBe(true);
  click("Acknowledge draft");
  expect(unloadPrevented()).toBe(false);
  click("Edit draft");
  expect(unloadPrevented()).toBe(true);
  click("Clear draft");
  expect(unloadPrevented()).toBe(false);
});

it("confirms standalone exits by default without weakening draft and file protection when disabled", async () => {
  renderApp({ standalone: true });
  await screen.findByRole("button", { name: "Write draft" });
  expect(unloadPrevented()).toBe(true);
  setConfirmCloseInAppWindow(false);
  expect(unloadPrevented()).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Write draft" }));
  expect(unloadPrevented()).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Edit file" }));
  fireEvent.click(screen.getByRole("link", { name: "Live" }));
  await screen.findByRole("heading", { name: "Live route" });
  fireEvent.click(screen.getByRole("button", { name: "Acknowledge draft" }));
  expect(unloadPrevented()).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Discard buffer" }));
  expect(unloadPrevented()).toBe(false);
});

it("does not request habitual confirmation on the standalone login screen", async () => {
  renderApp({ standalone: true, authenticated: false });
  await screen.findByRole("heading", { name: "Log in to Harness UI" });
  expect(unloadPrevented()).toBe(false);
});
