// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createRef } from "react";
import { TransportContext } from "../transport/context";
import type { Transport } from "../transport/client";
import { InputNavigation } from "./input-navigation";
import { previewInput, type LocalInput } from "./local-input";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("auto-loads directory pages for partial windows, merges newer tail turns without dropping them, and hides load more once complete", async () => {
  const GET = vi
    .fn()
    .mockResolvedValueOnce({
      data: {
        continuation_id: "C1",
        turns: [
          {
            turn_id: "first",
            preview: "First input",
            output_preview: "First saved answer",
          },
        ],
        next_cursor: "next",
      },
    })
    .mockResolvedValueOnce({
      data: {
        continuation_id: "C1",
        turns: [{ turn_id: "second", preview: "Second input" }],
        next_cursor: null,
      },
    });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const select = vi.fn();
  const view = render(
    <QueryClientProvider client={client}>
      <TransportContext value={{ client: { GET } } as unknown as Transport}>
        <InputNavigation
          threadId="one"
          continuation="C1"
          turns={[
            {
              turn_id: "latest",
              thread_message: false,
              input_position: 20,
              end_position: 22,
              preview: "Latest input",
              output_preview: "Latest saved answer",
            },
          ]}
          hasEarlier
          reader={createRef()}
          entries={[]}
          onSelect={select}
          localInputs={[
            ...(
              [
                "preparing",
                "pending",
                "unknown",
                "rejected",
              ] as LocalInput["state"][]
            ).map((state) => ({
              id: state,
              action: "send" as const,
              state,
              parts: previewInput(state, ["Unconfirmed input"]),
            })),
            {
              id: "latest",
              action: "send",
              state: "accepted",
              parts: previewInput("latest", ["Latest input"]),
            },
            {
              id: "converted",
              action: "send",
              state: "accepted",
              parts: [
                {
                  kind: "user",
                  text: "Read the retained input file.",
                  metadata: {
                    preview: "Locally accepted text…",
                    harness_ui: {
                      long_text: true,
                      attachment: {
                        attachment_id: "att-long",
                        name: "input-text-1.txt",
                        media_type: "text/plain",
                        size: 9000,
                      },
                    },
                  },
                },
              ],
            },
            {
              id: "steer",
              action: "steer",
              state: "accepted",
              parts: previewInput("steer", ["Not in directory"]),
            },
          ]}
        />
      </TransportContext>
    </QueryClientProvider>,
  );
  // Partial window auto-fetches page 1 without waiting for a click on "...".
  await waitFor(() => expect(GET).toHaveBeenCalledTimes(1));
  await screen.findByRole("button", { name: "Input 1: First input" });
  // Newer loaded tail turns stay visible without misleading 1-based numbers
  // while additional directory pages remain.
  expect(screen.getByRole("button", { name: "Latest input" })).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Locally accepted text…" }),
  ).toBeTruthy();
  expect(screen.queryByText("Not in directory")).toBeNull();
  expect(
    screen.queryByRole("button", { name: /Unconfirmed input/ }),
  ).toBeNull();

  // Clicking "..." loads the remaining page and merges into exact 1..4 ticks.
  fireEvent.click(
    await screen.findByRole("button", { name: "Load more inputs" }),
  );
  await waitFor(() => expect(GET).toHaveBeenCalledTimes(2));
  const second = await screen.findByRole("button", {
    name: "Input 2: Second input",
  });
  expect(
    screen.getByRole("button", { name: "Input 3: Latest input" }),
  ).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Input 4: Locally accepted text…" }),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Load more inputs" })).toBeNull();

  fireEvent.focus(screen.getByRole("button", { name: "Input 1: First input" }));
  expect(await screen.findByText("First saved answer")).toBeTruthy();
  fireEvent.click(second);
  expect(select).toHaveBeenCalledWith("second");
  fireEvent.click(screen.getByRole("button", { name: "Input history" }));
  expect(await screen.findByText("Output: First saved answer")).toBeTruthy();
  fireEvent.click(screen.getByText("Output: First saved answer"));
  expect(select).toHaveBeenLastCalledWith("first");
  expect(
    GET.mock.calls.every(([path]) => path.endsWith("/display/inputs")),
  ).toBe(true);
  expect(GET.mock.calls[1][1].params.query.cursor).toBe("next");
  view.unmount();
  client.clear();
});

