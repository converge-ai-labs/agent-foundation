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

it("loads directory pages on demand and excludes steer and duplicate local inputs", async () => {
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
              turn_id: "first",
              input_position: 0,
              end_position: 2,
              preview: "First input",
              output_preview: "First saved answer",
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
              id: "first",
              action: "send",
              state: "accepted",
              parts: previewInput("first", ["First input"]),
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
  await screen.findByRole("button", { name: "Input 1: First input" });
  expect(
    screen.getByRole("button", { name: "Input 2: Locally accepted text…" }),
  ).toBeTruthy();
  expect(GET).not.toHaveBeenCalled();
  expect(
    screen.queryByRole("button", { name: "Input 2: Second input" }),
  ).toBeNull();
  fireEvent.click(
    await screen.findByRole("button", { name: "Load more inputs" }),
  );
  await waitFor(() => expect(GET).toHaveBeenCalledTimes(1));
  fireEvent.click(
    await screen.findByRole("button", { name: "Load more inputs" }),
  );
  const second = await screen.findByRole("button", {
    name: "Input 2: Second input",
  });
  expect(
    screen.getAllByRole("button", { name: "Input 1: First input" }),
  ).toHaveLength(1);
  expect(screen.queryByText("Not in directory")).toBeNull();
  expect(
    screen.queryByRole("button", { name: /Unconfirmed input/ }),
  ).toBeNull();
  fireEvent.focus(screen.getByRole("button", { name: "Input 1: First input" }));
  expect(await screen.findByText("First saved answer")).toBeTruthy();
  fireEvent.click(second);
  expect(select).toHaveBeenCalledWith("second");
  fireEvent.click(screen.getByRole("button", { name: "Input history" }));
  expect(await screen.findByText("Output: First saved answer")).toBeTruthy();
  fireEvent.click(screen.getByText("Output: First saved answer"));
  expect(select).toHaveBeenLastCalledWith("first");
  await waitFor(() => expect(GET).toHaveBeenCalledTimes(2));
  expect(GET.mock.calls.every(([path]) => path.endsWith("/inputs"))).toBe(true);
  expect(GET.mock.calls[1][1].params.query.cursor).toBe("next");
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
