import { expect, it } from "vitest";
import { findingListFilters } from "./list-filters";

it.each([
  ["all", undefined],
  ["open", false],
  ["closed", true],
])(
  "encodes the %s collection without serializing inherited filters",
  (state, closed) => {
    expect(findingListFilters("all", "all", "all", state)).toEqual({
      category: undefined,
      severity: undefined,
      assessment: undefined,
      closed,
    });
  },
);

it("combines category, severity, and assessment codes unchanged", () => {
  expect(
    findingListFilters("answer_quality", "high", "confirmed", "closed"),
  ).toEqual({
    category: "answer_quality",
    severity: "high",
    assessment: "confirmed",
    closed: true,
  });
});