it("does not fetch directory entries or show load more when the whole chat is already loaded", () => {
  const GET = vi.fn();
  const client = new QueryClient();
  const view = render(
    <QueryClientProvider client={client}>
      <TransportContext value={{ client: { GET } } as unknown as Transport}>
        <InputNavigation
          threadId="one"
          continuation="C1"
          turns={[
            {
              turn_id: "first",
              thread_message: false,
              input_position: 0,
              end_position: 2,
              preview: "First input",
            },
            {
              turn_id: "second",
              thread_message: false,
              input_position: 2,
              end_position: 4,
              preview: "Second input",
            },
          ]}
          hasEarlier={false}
          hasLater={false}
          reader={createRef()}
          entries={[]}
          onSelect={() => {}}
          localInputs={[]}
        />
      </TransportContext>
    </QueryClientProvider>,
  );
  expect(GET).not.toHaveBeenCalled();
  expect(
    screen.getByRole("button", { name: "Input 1: First input" }),
  ).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Input 2: Second input" }),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Load more inputs" })).toBeNull();
  view.unmount();
  client.clear();
});

it("keeps the current direct input across reports without selecting an offscreen future input", () => {
  const client = new QueryClient();
  const reader = createRef<HTMLDivElement>();
  const nav = (id: string, position: number) => ({
    turn_id: id,
    input_position: position,
    end_position: position + 1,
    preview: id,
    thread_message: false,
  });
  render(
    <QueryClientProvider client={client}>
      <TransportContext
        value={{ client: { GET: vi.fn() } } as unknown as Transport}
      >
        <InputNavigation
          threadId="one"
          turns={[
            { ...nav("First", 0), thread_message: undefined },
            { ...nav("Report", 1), thread_message: true },
            {
              ...nav("Daily", 2),
              schedule_origin: {
                schedule_id: "s",
                occurrence_id: "o",
                name_snapshot: "Daily",
              },
            },
            { ...nav("Legacy", 3), end_position: 5, thread_message: undefined },
            nav("Next", 5),
          ]}
          entries={[
            {
              // The hidden context at ordinal 3 was dropped by projection.
              position: 4,
              message_kind: "request",
              parts: [
                {
                  kind: "user",
                  metadata: {
                    harness_ui: {
                      thread_message: { source_thread_id: "other" },
                    },
                  },
                },
              ],
            },
          ]}
          localInputs={[]}
          hasEarlier={false}
          reader={reader}
          onSelect={() => {}}
        />
        <div ref={reader}>
          <section data-turn-id="First" />
          <section data-turn-id="Report" />
          <section data-turn-id="Next" />
        </div>
      </TransportContext>
    </QueryClientProvider>,
  );
  const first = screen.getByRole("button", { name: "Input 1: First" });
  const next = screen.getByRole("button", { name: "Input 2: Next" });
  expect(screen.getAllByRole("button")).toHaveLength(3);
  const element = reader.current!;
  Object.defineProperty(element, "clientHeight", { value: 400 });
  const sections = element.querySelectorAll("section");
  sections.forEach((section, index) => {
    section.getBoundingClientRect = () =>
      new DOMRect(
        0,
        [0, 150, 900][index] - element.scrollTop,
        500,
        [150, 750, 300][index],
      );
  });
  // The first observed viewport contains reports only; there is no prior marker.
  element.scrollTop = 300;
  fireEvent.scroll(element);
  fireEvent.click(next); // A selection without a landing must not become current.
  expect(first.getAttribute("aria-current")).toBe("location");
  element.scrollTop = 600; // The next prompt is visible but below the reading line.
  fireEvent.scroll(element);
  expect(first.getAttribute("aria-current")).toBe("location");
  element.scrollTop = 840;
  fireEvent.scroll(element);
  expect(next.getAttribute("aria-current")).toBe("location");
  element.scrollTop = 300; // Scroll back into reports, with Next now off screen.
  fireEvent.scroll(element);
  expect(first.getAttribute("aria-current")).toBe("location");
  client.clear();
});

