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
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createRef, type ComponentProps } from "react";
import { TransportContext } from "../transport/context";
import type { Schema, Transport } from "../transport/client";
import { InputNavigation } from "./input-navigation";
import { previewInput } from "./local-input";

afterEach(cleanup);

const makeItem = (i: number): Schema<"InputHistoryEntry"> => ({
  turn_id: `turn-${i}`,
  preview: `Prompt ${i}`,
  output_preview: `Answer ${i}`,
});
const page = (
  source: string,
  top: number,
  bottom: number,
  next_cursor?: string,
  history_revision = 0,
) => ({
  data: {
    continuation_id: source,
    history_revision,
    turns: Array.from({ length: top - bottom + 1 }, (_, index) =>
      makeItem(top - index),
    ),
    next_cursor,
  } satisfies Schema<"InputHistoryPage">,
});

function fixture(
  GET: ReturnType<typeof vi.fn>,
  props: Partial<ComponentProps<typeof InputNavigation>> = {},
) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  const onSelect = vi.fn();
  const reader = createRef<HTMLDivElement>();
  const draw = (next = props, shareId?: string) => (
    <QueryClientProvider client={queryClient}>
      <TransportContext
        value={{ client: { GET }, shareId } as unknown as Transport}
      >
        <InputNavigation
          threadId="thread-1"
          continuation="C1"
          historyRevision={0}
          localInputs={[]}
          turns={[]}
          reader={reader}
          onSelect={onSelect}
          {...next}
        />
        <div ref={reader}>
          <div data-turn-id="turn-30" />
          <div data-turn-id="report" />
          <div data-turn-id="turn-31" />
        </div>
      </TransportContext>
    </QueryClientProvider>
  );
  const result = render(draw());
  return {
    onSelect,
    reader,
    update: (next: typeof props, share?: string) =>
      result.rerender(draw(next, share)),
  };
}
const rail = () =>
  within(screen.getByRole("navigation", { name: "Input timeline" }));
const history = () =>
  within(screen.getByRole("navigation", { name: "Input history" }));

it("shows up to twelve recent direct inputs without reading transcript turns, and pages only the history list", async () => {
  const GET = vi
    .fn()
    .mockResolvedValueOnce(page("C1", 30, 19, "before-19"))
    .mockResolvedValueOnce(page("C1", 18, 12));
  const { onSelect } = fixture(GET, {
    localInputs: [
      {
        id: "turn-30",
        action: "send",
        state: "accepted",
        parts: previewInput("turn-30", ["Already saved"]),
      },
      {
        id: "turn-31",
        action: "send",
        state: "accepted",
        parts: previewInput("turn-31", ["Just sent"]),
      },
      {
        id: "steer",
        action: "steer",
        state: "accepted",
        parts: previewInput("steer", ["Steer"]),
      },
      {
        id: "pending",
        action: "send",
        state: "pending",
        parts: previewInput("pending", ["Pending"]),
      },
    ],
  });
  const saved = await screen.findByRole("button", { name: "Prompt 30" });
  expect(GET.mock.calls[0]).toMatchObject([
    "/api/threads/{thread_id}/input-history",
    { params: { query: { expected_continuation_id: "C1", limit: 12 } } },
  ]);
  expect(rail().getAllByRole("button")).toHaveLength(12);
  expect(rail().getAllByRole("button").at(0)?.getAttribute("aria-label")).toBe(
    "Prompt 20",
  );
  expect(rail().getAllByRole("button").at(-1)?.getAttribute("aria-label")).toBe(
    "Just sent",
  );
  for (const name of ["Prompt 19", "Already saved", "Steer", "Pending"])
    expect(rail().queryByRole("button", { name })).toBeNull();
  fireEvent.focus(saved);
  expect(await screen.findByText("Answer 30")).toBeTruthy();
  fireEvent.click(saved);
  expect(onSelect).toHaveBeenLastCalledWith("turn-30");

  fireEvent.click(screen.getByRole("button", { name: "Input history" }));
  expect(
    history().getAllByRole("button").at(0)?.getAttribute("aria-label"),
  ).toBe("Just sent");
  fireEvent.click(history().getByRole("button", { name: "Load older inputs" }));
  const historical = await history().findByRole("button", {
    name: "Prompt 18",
  });
  expect(GET.mock.calls[1][1].params.query.cursor).toBe("before-19");
  expect(rail().queryByRole("button", { name: "Prompt 18" })).toBeNull();
  expect(rail().getAllByRole("button")).toHaveLength(12);
  fireEvent.click(historical);
  expect(onSelect).toHaveBeenLastCalledWith("turn-18");
});

