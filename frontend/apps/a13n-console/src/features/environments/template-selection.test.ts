import { expect, it } from "vitest";
import {
  cloudflareEligible,
  providerForRuntime,
  recipeDraftKey,
} from "./template-selection";

it.each([
  [0, false, { available: true, items: [{}] }, false],
  [1, false, undefined, true],
  [0, true, undefined, false],
  [0, true, { available: false, items: [] }, false],
  [0, true, { available: true, items: [] }, true],
  [0, true, { available: false, items: [{}] }, true],
] as const)(
  "gates Cloudflare with %s connections and admin=%s",
  (count, admin, deployments, expected) => {
    expect(cloudflareEligible(count, admin, deployments)).toBe(expected);
  },
);

it("retains an enabled runtime connection or auto-selects only an unambiguous match", () => {
  const providers = [
    { id: "enabled", type: "e2b", enabled: true },
    { id: "disabled", type: "e2b", enabled: false },
    { id: "local", type: "local", enabled: true },
  ];
  expect(providerForRuntime(providers, "e2b", "disabled")).toBe("enabled");
  const multiple = [...providers, { id: "second", type: "e2b", enabled: true }];
  expect(providerForRuntime(multiple, "e2b", "second")).toBe("second");
  expect(providerForRuntime(multiple, "e2b", "local")).toBe("");
  expect(providerForRuntime(multiple, "kubernetes")).toBe("");
});

it("shares recipes across connections of one standalone runtime, but keys catalog recipes by provider", () => {
  expect(recipeDraftKey(true, "e2b", "first")).toBe(
    recipeDraftKey(true, "e2b", "second"),
  );
  expect(recipeDraftKey(true, "e2b", "second")).not.toBe(
    recipeDraftKey(true, "local", "second"),
  );
  expect(recipeDraftKey(false, "e2b", "second")).toBe("second");
});
