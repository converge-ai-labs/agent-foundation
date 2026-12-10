import { expect, it } from "vitest";
import { ApiError } from "../transport/client";
import { configurationErrorKind } from "./configuration-conflict";

it.each([
  [new ApiError("Conflict", 409, "thread_configuration_conflict"), "conflict"],
  [new ApiError("Invalid", 422), "validation"],
  [new ApiError("Busy", 409, "thread_busy"), "validation"],
  [new ApiError("Timed out", 408), "uncertain"],
  [new ApiError("Unavailable", 503), "uncertain"],
  [new TypeError("Lost response"), "uncertain"],
])(
  "classifies %s without conflating conflicts and uncertain outcomes",
  (error, kind) => {
    expect(configurationErrorKind(error)).toBe(kind);
  },
);
