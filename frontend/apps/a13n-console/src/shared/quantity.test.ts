import { expect, test } from "vitest";
import { i18n } from "../i18n";
import { formatDurationHuman } from "./quantity";

test("formats mixed durations with Console translations", async () => {
  await i18n.loadLanguages("zh-CN");
  const en = i18n.getFixedT("en");
  const zh = i18n.getFixedT("zh-CN");
  expect(formatDurationHuman(0, "seconds", en)).toBe("0 seconds");
  expect(formatDurationHuman(1800, "seconds", en)).toBe("30 minutes");
  expect(formatDurationHuman(90, "minutes", en)).toBe("1 hour 30 minutes");
  expect(formatDurationHuman(90, "seconds", en)).toBe("1 minute 30 seconds");
  expect(formatDurationHuman(500, "milliseconds", en)).toBe("500 ms");
  expect(formatDurationHuman(86_400, "seconds", zh, "zh-CN")).toBe("1 天");
});
