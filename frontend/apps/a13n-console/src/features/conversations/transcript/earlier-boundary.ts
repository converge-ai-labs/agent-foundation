import { useLayoutEffect, useRef } from "react";

type BoundaryState = "ready" | "busy" | "blocked";
type Boundary = { state: BoundaryState; load: () => void };

const stages = new WeakMap<HTMLElement, Map<HTMLElement, Boundary>>();

/** Register Chat page gaps, including gaps that are waiting for an explicit retry. */
export function useEarlierBoundary(
  enabled: boolean,
  state: BoundaryState,
  request: unknown,
  load: () => void,
) {
  const marker = useRef<HTMLDivElement>(null);
  const boundary = useRef({ state, load });
  useLayoutEffect(() => {
    boundary.current.load = load;
  });
  useLayoutEffect(() => {
    // Keep a newly scheduled request busy even if the next render still has
    // the old result. The request or its state changes when React sees it.
    boundary.current.state = state;
  }, [state, request]);
  useLayoutEffect(() => {
    const element = marker.current;
    const stage = element?.closest<HTMLElement>("[data-session-stage]");
    if (!enabled || !element || !stage) return;
    const boundaries = stages.get(stage) ?? new Map<HTMLElement, Boundary>();
    stages.set(stage, boundaries);
    boundaries.set(element, boundary.current);
    return () => {
      boundaries.delete(element);
    };
  }, [enabled]);
  return { marker, start: () => start(boundary.current) };
}

function start(boundary: Boundary) {
  if (boundary.state === "busy") return;
  boundary.state = "busy";
  boundary.load();
}

/** Called by the stage's scroll owner on upward reader intent. */
export function loadEarlierAt(stage: HTMLElement) {
  const boundaries = stages.get(stage);
  if (!boundaries?.size) return;
  const viewportTop = stage.getBoundingClientRect().top + stage.clientTop;
  const nearTop = viewportTop - stage.clientHeight;
  const viewportBottom = viewportTop + stage.clientHeight;
  let nearest: Boundary | undefined;
  let nearestTop = -Infinity;
  for (const [element, boundary] of boundaries) {
    // A request in flight owns the stage until the prepend has committed.
    if (boundary.state === "busy") return;
    if (element.closest("[hidden], [inert]")) continue;
    const bounds = element.getBoundingClientRect();
    // Moving backward through chronological content, the lowest visible
    // (or approaching) gap is encountered before any gap above it.
    if (
      bounds.bottom > nearTop &&
      bounds.top < viewportBottom &&
      bounds.top > nearestTop
    ) {
      nearest = boundary;
      nearestTop = bounds.top;
    }
  }
  if (nearest?.state === "ready") start(nearest);
}
