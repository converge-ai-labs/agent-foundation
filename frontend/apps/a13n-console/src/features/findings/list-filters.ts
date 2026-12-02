import type { Schema } from "../../shared/api";

export function findingListFilters(
  category: string,
  severity: string,
  assessment: string,
  state: string,
) {
  return {
    category:
      category === "all"
        ? undefined
        : (category as Schema["Finding"]["category"]),
    severity:
      severity === "all"
        ? undefined
        : (severity as Schema["Finding"]["severity"]),
    assessment:
      assessment === "all"
        ? undefined
        : (assessment as Schema["Finding"]["assessment"]),
    closed: state === "all" ? undefined : state === "closed",
  };
}
