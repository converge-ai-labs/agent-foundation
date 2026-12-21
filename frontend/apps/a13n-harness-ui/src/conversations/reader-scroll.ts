import { useMemo } from "react";

export function earlierPrefetchEdge(height: number) {
  return Math.min(500, Math.max(240, Math.round(height * 0.5)));
}

// A scroll event is also dispatched for layout, restoring a reading anchor,
// and following output. Only movement paired with a reader gesture prefetches.
export function useReaderScrollIntent() {
  return useMemo(() => {
    let lastTop = 0;
    let gestureUntil = -1;
    return {
      gesture: () => {
        gestureUntil = performance.now() + 500;
      },
      sync: (element: HTMLElement) => {
        lastTop = element.scrollTop;
      },
      upward: (element: HTMLElement) => {
        const up =
          element.scrollTop < lastTop && performance.now() <= gestureUntil;
        lastTop = element.scrollTop;
        return up;
      },
    };
  }, []);
}
