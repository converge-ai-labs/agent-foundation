import { expect, test } from "vitest";
import {
  availableByteUnits,
  availableDurationUnits,
  composeBytes,
  composeDuration,
  decomposeBytes,
  decomposeDuration,
  formatBytes,
  formatCount,
  parseByteInput,
  parseDurationInput,
  splitDuration,
} from "../src/lib/quantity";

test("byte quantities use IEC units and preserve every tested wire integer", () => {
  expect(decomposeBytes(4 * 1024 ** 3, "bytes")).toEqual({
    amount: "4",
    unit: "GiB",
  });
  expect(decomposeBytes(1536, "mib", ["MiB", "GiB"])).toEqual({
    amount: "1.5",
    unit: "GiB",
  });
  expect(decomposeBytes(5121, "bytes")).toEqual({ amount: "5121", unit: "B" });
  for (const raw of [
    0,
    1,
    1025,
    1048577,
    1.25 * 1024 ** 4,
    Number.MAX_SAFE_INTEGER,
  ]) {
    const { amount, unit } = decomposeBytes(raw, "bytes");
    expect(composeBytes(amount, unit, "bytes")).toEqual({
      value: raw,
      valid: true,
      integer: true,
    });
  }
  expect(composeBytes("1.5", "GiB", "mib")).toEqual({
    value: 1536,
    valid: true,
    integer: true,
  });
  expect(composeBytes("0.1", "MiB", "bytes")).toEqual({
    value: 104857.6,
    valid: true,
    integer: false,
  });
  expect(composeBytes("9007199254740993", "B", "bytes").valid).toBe(false);
  expect(composeBytes("1e999", "KiB", "bytes").valid).toBe(false);
  expect(composeBytes("1e-999", "KiB", "bytes").valid).toBe(false);
});

test("duration quantities keep milliseconds, seconds and minutes distinct", () => {
  expect(decomposeDuration(10_800_000, "milliseconds")).toEqual({
    amount: "3",
    unit: "hr",
  });
  expect(decomposeDuration(90, "seconds")).toEqual({
    amount: "1.5",
    unit: "min",
  });
  expect(decomposeDuration(1001, "milliseconds")).toEqual({
    amount: "1001",
    unit: "ms",
  });
  expect(composeDuration("1.001", "s", "milliseconds")).toEqual({
    value: 1001,
    valid: true,
    integer: true,
  });
  expect(composeDuration("2", "hr", "minutes")).toEqual({
    value: 120,
    valid: true,
    integer: true,
  });
  expect(composeDuration("0.025", "min", "seconds")).toEqual({
    value: 1.5,
    valid: true,
    integer: false,
  });
  expect(composeDuration("1", "s", "minutes").valid).toBe(false);
});

test("parses plain unit pastes without guessing malformed or compound input", () => {
  for (const [input, amount, unit] of [
    ["4 GiB", "4", "GiB"],
    ["512mb", "512", "MiB"],
    ["256 KB", "256", "KiB"],
    ["64k", "64", "KiB"],
  ]) {
    expect(parseByteInput(input)).toEqual({ amount, unit });
  }
  for (const [input, amount, unit] of [
    ["30m", "30", "min"],
    ["2h", "2", "hr"],
    ["1d", "1", "d"],
    ["45s", "45", "s"],
    ["500ms", "500", "ms"],
  ]) {
    expect(parseDurationInput(input)).toEqual({ amount, unit });
  }
  expect(parseByteInput("4 GB / 2")).toBeUndefined();
  expect(parseDurationInput("1h 30m")).toBeUndefined();
});

test("filters units to bounds without hiding the current or default representation", () => {
  expect(availableByteUnits("bytes", { max: 262144 })).toEqual(["B", "KiB"]);
  expect(
    availableByteUnits("bytes", { max: 262144, value: 1024 ** 3 }),
  ).toEqual(["B", "KiB", "GiB"]);
  expect(availableDurationUnits("seconds", { max: 300 })).toEqual(["s", "min"]);
  expect(
    availableDurationUnits("milliseconds", { min: 1000, max: 300_000 }),
  ).toEqual(["s", "min"]);
  expect(
    availableDurationUnits("milliseconds", {
      min: 1000,
      max: 300_000,
      defaultValue: 500,
    }),
  ).toEqual(["ms", "s", "min"]);
});

test("formats byte quantities and counts using the requested locale", () => {
  expect(formatBytes(512, "en")).toBe("512 B");
  expect(formatBytes(1.5 * 1024 ** 2, "en")).toBe("1.5 MiB");
  expect(formatBytes(1024 ** 6, "en")).toBe("1 EiB");
  expect(formatCount(12345678, "hi")).toBe("1,23,45,678");
  expect(formatBytes(Infinity, "en")).toBe("—");
});

test("splits signed durations into units without attaching display copy", () => {
  expect(splitDuration(-90_501, "milliseconds")).toEqual({
    negative: true,
    parts: [
      { unit: "min", count: 1 },
      { unit: "s", count: 30 },
      { unit: "ms", count: 501 },
    ],
  });
  expect(splitDuration(0, "seconds")).toEqual({
    negative: false,
    parts: [{ unit: "s", count: 0 }],
  });
  expect(splitDuration(86_400 + 3_600 + 60 + 0.125, "seconds")).toEqual({
    negative: false,
    parts: [
      { unit: "d", count: 1 },
      { unit: "hr", count: 1 },
      { unit: "min", count: 1 },
      { unit: "s", count: 0.125 },
    ],
  });
  expect(splitDuration(Infinity, "seconds")).toEqual({
    negative: false,
    parts: [],
  });
});
