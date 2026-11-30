import { expect, it } from "vitest";
import { parse } from "yaml";
import { toggleNativeTool } from "./native-tools";
import type { Schema } from "../transport/client";

const xSearch: Schema<"ModelToolChoice"> = {
  value: "x_search",
  label: "X Search",
  description: "Native X search",
  recommended: true,
  capability: {
    capability: "NativeTool",
    configuration: { kind: "x_search" },
  },
};
it("toggles one native tool without replacing custom tools, web parameters or comments", () => {
  const source =
    "# Agent\ncapabilities:\n  - capability: web\n    configuration:\n      # keep proxy\n      search: {backends: [native, default], native: {external_web_access: true}}\n      scrape: {backends: [default]}\n      download: {enabled: true}\n  - capability: NativeTool\n    configuration: {kind: code_execution, provider_option: retained}\n";
  const enabled = toggleNativeTool(source, xSearch, true);
  expect(enabled).toContain("# keep proxy");
  expect(parse(enabled).capabilities[0].configuration).toEqual({
    search: {
      backends: ["native", "default"],
      native: { external_web_access: true },
    },
    scrape: { backends: ["default"] },
    download: { enabled: true },
  });
  expect(parse(enabled).capabilities[1]).toEqual(parse(source).capabilities[1]);
  expect(parse(enabled).capabilities[2]).toEqual(xSearch.capability);
  const disabled = toggleNativeTool(enabled, xSearch, false);
  expect(parse(disabled)).toEqual(parse(source));
});
it("does not duplicate a configured tool and can author an empty capability list", () => {
  const once = toggleNativeTool("capabilities: []\n", xSearch, true);
  expect(parse(toggleNativeTool(once, xSearch, true))).toEqual(parse(once));
  expect(parse(once).capabilities).toHaveLength(1);
});
