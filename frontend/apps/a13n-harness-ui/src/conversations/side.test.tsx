// @vitest-environment jsdom
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { TransportContext } from "../transport/context";
import { ApiError, type Schema, type Transport } from "../transport/client";
import type { Realtime } from "../transport/realtime";
import { applySideEvent, SidePane, useSideWorkspace } from "./side";

afterEach(cleanup);

const session: Schema<"SideView"> = {
  side_id: "side-example",
  turn_id: "turn-one",
  messages: [
    { role: "user", text: "What next?" },
    { role: "assistant", text: "First" },
  ],
};
const initial: Schema<"SideFrame"> = {
  kind: "side",
  epoch: "one",
  revision: 1,
  side: session,
};

it("fences text deltas and lets a reconnect snapshot replace the prior process epoch", () => {
  const delta = {
    kind: "side_delta" as const,
    epoch: "one",
    revision: 5,
    base_revision: 1,
    side_id: session.side_id,
    turn_id: session.turn_id!,
    text: " step",
  };
  const left = applySideEvent(initial, delta);
  const right = applySideEvent(initial, delta);
  expect(left).toEqual(right);
  expect(left?.side?.messages.at(-1)?.text).toBe("First step");
  expect(applySideEvent(left, delta)).toBe(left);
  expect(applySideEvent(initial, { ...delta, turn_id: "stale" })).toBe(initial);
  const closed: Schema<"SideFrame"> = {
    kind: "side",
    epoch: "one",
    revision: 9,
    side: null,
  };
  expect(applySideEvent(left, closed)).toEqual(closed);
  expect(applySideEvent(closed, delta)).toBe(closed);
  expect(
    applySideEvent(left, {
      ...initial,
      epoch: "restart",
      revision: 0,
      side: null,
    })?.side,
  ).toBeNull();
});

it("a delayed open preserves focus acquired by the main chat and ignores stale route frames", async () => {
  let reply!: (result: { data: typeof initial }) => void;
  const subscribe = vi.fn(
    (_subscription: Parameters<Realtime["subscribe"]>[0]) => () => {},
  );
  const transport = {
    client: {
      POST: () =>
        new Promise((resolve) => {
          reply = resolve;
        }),
    },
    realtime: { subscribe },
  } as unknown as Transport;
  function Chat({ root }: { root: string }) {
    const side = useSideWorkspace(root);
    return (
      <>
        <button onClick={() => void side.open(root, "")}>Open side</button>
        <button>Approval control</button>
        {side.side && (
          <SidePane
            side={side.side}
            threadId={root}
            parent="approval"
            narrow={false}
            focus={side.focus === side.side.side_id}
            clearFocus={() => side.setFocus(undefined)}
            remember={side.remember}
            back={() => {}}
          />
        )}
      </>
    );
  }
  const tree = (root: string) => (
    <TransportContext value={transport}>
      <Chat root={root} />
    </TransportContext>
  );
  const view = render(tree("original"));
  const trigger = screen.getByRole("button", { name: "Open side" });
  trigger.focus();
  fireEvent.click(trigger);
  const approval = screen.getByRole("button", { name: "Approval control" });
  approval.focus();
  await act(async () => reply({ data: initial }));
  expect(screen.getByRole("textbox", { name: "Side question" })).toBeTruthy();
  expect(document.activeElement).toBe(approval);

  const old = subscribe.mock.calls[0]![0];
  view.rerender(tree("next"));
  const current = subscribe.mock.calls[1]![0];
  act(() => current.receive(initial));
  act(() => old.receive({ ...initial, revision: 2, side: null }));
  expect(screen.getByRole("textbox", { name: "Side question" })).toBeTruthy();
  expect(document.activeElement).toBe(approval);
});

it("keeps the shared pane open on a DELETE error and closes when already stale", async () => {
  const error = {
    error: { code: "app_not_ready", message: "Close unavailable. Try again." },
  };
  const deleteSide = vi
    .fn()
    .mockResolvedValueOnce({
      response: new Response(null, { status: 503 }),
      error,
    })
    .mockResolvedValueOnce({
      response: new Response(null, { status: 409 }),
      error: { error: { code: "side_session_stale" } },
    });
  const back = vi.fn();
  const transport = { client: { DELETE: deleteSide } } as unknown as Transport;
  render(
    <TransportContext value={transport}>
      <SidePane
        side={session}
        threadId="root"
        parent="running"
        narrow={false}
        focus={false}
        clearFocus={() => {}}
        remember={() => {}}
        back={back}
      />
    </TransportContext>,
  );
  const close = screen.getByRole("button", { name: "Close side conversation" });
  fireEvent.click(close);
  expect((await screen.findByRole("alert")).textContent).toBe(
    error.error.message,
  );
  expect(back).not.toHaveBeenCalled();
  fireEvent.click(close);
  await waitFor(() => expect(back).toHaveBeenCalledOnce());
});

