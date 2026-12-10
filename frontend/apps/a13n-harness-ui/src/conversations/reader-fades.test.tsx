// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, render } from "@testing-library/react";
import { useRef } from "react";
import { useReaderScrollbar } from "./reader-fades";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function Probe({ enabled = true }: { enabled?: boolean }) {
  const reader = useRef<HTMLDivElement>(null);
  useReaderScrollbar(reader, enabled);
  return <div ref={reader} data-reader />;
}

it("exposes a reader's classic scrollbar width and cleans up on disable or unmount", () => {
  let notify = () => {};
  const disconnect = vi.fn();
  vi.stubGlobal(
    "ResizeObserver",
    vi.fn(function (callback: () => void) {
      notify = callback;
      return { observe: vi.fn(), disconnect };
    }),
  );

  const view = render(<Probe />);
  const element = view.container.querySelector<HTMLElement>("[data-reader]")!;
  expect(element.style.getPropertyValue("--reader-scrollbar")).toBe("0px");

  Object.defineProperty(element, "offsetWidth", { value: 366 });
  const width = (client: number) => {
    Object.defineProperty(element, "clientWidth", {
      value: client,
      configurable: true,
    });
    act(notify);
  };
  // A classic scrollbar takes its width from the text column.
  width(360);
  expect(element.style.getPropertyValue("--reader-scrollbar")).toBe("6px");
  // An overlay scrollbar takes none.
  width(366);
  expect(element.style.getPropertyValue("--reader-scrollbar")).toBe("0px");

  view.rerender(<Probe enabled={false} />);
  expect(disconnect).toHaveBeenCalledTimes(1);
  expect(element.style.getPropertyValue("--reader-scrollbar")).toBe("");

  width(360);
  view.rerender(<Probe enabled />);
  expect(element.style.getPropertyValue("--reader-scrollbar")).toBe("6px");

  view.unmount();
  expect(disconnect).toHaveBeenCalledTimes(2);
  expect(element.style.getPropertyValue("--reader-scrollbar")).toBe("");
});
