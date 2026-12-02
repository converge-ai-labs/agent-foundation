import { expect, it } from "vitest";
import { balanceShards } from "./duration-sequencer";

it("assigns the longest files first to the least-loaded shard", () => {
  const files = [
    { key: "large", value: "large", milliseconds: 9 },
    { key: "medium", value: "medium", milliseconds: 7 },
    { key: "small", value: "small", milliseconds: 4 },
    { key: "new", value: "new", milliseconds: 2 },
  ];
  expect(balanceShards(files, 3)).toEqual([
    ["large"],
    ["medium"],
    ["small", "new"],
  ]);
});

it("assigns every file once and resolves equal weights independently of discovery order", () => {
  const files = ["unit:c", "dom:a", "unit:b", "unit:a"].map((key) => ({
    key,
    value: key,
    milliseconds: 400,
  }));
  const expected = [["dom:a", "unit:c"], ["unit:a"], ["unit:b"]];
  expect(balanceShards(files, 3)).toEqual(expected);
  expect(balanceShards([...files].reverse(), 3)).toEqual(expected);
  expect(balanceShards(files.slice(0, 1), 3)).toEqual([["unit:c"], [], []]);
});
