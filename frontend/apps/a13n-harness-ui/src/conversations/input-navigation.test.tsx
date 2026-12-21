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

it("loads directory pages only while open, merges newer tail turns without dropping them, and avoids misleading numbers", async () => {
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
  const renderNav = (continuation: string) => (
    <QueryClientProvider client={client}>
      <TransportContext value={{ client: { GET } } as unknown as Transport}>
        <InputNavigation
          threadId="one"
          continuation={continuation}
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
    </QueryClientProvider>
  );
  const view = render(renderNav("C1"));
  // Never fetches on mount before the user opens the popover.
  expect(GET).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Input history" }));
  await waitFor(() => expect(GET).toHaveBeenCalledTimes(1));
  const first = await screen.findByRole("button", { name: /First input/ });
  // Directory entry 1 is numbered; newer loaded tail turns remain visible
  // without misleading 1-based numbers while more pages exist.
  expect(first.querySelector("small")?.textContent).toBe("1");
  const latest = screen.getByRole("button", { name: /Latest input/ });
  expect(latest.querySelector("small")).toBeNull();
  const converted = screen.getByRole("button", {
    name: /Locally accepted text…/,
  });
  expect(converted.querySelector("small")).toBeNull();
  expect(screen.queryByText("Not in directory")).toBeNull();
  expect(screen.queryByText(/Unconfirmed input/)).toBeNull();
  expect(screen.getByText("Output: First saved answer")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Load more inputs" }));
  await waitFor(() => expect(GET).toHaveBeenCalledTimes(2));
  const second = await screen.findByRole("button", { name: /Second input/ });
  expect(second.querySelector("small")?.textContent).toBe("2");
  expect(
    screen.getByRole("button", { name: /Latest input/ }).querySelector("small")
      ?.textContent,
  ).toBe("3");
  expect(
    screen
      .getByRole("button", { name: /Locally accepted text…/ })
      .querySelector("small")?.textContent,
  ).toBe("4");
  expect(GET.mock.calls.every(([path]) => path.endsWith("/inputs"))).toBe(true);
  expect(GET.mock.calls[1][1].params.query.cursor).toBe("next");

  fireEvent.click(second);
  expect(select).toHaveBeenCalledWith("second");

  // Checkpoint turnover while closed must not trigger a background refetch.
  view.rerender(renderNav("C2"));
  await waitFor(() => expect(GET).toHaveBeenCalledTimes(2));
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
