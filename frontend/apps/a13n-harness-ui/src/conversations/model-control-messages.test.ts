import { expect, it } from "vitest";
import { i18n } from "../i18n";
import { modelControlMessage } from "./model-control-messages";

it("leaves unknown labels, opaque diagnostics and unrecognized summary formats verbatim", async () => {
  await i18n.loadLanguages("zh-CN");
  for (const message of [
    "vendor_id=42: quota exceeded 原文",
    "Quick",
    "Deep",
    "Adaptive - provider/custom",
    "Budget - 8,192 tokens: raw detail",
    "Budget - 9007199254740993 tokens",
    "Budget - 9,007,199,254,740,993 tokens",
    "Thinking budget: 1,23 tokens",
    "Search models",
  ])
    expect(modelControlMessage(message, i18n.getFixedT("zh-CN"))).toBe(message);
  expect(
    modelControlMessage(
      "Thinking is controlled by extra_body. Edit the Model configuration before using an override.",
      i18n.getFixedT("zh-CN"),
    ),
  ).toContain("extra_body");
});