const composerId = `input_${"a".repeat(32)}`;
const acceptedSend = {
  id: composerId,
  action: "send" as const,
  state: "accepted" as const,
  parts: previewInput(composerId, ["Prompt 31"]),
};
function withConfirmedSend(firstInput = false) {
  const response = page("C2", 31, firstInput ? 31 : 30);
  response.data.turns[0].composer_source_id = composerId;
  return response;
}

it.each([false, true])(
  "keeps an accepted Send visible when the transcript confirms before the directory (first input: %s)",
  async (firstInput) => {
    let finish!: (output: ReturnType<typeof page>) => void;
    const updatePage = new Promise<ReturnType<typeof page>>((resolve) => {
      finish = resolve;
    });
    const GET = vi.fn();
    if (!firstInput) GET.mockResolvedValueOnce(page("C1", 30, 30));
    GET.mockReturnValueOnce(updatePage);
    const { update, onSelect } = fixture(GET, {
      continuation: firstInput ? undefined : "C1",
      localInputs: [acceptedSend],
    });
    if (!firstInput) await screen.findByRole("button", { name: "Prompt 30" });
    const tick = rail().getByRole("button", { name: "Prompt 31" });
    update({
      continuation: "C2",
      turns: [
        {
          ...makeItem(31),
          input_position: 8,
          end_position: 9,
          thread_message: false,
        },
      ],
    });
    expect(rail().getAllByRole("button", { name: "Prompt 31" })).toEqual([
      tick,
    ]);
    await act(async () => finish(withConfirmedSend(firstInput)));
    fireEvent.focus(tick);
    expect(await screen.findByText("Answer 31")).toBeTruthy();
    expect(rail().getAllByRole("button", { name: "Prompt 31" })).toEqual([
      tick,
    ]);
    fireEvent.click(tick);
    expect(onSelect).toHaveBeenLastCalledWith("turn-31");
  },
);

it("deduplicates a Send when the directory confirms first and retargets its already open history row", async () => {
  const GET = vi
    .fn()
    .mockResolvedValueOnce(page("C1", 30, 30))
    .mockResolvedValueOnce(withConfirmedSend());
  const { update, onSelect } = fixture(GET, { localInputs: [acceptedSend] });
  await screen.findByRole("button", { name: "Prompt 30" });
  const tick = rail().getByRole("button", { name: "Prompt 31" });
  fireEvent.click(screen.getByRole("button", { name: "Input history" }));
  const row = history().getByRole("button", { name: "Prompt 31" });
  row.focus();
  update({ continuation: "C2", localInputs: [acceptedSend] });
  await history().findByText("Answer 31");
  expect(rail().getAllByRole("button", { name: "Prompt 31" })).toEqual([tick]);
  expect(history().getAllByRole("button", { name: "Prompt 31" })).toEqual([
    row,
  ]);
  expect(document.activeElement).toBe(row);
  update({ continuation: "C2" });
  expect(rail().getAllByRole("button", { name: "Prompt 31" })).toEqual([tick]);
  fireEvent.click(row);
  expect(onSelect).toHaveBeenLastCalledWith("turn-31");
});