it("reveals an existing side, submits fresh atomically, and unhides a running conflict", async () => {
  const post = vi
    .fn()
    .mockResolvedValueOnce({ data: initial })
    .mockRejectedValueOnce(
      new ApiError(
        "This side question is still running.",
        409,
        "side_turn_conflict",
      ),
    )
    .mockResolvedValueOnce({
      data: {
        ...initial,
        revision: 2,
        side: { ...session, side_id: "new-side", turn_id: null },
      },
    });
  const transport = { client: { POST: post } } as unknown as Transport;
  function Chat() {
    const side = useSideWorkspace("root");
    return (
      <>
        <button onClick={() => void side.open("root", "")}>Reveal</button>
        <button onClick={() => side.hide(side.side?.side_id)}>Hide</button>
        <button
          onClick={() =>
            void side.open("root", "Another question").catch(() => {})
          }
        >
          Ask
        </button>
        <button onClick={() => void side.open("root", "", true)}>Reset</button>
        <output>{side.hasActiveSide ? "active" : "closed"}</output>
        {side.side && (
          <p>
            {side.side.side_id}
            {side.conflict ? " busy" : ""}
          </p>
        )}
      </>
    );
  }
  render(
    <TransportContext value={transport}>
      <Chat />
    </TransportContext>,
  );
  fireEvent.click(screen.getByText("Reveal"));
  await screen.findByText("side-example");
  expect(post.mock.calls[0]?.[1].body).toEqual({
    question: null,
    fresh: false,
  });
  fireEvent.click(screen.getByText("Hide"));
  expect(screen.queryByText("side-example")).toBeNull();
  expect(screen.getByText("active")).toBeTruthy();
  fireEvent.click(screen.getByText("Ask"));
  await screen.findByText("side-example busy");
  expect(post.mock.calls[1]?.[1].body).toEqual({
    question: "Another question",
    fresh: true,
  });
  fireEvent.click(screen.getByText("Reset"));
  await screen.findByText("new-side");
  expect(post.mock.calls[2]?.[1].body).toEqual({ question: null, fresh: true });
});

it("Esc stops instead of closing a live turn and an idle side can start fresh", async () => {
  const startFresh = vi.fn().mockResolvedValue(undefined);
  const back = vi.fn();
  const post = vi.fn().mockResolvedValue({ data: initial });
  const deleteSide = vi
    .fn()
    .mockResolvedValue({ response: new Response(null, { status: 204 }) });
  const transport = {
    client: { POST: post, DELETE: deleteSide },
  } as unknown as Transport;
  const tree = (side: Schema<"SideView">) => (
    <TransportContext value={transport}>
      <SidePane
        side={side}
        threadId="root"
        parent="finished"
        mainUpdated
        startFresh={startFresh}
        narrow={false}
        focus={false}
        clearFocus={() => {}}
        remember={() => {}}
        back={back}
      />
    </TransportContext>
  );
  const view = render(tree(session));
  const field = screen.getByRole("textbox", { name: "Side question" });
  expect(screen.getByText("Main updated")).toBeTruthy();
  expect(
    (screen.getByRole("button", { name: "Start fresh" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  fireEvent.keyDown(field, { key: "Escape" });
  await waitFor(() => expect(post.mock.calls[0]?.[0]).toMatch(/\/cancel$/));
  expect(deleteSide).not.toHaveBeenCalled();
  expect(back).not.toHaveBeenCalled();
  view.rerender(tree({ ...session, turn_id: null }));
  fireEvent.click(screen.getByRole("button", { name: "Start fresh" }));
  await waitFor(() => expect(startFresh).toHaveBeenCalledOnce());
  fireEvent.click(
    screen.getByRole("button", { name: "New side conversation" }),
  );
  await waitFor(() => expect(startFresh).toHaveBeenCalledTimes(2));
  fireEvent.keyDown(field, { key: "Escape" });
  await waitFor(() => expect(back).toHaveBeenCalledOnce());
});
