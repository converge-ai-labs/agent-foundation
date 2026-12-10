import { expect, it } from "vitest";
import { executionTime } from "./execution-time";

it.each([
  [999, "<1s"],
  [65200, "1m 5s"],
  [3660000, "1h 1m"],
])("formats recorded time %s as %s", (value, expected) => {
  expect(executionTime(Number(value))).toBe(expected);
});
it.each([undefined, NaN])("does not invent time for %s", (value) => {
  expect(executionTime(value)).toBeUndefined();
});
