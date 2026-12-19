import { expect, it } from "vitest";
import { i18n } from "../i18n";
import { ApiError } from "../transport/client";
import { composerMessage, stopMessage } from "./composer-messages";

it("translates known feedback while retaining interpolated identifiers and unknown diagnostics", async () => {
  await i18n.loadLanguages("zh-CN");
  const t = i18n.getFixedT("zh-CN");
  expect(
    composerMessage("{{name}} exceeds 10 MiB.", t, {
      name: "/tmp/My Report.md",
    }),
  ).toBe("/tmp/My Report.md 超过 10 MiB。");
  const diagnostic =
    "vendor_raw: {{identifier}} quota exceeded /srv/source.txt";
  expect(composerMessage(diagnostic, t)).toBe(diagnostic);
  expect(
    composerMessage("Could not load skills: {{message}}", t, {
      message: diagnostic,
    }),
  ).toBe(`无法加载技能：${diagnostic}`);
});

it("preserves server-provided Stop rejection details", () => {
  const request = {
    receipt: "receipt",
    attempt: 1,
    phase: "rejected" as const,
    message: "unused",
    rejection: new ApiError("Request failed (400).", 400, undefined, false),
  };
  expect(stopMessage(request, i18n.getFixedT("en"))).toContain(
    "Request failed (400).",
  );
  const detail = "Request failed (400).";
  expect(stopMessage(request, i18n.getFixedT("zh-CN"))).toContain(detail);
});
