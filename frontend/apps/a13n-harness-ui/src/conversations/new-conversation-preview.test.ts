import { expect, it } from "vitest";
import {
  coordinatorAvailability,
  previewReadiness,
} from "./new-conversation-preview";

it.each([
  ["initial load", false, true, false, "pending"],
  ["no result yet", false, false, false, "pending"],
  ["retry without data", false, true, true, "pending"],
  ["failed without data", false, false, true, "failed"],
  ["background refresh", true, true, false, "ready"],
  ["failed with stale data", true, false, true, "failed"],
  ["settled", true, false, false, "ready"],
] as const)(
  "classifies preview readiness: %s",
  (_, hasConfiguration, isFetching, isError, expected) => {
    expect(previewReadiness({ hasConfiguration, isFetching, isError })).toBe(
      expected,
    );
  },
);

it.each([
  [null, false, true, false, "no_project", false],
  ["project", true, true, false, undefined, false],
  ["project", false, false, true, undefined, false],
  ["project", false, true, true, undefined, true],
] as const)(
  "derives Coordinator availability for %s (error: %s, requested: %s)",
  (
    project,
    failed,
    requested,
    available,
    unavailableReason,
    defaultEnabled,
  ) => {
    expect(coordinatorAvailability(project, failed, requested)).toEqual({
      available,
      unavailableReason,
      defaultEnabled,
    });
  },
);
