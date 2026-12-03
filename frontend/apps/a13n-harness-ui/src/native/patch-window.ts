import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type RefObject,
} from "react";

const VIRTUAL_THRESHOLD = 250;
const OVERSCAN = 24;

export function lastAtOrBefore(values: readonly number[], target: number) {
  let low = 0;
  let high = values.length;
  while (low < high) {
    const mid = (low + high) >>> 1;
    if (values[mid]! <= target) low = mid + 1;
    else high = mid;
  }
  return low - 1;
}

export function usePatchWindow(
  root: RefObject<HTMLDivElement | null>,
  body: RefObject<HTMLDivElement | null>,
  count: number,
  lineHeight: number,
) {
  const [visible, setVisible] = useState<[number, number]>([0, 0]);
  const measure = useRef<() => void>(undefined);
  useEffect(() => {
    const viewport = root.current;
    const content = body.current;
    if (!viewport || !content || !count) return;
    let frame = 0;
    const read = () => {
      const offset =
        viewport.getBoundingClientRect().top -
        content.getBoundingClientRect().top;
      const start = Math.max(
        0,
        Math.min(count, Math.floor(offset / lineHeight)),
      );
      const end = Math.max(
        start,
        Math.min(
          count,
          Math.ceil((offset + viewport.clientHeight) / lineHeight),
        ),
      );
      setVisible((prev) =>
        prev[0] === start && prev[1] === end ? prev : [start, end],
      );
    };
    const schedule = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(read);
    };
    measure.current = read;
    read();
    viewport.addEventListener("scroll", schedule, { passive: true });
    const observer =
      typeof ResizeObserver === "undefined"
        ? undefined
        : new ResizeObserver(schedule);
    observer?.observe(viewport);
    observer?.observe(content);
    return () => {
      viewport.removeEventListener("scroll", schedule);
      observer?.disconnect();
      cancelAnimationFrame(frame);
      measure.current = undefined;
    };
  }, [body, root, count, lineHeight]);
  // Earlier cards can change height without changing this body's dimensions.
  useLayoutEffect(() => {
    measure.current?.();
  });
  const [first, last] = visible;
  return {
    first,
    last,
    start: count <= VIRTUAL_THRESHOLD ? 0 : Math.max(0, first - OVERSCAN),
    end: count <= VIRTUAL_THRESHOLD ? count : Math.min(count, last + OVERSCAN),
  };
}
