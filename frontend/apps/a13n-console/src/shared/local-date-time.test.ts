import { expect, it } from "vitest";
import {
  formatLocalDateTime,
  parseLocalDateTime,
  localTimeHasPassed,
} from "./local-date-time";

it("rejects nonexistent dates and round-trips a valid local time", () => {
  expect(parseLocalDateTime("2026-02-30T14:30")).toBeUndefined();
  expect(parseLocalDateTime("2026-09-09T25:00")).toBeUndefined();
  expect(parseLocalDateTime("")).toBeUndefined();
  expect(parseLocalDateTime("2026-09-09T14:30:60")).toBeUndefined();
  expect(
    formatLocalDateTime(parseLocalDateTime("2026-09-09T14:30:15")!, "second"),
  ).toBe("2026-09-09T14:30:15");
  expect(formatLocalDateTime(parseLocalDateTime("2024-02-29T14:30")!)).toBe(
    "2024-02-29T14:30",
  );
});

it.each([
  [8, 23, 59, 59, true],
  [9, 13, 59, 59, true],
  [9, 14, 29, 59, true],
  [9, 14, 30, 10, true],
  [9, 14, 30, 11, false],
  [9, 14, 59, 59, false],
  [10, 0, 0, 0, false],
] as const)(
  "checks the end of the selectable unit on %s at %s:%s:%s",
  (day, hour, minute, second, past) => {
    const now = new Date(2026, 8, 9, 14, 30, 10).getTime();
    expect(
      localTimeHasPassed(new Date(2026, 8, day), [hour, minute, second], now),
    ).toBe(past);
  },
);
