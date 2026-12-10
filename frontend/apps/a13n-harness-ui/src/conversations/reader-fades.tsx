import { useEffect, type RefObject } from "react";

/**
 * Exposes a scrollable reader's classic scrollbar width as `--reader-scrollbar`
 * so edge masks can fade the full text column while keeping a classic scrollbar
 * crisp; overlay scrollbars measure zero.
 */
export function useReaderScrollbar(
  reader: RefObject<HTMLElement | null>,
  enabled = true,
) {
  useEffect(() => {
    const element = reader.current;
    if (!enabled || !element) return;
    const sync = () => {
      element.style.setProperty(
        "--reader-scrollbar",
        `${Math.max(0, element.offsetWidth - element.clientWidth)}px`,
      );
    };
    sync();
    if (typeof ResizeObserver === "undefined") {
      return () => {
        element.style.removeProperty("--reader-scrollbar");
      };
    }
    // A classic scrollbar appearing or leaving resizes the content box.
    const observer = new ResizeObserver(sync);
    observer.observe(element);
    return () => {
      observer.disconnect();
      element.style.removeProperty("--reader-scrollbar");
    };
  }, [reader, enabled]);
}
