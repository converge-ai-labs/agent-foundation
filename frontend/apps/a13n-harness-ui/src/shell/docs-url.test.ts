// @vitest-environment node
import { it, expect } from "vitest";
import { docsUrl } from "./docs-url";

it.each(["zh-CN", "ja", "ko", "es", "pt-BR", "de", "fr"])(
  "links to translated docs in %s",
  (language) => {
    expect(
      docsUrl("a13n-harness-ui/host-browser#device-browser", language),
    ).toBe(
      `https://a13n.dev/docs/${language}/a13n-harness-ui/host-browser#device-browser`,
    );
  },
);

it.each(["en", "hi"])("uses unprefixed docs for %s", (language) => {
  expect(docsUrl("a13n-harness-ui", language)).toBe(
    "https://a13n.dev/docs/a13n-harness-ui",
  );
});
