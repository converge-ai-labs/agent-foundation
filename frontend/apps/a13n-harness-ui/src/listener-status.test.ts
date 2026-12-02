import { expect, it } from "vitest";
import type { Schema } from "./transport/client";
import {
  IncompatibleStatusError,
  verifyListenerStatus,
} from "./listener-status";

const response = {
  api_version: "1",
  version: "1.2.3rc2",
  app: {},
  features: {},
};

it.each([
  ["API version mismatch", { api_version: "2" }],
  ["missing version", { version: undefined }],
  ["non-string version", { version: 1 }],
  ["empty version", { version: "" }],
  ["missing app", { app: undefined }],
  ["missing features", { features: undefined }],
])("rejects an incompatible listener: %s", (_, patch) => {
  expect(() =>
    verifyListenerStatus({ ...response, ...patch } as Schema<"ListenerStatus">),
  ).toThrow(IncompatibleStatusError);
});

it.each(["0.0.0", "1.2.3rc2"])(
  "accepts a compatible listener with version %s",
  (version) => {
    expect(() =>
      verifyListenerStatus({
        ...response,
        version,
      } as Schema<"ListenerStatus">),
    ).not.toThrow();
  },
);
