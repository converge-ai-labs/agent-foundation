// Viewport intersections include clipping by nested conversation readers.
const targets = new Map<Element, (visible: boolean) => void>();
let observer: IntersectionObserver | undefined;
export function observeNear(
  element: Element,
  update: (visible: boolean) => void,
) {
  if (typeof IntersectionObserver === "undefined") {
    update(true);
    return () => {};
  }
  observer ??= new IntersectionObserver(
    (entries) => {
      for (const entry of entries)
        targets.get(entry.target)?.(entry.isIntersecting);
    },
    { rootMargin: "500px" },
  );
  targets.set(element, update);
  observer.observe(element);
  return () => {
    targets.delete(element);
    observer?.unobserve(element);
    if (!targets.size) {
      observer?.disconnect();
      observer = undefined;
    }
  };
}