it("tracks the unmounted input before reports only once the directory gap closes", async () => {
  const GET = vi
    .fn()
    .mockResolvedValueOnce({
      data: { turns: [{ turn_id: "A", preview: "A" }], next_cursor: "next" },
    })
    .mockResolvedValueOnce({
      data: { turns: [{ turn_id: "B", preview: "B" }], next_cursor: null },
    });
  const client = new QueryClient();
  const reader = createRef<HTMLDivElement>();
  const view = render(
    <QueryClientProvider client={client}>
      <TransportContext value={{ client: { GET } } as unknown as Transport}>
        <InputNavigation
          threadId="one"
          continuation="C1"
          turns={[
            {
              turn_id: "report",
              preview: "Report",
              input_position: 4,
              end_position: 8,
              thread_message: true,
            },
            {
              turn_id: "B",
              preview: "B",
              input_position: 8,
              end_position: 10,
              thread_message: false,
            },
          ]}
          entries={[]}
          localInputs={[]}
          hasEarlier
          reader={reader}
          onSelect={() => {}}
        />
        <div ref={reader}>
          <section data-turn-id="report" />
          <section data-turn-id="B" />
        </div>
      </TransportContext>
    </QueryClientProvider>,
  );
  const more = await screen.findByRole("button", { name: "Load more inputs" });
  const element = reader.current!;
  Object.defineProperty(element, "clientHeight", { value: 400 });
  const section = element.querySelector<HTMLElement>('[data-turn-id="B"]')!;
  section.getBoundingClientRect = () =>
    new DOMRect(0, 600 - element.scrollTop, 500, 300);
  const scrollTo = (offset: number) => {
    element.scrollTop = offset;
    fireEvent.scroll(element);
    return screen
      .queryByRole("button", { current: "location" })
      ?.getAttribute("aria-label");
  };

  // The next directory page might contain another input between A and B.
  expect(scrollTo(300)).toBeUndefined();
  expect(scrollTo(540)).toBe("B");
  expect(scrollTo(300)).toBeUndefined();
  fireEvent.click(more);
  await screen.findByRole("button", { name: "Input 2: B" });
  expect(scrollTo(300)).toBe("Input 1: A");
  expect(scrollTo(540)).toBe("Input 2: B");
  expect(scrollTo(300)).toBe("Input 1: A");
  expect(scrollTo(100)).toBe("Input 1: A");
  view.unmount();
  client.clear();
});

it("uses scoped guest navigation, keeps a short accessible preview and hides unknown partial inputs", async () => {
  const GET = vi.fn().mockResolvedValue({
    data: {
      turns: [
        { turn_id: "old", preview: "Long ".repeat(100) },
        { turn_id: "second", preview: "" },
        { turn_id: "worker", thread_message: true, preview: "Report" },
      ],
    },
  });
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <TransportContext
        value={{ client: { GET }, shareId: "link" } as unknown as Transport}
      >
        <InputNavigation
          threadId="one"
          continuation="C1"
          turns={[
            {
              turn_id: "partial",
              preview: "Unconfirmed",
              input_position: 10,
              end_position: 20,
            },
          ]}
          entries={[]}
          localInputs={[]}
          hasEarlier
          reader={createRef()}
          onSelect={() => {}}
        />
      </TransportContext>
    </QueryClientProvider>,
  );
  expect(
    (
      await screen.findByRole("button", { name: /^Input 1: Long/ })
    ).getAttribute("aria-label")!.length,
  ).toBeLessThan(110);
  expect(screen.getByRole("button", { name: "Input 2" })).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: /Unconfirmed|Report/ }),
  ).toBeNull();
  expect(GET.mock.calls[0][0]).toBe("/api/threads/{thread_id}/inputs");
  expect(GET.mock.calls[0][1].params.query.navigation_only).toBe(true);
  client.clear();
});

it("keeps one reader observer while streaming revisions update the active input", () => {
  const observe = vi.fn();
  const disconnect = vi.fn();
  const resize = vi.fn(function () {
    return { observe, disconnect };
  });
  vi.stubGlobal("ResizeObserver", resize);
  const client = new QueryClient();
  const reader = createRef<HTMLDivElement>();
  const view = (revision: number) => (
    <QueryClientProvider client={client}>
      <TransportContext
        value={{ client: { GET: vi.fn() } } as unknown as Transport}
      >
        <InputNavigation
          threadId="one"
          turns={[]}
          hasEarlier={false}
          reader={reader}
          entries={[]}
          onSelect={() => {}}
          localInputs={[]}
        />
        <div ref={reader}>
          <section data-turn-id="first">{revision}</section>
        </div>
      </TransportContext>
    </QueryClientProvider>
  );
  const rendered = render(view(0));
  for (let index = 1; index <= 30; index++) rendered.rerender(view(index));
  expect(resize).toHaveBeenCalledTimes(1);
  expect(observe).toHaveBeenCalledTimes(1);
  expect(disconnect).not.toHaveBeenCalled();
  rendered.unmount();
  expect(disconnect).toHaveBeenCalledTimes(1);
  client.clear();
});
