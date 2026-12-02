import type { Observation } from "./overview";
import { sumCosts } from "../../shared/cost";

type CostObservation = Pick<Observation, "id" | "cost_usd">;

/** Sum each observation's own reported cost once, never token-derived estimates. */
export function observationCost(observations: readonly CostObservation[]) {
  const unique = new Map(observations.map((item) => [item.id, item]));
  return sumCosts([...unique.values()].map((item) => item.cost_usd));
}

/** Resolve a complete cost or leave it unknown; do not expose partial pages. */
export async function readTraceCost(
  root: CostObservation,
  fetchPage: (
    cursor?: string,
  ) => Promise<{ items: CostObservation[]; next_cursor: string | null } | null>,
) {
  const observations = new Map<string, CostObservation>();
  const cursors = new Set<string>();
  let cursor: string | undefined;
  // At most 2,000 observations per trace. Larger traces stay unknown.
  for (let page = 0; page < 20; page++) {
    const collection = await fetchPage(cursor);
    if (!collection) break;
    for (const observation of collection.items)
      observations.set(observation.id, observation);
    if (collection.next_cursor === null) {
      if (!observations.has(root.id)) observations.set(root.id, root);
      return observationCost([...observations.values()]).total;
    }
    if (cursors.has(collection.next_cursor)) break;
    cursors.add(collection.next_cursor);
    cursor = collection.next_cursor;
  }
  return null;
}
