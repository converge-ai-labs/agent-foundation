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
              input_position: 20,
              end_position: 22,
              preview: "Latest input",
              output_preview: "Latest saved answer",
            },
          ]}
          hasEarlier
          reader={createRef()}
          revision={1}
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
              input_position: 0,
              end_position: 2,
              preview: "First input",
            },
            {
              turn_id: "second",
              input_position: 2,
              end_position: 4,
              preview: "Second input",
            },
          ]}
          hasEarlier={false}
          hasLater={false}
          reader={createRef()}
          revision={1}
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
          revision={revision}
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
