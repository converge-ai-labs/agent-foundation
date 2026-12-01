import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import {
  applyItemPatch,
  isItemPatch,
  type DisplayItem,
  type ItemPatch,
} from "../src/display";

type PatchCase = { steps: { patch: ItemPatch | null }[]; items: DisplayItem[] };

it("applies the Python producer's serialized patches at every snapshot cut", () => {
  const cases = JSON.parse(
    readFileSync(
      new URL(
        "../../../../packages/a13n-stream-protocol/tests/fixtures/item-patches.json",
        import.meta.url,
      ),
      "utf8",
    ),
  ) as PatchCase[];
  for (const { steps, items } of cases) {
    const held = new Map<string, DisplayItem>();
    for (let cut = 0; cut <= steps.length; cut++) {
      const resumed = new Map(structuredClone([...held]));
      for (const { patch } of steps.slice(cut)) {
        expect(patch === null || isItemPatch(patch)).toBe(true);
        for (const item of applyItemPatch(resumed, patch))
          resumed.set(item.id, item);
      }
      expect([...resumed.values()]).toEqual(items);
      for (const item of applyItemPatch(held, steps[cut]?.patch))
        held.set(item.id, item);
    }
  }
});

it("rejects a missing item or text base without applying part of a mixed patch", () => {
  const item: DisplayItem = {
    id: "m",
    ordinal: 1,
    kind: "text_message",
    state: "in_progress",
    first_stream_id: "1-1",
    last_stream_id: "1-1",
    started_at: "2026-01-01T00:00:00Z",
    content: { text: "ready" },
  };
  const held = new Map([[item.id, item]]);
  expect(() =>
    applyItemPatch(held, {
      changes: [
        { op: "update", id: "m", set: { text: "new" } },
        { op: "update", id: "m", append: [{ path: ["missing"], text: "!" }] },
      ],
    }),
  ).toThrow("no text base");
  expect(held.get("m")?.content.text).toBe("ready");
  expect(() =>
    applyItemPatch(held, { changes: [{ op: "update", id: "other" }] }),
  ).toThrow("no item base");
  expect(
    isItemPatch({
      changes: [{ op: "update", id: "m", fields: { content: {} } }],
    }),
  ).toBe(false);
});
