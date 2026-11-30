// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { createTransport, type Schema } from "../transport/client";
import { TransportContext } from "../transport/context";
import { useLiveWorkbench } from "./presence";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it.each([true, false])(
  "clears foreground exactly once, parks Presence, and resumes with fine pointer=%s",
  (fine) => {
    vi.useFakeTimers();
    let visibility: DocumentVisibilityState = "visible";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(
      () => visibility,
    );
    vi.spyOn(document, "hasFocus").mockReturnValue(true);
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: fine && query.includes("any-pointer: fine"),
    }));
    const sockets: Socket[] = [];
    class Socket {
      static OPEN = 1;
      readyState = 0;
      sent: Schema<"PresenceReport">[] = [];
      onopen?: () => void;
      onclose?: (event: { code: number }) => void;
      constructor() {
        sockets.push(this);
      }
      send(raw: string) {
        this.sent.push(JSON.parse(raw));
      }
      open() {
        this.readyState = 1;
        this.onopen?.();
      }
      close(code = 1006) {
        this.readyState = 3;
        this.onclose?.({ code });
      }
    }
    vi.stubGlobal("WebSocket", Socket);
    const queries = new QueryClient();
    const unauthorized = vi.fn();
    const transport = createTransport("fixture", unauthorized, "shared");
    const view = renderHook(
      () =>
        useLiveWorkbench(
          { display_name: "Guest", color: "#2563eb" },
          true,
          unauthorized,
        ),
      {
        wrapper: ({ children }: { children: ReactNode }) => (
          <QueryClientProvider client={queries}>
            <TransportContext value={transport}>
              <MemoryRouter>{children}</MemoryRouter>
            </TransportContext>
          </QueryClientProvider>
        ),
      },
    );
    try {
      const first = sockets[0];
      act(() => first.open());
      expect(first.sent.at(-1)).toMatchObject({
        kind: "presence",
        foreground: true,
        pointer_enabled: fine,
      });
      act(() => {
        visibility = "hidden";
        document.dispatchEvent(new Event("visibilitychange"));
        window.dispatchEvent(new Event("blur"));
      });
      expect(
        first.sent.filter((report) => report.foreground === false),
      ).toHaveLength(1);
      expect(first.readyState).toBe(1);
      act(() => vi.advanceTimersByTime(30_000));
      expect(first.readyState).toBe(3);
      expect(sockets).toHaveLength(1);
      expect(view.result.current.presenceState).toBe("Reconnecting");
      act(() => {
        visibility = "visible";
        document.dispatchEvent(new Event("visibilitychange"));
        window.dispatchEvent(new Event("pageshow"));
      });
      expect(sockets).toHaveLength(2);
      act(() => sockets[1].open());
      expect(sockets[1].sent.at(-1)).toMatchObject({
        kind: "presence",
        foreground: true,
        pointer_enabled: fine,
      });
      expect(unauthorized).not.toHaveBeenCalled();
      act(() => {
        visibility = "hidden";
        document.dispatchEvent(new Event("visibilitychange"));
        visibility = "visible";
        document.dispatchEvent(new Event("visibilitychange"));
      });
      expect(sockets).toHaveLength(2);
      act(() => sockets[1].close(4401));
      expect(unauthorized).toHaveBeenCalledOnce();
    } finally {
      view.unmount();
      transport.close();
      queries.clear();
    }
  },
);