it("keeps the rail and open paginated history across a slow checkpoint, but closes them on rewrite", async () => {
  let finish!: (output: ReturnType<typeof page>) => void;
  const updatePage = new Promise<ReturnType<typeof page>>((resolve) => {
    finish = resolve;
  });
  const GET = vi
    .fn()
    .mockResolvedValueOnce(page("C1", 30, 29, "first"))
    .mockResolvedValueOnce(page("C1", 28, 27, "second"))
    .mockReturnValueOnce(updatePage)
    .mockResolvedValueOnce(page("C2", 26, 25))
    .mockResolvedValueOnce(page("C3", 4, 4, undefined, 1));
  const { update } = fixture(GET);
  const tick = await screen.findByRole("button", { name: "Prompt 30" });
  fireEvent.click(screen.getByRole("button", { name: "Input history" }));
  fireEvent.click(history().getByRole("button", { name: "Load older inputs" }));
  const older = await history().findByRole("button", { name: "Prompt 28" });
  older.focus();
  update({ continuation: "C2" });
  expect(rail().getByRole("button", { name: "Prompt 30" })).toBe(tick);
  expect(document.activeElement).toBe(older);
  fireEvent.click(history().getByRole("button", { name: "Load older inputs" }));
  await history().findByRole("button", { name: "Prompt 25" });
  expect(GET.mock.calls[3][1].params.query).toMatchObject({
    expected_continuation_id: undefined,
    cursor: "second",
  });
  await act(async () => finish(page("C2", 31, 29, "third")));
  await rail().findByRole("button", { name: "Prompt 31" });
  expect(history().getByRole("button", { name: "Prompt 28" })).toBe(older);
  expect(history().queryByRole("button", { name: "Prompt 31" })).toBeNull();
  update({ continuation: "C3", historyRevision: 1 });
  expect(
    screen.queryByRole("navigation", { name: "Input history" }),
  ).toBeNull();
  expect(screen.queryByRole("button", { name: "Prompt 30" })).toBeNull();
  await screen.findByRole("button", { name: "Prompt 4" });
});

it("does not retain the owner's recent inputs through a shared grant or Thread change", async () => {
  const GET = vi
    .fn()
    .mockResolvedValueOnce(page("C1", 30, 29))
    .mockResolvedValueOnce(page("C1", 6, 6))
    .mockResolvedValueOnce(page("C1", 1, 1));
  const { update } = fixture(GET);
  await screen.findByRole("button", { name: "Prompt 30" });
  update({}, "grant-a");
  expect(screen.queryByRole("button", { name: "Prompt 30" })).toBeNull();
  await screen.findByRole("button", { name: "Prompt 6" });
  update({ threadId: "thread-2" }, "grant-a");
  expect(screen.queryByRole("button", { name: "Prompt 6" })).toBeNull();
  await screen.findByRole("button", { name: "Prompt 1" });
  expect(GET.mock.calls.at(-1)?.[1].params.path.thread_id).toBe("thread-2");
});

it("finds an unmounted direct predecessor through reports only when the directory confirms it", async () => {
  const GET = vi
    .fn()
    .mockResolvedValueOnce(page("C1", 31, 30))
    .mockResolvedValueOnce(page("C2", 31, 31, "more"));
  const { reader, update } = fixture(GET);
  const first = await screen.findByRole("button", { name: "Prompt 30" });
  const second = screen.getByRole("button", { name: "Prompt 31" });
  const rect = (top: number) => ({ top, height: 80 }) as DOMRect;
  const [earlier, report, later] = reader.current!.children;
  vi.spyOn(reader.current!, "getBoundingClientRect").mockReturnValue(rect(0));
  vi.spyOn(earlier, "getBoundingClientRect").mockReturnValue(new DOMRect());
  vi.spyOn(report, "getBoundingClientRect").mockReturnValue(rect(10));
  const laterRect = vi
    .spyOn(later, "getBoundingClientRect")
    .mockReturnValue(rect(640));
  fireEvent.scroll(reader.current!);
  expect(first.getAttribute("aria-current")).toBe("location");
  expect(second.getAttribute("aria-current")).toBeNull();
  laterRect.mockReturnValue(rect(40));
  fireEvent.scroll(reader.current!);
  expect(second.getAttribute("aria-current")).toBe("location");
  laterRect.mockReturnValue(rect(640));
  fireEvent.scroll(reader.current!);
  expect(first.getAttribute("aria-current")).toBe("location");
  update({ continuation: "C2" });
  await within(
    screen.getByRole("navigation", { name: "Input timeline" }),
  ).findByRole("button", { name: "Prompt 31" });
  await waitFor(() =>
    expect(rail().queryByRole("button", { name: "Prompt 30" })).toBeNull(),
  );
  expect(second.getAttribute("aria-current")).toBeNull();
});
