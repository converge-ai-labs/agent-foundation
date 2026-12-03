import type RFB from "@novnc/novnc/lib/rfb";
import { useQueryClient } from "@tanstack/react-query";
import {
  BrowserDisplay,
  Button,
  type DisplayScale,
  type DisplaySize,
  type ResizeMode,
} from "a13n-ui";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { ApiError } from "../../service-client";
import { data, type Schema } from "../../shared/api";
import { ErrorNotice } from "../../shared/feedback";

class BrowserViewerError extends Error {}

/** Credentials belong only to this mounted connection, never a query or mutation cache. */
export function BrowserViewer({
  id,
  generation,
  episode,
  controlExpiresAt,
  desktopSize,
  canResizeDesktop = false,
}: {
  id: string;
  generation: number;
  episode: number;
  controlExpiresAt: string | null;
  desktopSize?: DisplaySize | null;
  canResizeDesktop?: boolean;
}) {
  const client = useClient();
  const cache = useQueryClient();
  const { workspace } = useWorkspace();
  const { t, i18n } = useTranslation();
  const screen = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [frameSize, setFrameSize] = useState<DisplaySize>();
  const [scale, setScale] = useState<DisplayScale>("fit");
  const [pageSize, setPageSize] = useState<DisplaySize | null>();
  const [painted, setPainted] = useState(false);
  const [vnc, setVnc] = useState(false);
  const access = useRef<AbortSignal | undefined>(undefined);
  const [iframe, setIframe] = useState<string>();
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState<unknown>();
  const [deadline, setDeadline] = useState(controlExpiresAt);
  const [grantDeadline, setGrantDeadline] = useState<string>();
  const [renewing, setRenewing] = useState(false);
  const renewRef = useRef<() => void>(() => {});
  useEffect(() => {
    let active = true;
    let renewalPending = false;
    let rfb: RFB | undefined;
    let expiry: ReturnType<typeof setTimeout> | undefined;
    const abort = new AbortController();
    access.current = abort.signal;
    let frame = 0;
    let canvasObserver: MutationObserver | undefined;
    const api = client.workspace(workspace.id);
    const params = { path: { browser_id: id } };
    function disconnect() {
      cancelAnimationFrame(frame);
      canvasObserver?.disconnect();
      if (rfb) {
        rfb.viewOnly = true;
        rfb.disconnect();
        rfb = undefined;
      }
    }
    function fail(cause: unknown) {
      if (!active) return;
      active = false;
      abort.abort();
      setPainted(false);
      clearTimeout(expiry);
      disconnect();
      setIframe(undefined);
      setConnected(false);
      setError(cause);
    }
    function arm(deadline: string) {
      setGrantDeadline(deadline);
      clearTimeout(expiry);
      expiry = setTimeout(
        () =>
          fail(
            new BrowserViewerError(
              "Browser access expired. Reopen the viewer to reconnect.",
            ),
          ),
        Math.max(0, Date.parse(deadline) - Date.now()),
      );
    }
    async function readGrant() {
      const grant = data(
        await api.POST("/api/v1/browsers/{browser_id}/viewer", {
          params,
          signal: abort.signal,
        }),
      );
      if (
        grant.episode !== episode ||
        (grant.generation != null && grant.generation !== generation)
      )
        throw new BrowserViewerError(
          "Browser control changed. Reopen the viewer to reconnect.",
        );
      return grant;
    }
    async function renew() {
      if (!active || renewalPending) return;
      renewalPending = true;
      try {
        setRenewing(true);
        const browser = await api
          .POST("/api/v1/browsers/{browser_id}/renew", {
            params,
            body: { generation, episode },
            signal: abort.signal,
          })
          .then(data);
        if (!active) return;
        cache.setQueryData(["browsers", workspace.id, "detail", id], browser);
        // Only the supplier's published grant extends local input, not the requested lease.
        const grant = await readGrant();
        if (!active) return;
        setDeadline(browser.control_expires_at);
        arm(grant.expires_at);
      } catch (cause) {
        fail(cause);
      } finally {
        renewalPending = false;
        if (active) setRenewing(false);
      }
    }
    renewRef.current = () => void renew();
    void (async () => {
      try {
        const grant = await readGrant();
        if (!active) return;
        arm(grant.expires_at);
        if (grant.protocol === "vnc") {
          const { default: imported } = await import("@novnc/novnc/lib/rfb");
          const value: unknown = imported;
          const Viewer = (
            typeof value === "function"
              ? value
              : (value as { default: typeof RFB }).default
          ) as typeof RFB;
          if (!active || !screen.current) return;
          setVnc(true);
          rfb = new Viewer(screen.current, grant.url, {
            credentials: { password: grant.password ?? "" },
            shared: true,
            wsProtocols: ["binary", `a13n.browser.${grant.token}`],
          });
          const instance = rfb;
          instance.viewOnly = true;
          instance.scaleViewport = true;
          instance.addEventListener("connect", () => {
            if (active) {
              instance.viewOnly = false;
              setConnected(true);
              const reveal = () => {
                if (!active) return;
                const canvas = screen.current?.querySelector("canvas");
                if (
                  !canvas?.width ||
                  !canvas.height ||
                  canvas.getContext("2d")?.getImageData(0, 0, 1, 1).data[3] !==
                    255
                ) {
                  frame = requestAnimationFrame(reveal);
                  return;
                }
                const measure = () =>
                  setFrameSize({ width: canvas.width, height: canvas.height });
                measure();
                setPainted(true);
                canvasObserver = new MutationObserver(measure);
                canvasObserver.observe(canvas, {
                  attributes: true,
                  attributeFilter: ["width", "height"],
                });
              };
              frame = requestAnimationFrame(reveal);
            }
          });
          instance.addEventListener("disconnect", () =>
            fail(
              new BrowserViewerError(
                "Browser disconnected. Reopen the viewer to reconnect.",
              ),
            ),
          );
          instance.addEventListener("securityfailure", () =>
            fail(new BrowserViewerError("Browser connection was refused.")),
          );
        } else {
          setIframe(grant.url);
          setConnected(true);
        }
      } catch (cause) {
        fail(cause);
      }
    })();
    return () => {
      active = false;
      abort.abort();
      renewRef.current = () => {};
      clearTimeout(expiry);
      disconnect();
    };
  }, [client, cache, workspace.id, id, generation, episode]);
  const changeGeometry = async (mode: ResizeMode, size: DisplaySize) => {
    const value = await client
      .workspace(workspace.id)
      .POST("/api/v1/browsers/{browser_id}/geometry", {
        params: { path: { browser_id: id } },
        signal: access.current,
        body: { mode, size, generation, episode },
      })
      .then(data);
    cache.setQueryData<Schema["Browser"]>(
      ["browsers", workspace.id, "detail", id],
      (current) =>
        current &&
        (current.generation !== generation ||
          current.episode !== episode ||
          current.control !== "human" ||
          (current.geometry_revision ?? 0) >
            (value.browser.geometry_revision ?? 0))
          ? current
          : value.browser,
    );
    setPageSize(mode === "viewport" ? value.result.actual : undefined);
    return value.result;
  };
  const dimensions = desktopSize ?? frameSize;
  const zoom = scale === "fit" ? 1 : Number(scale) / 100;
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <ErrorNotice
        error={
          error instanceof BrowserViewerError
            ? new Error(t(error.message))
            : error
        }
      />
      {!error && !connected && (
        <p role="status" className="text-xs text-muted-foreground">
          {t("Connecting to browser…")}
        </p>
      )}
      {!error && connected && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 tabular-nums">
            {deadline && (
              <span>
                {t("Control expires: {{time}}", {
                  time: new Date(deadline).toLocaleString(
                    i18n.resolvedLanguage,
                  ),
                })}
              </span>
            )}
            {grantDeadline &&
              deadline &&
              Date.parse(grantDeadline) < Date.parse(deadline) && (
                <span>
                  {t("Viewer access expires: {{time}}", {
                    time: new Date(grantDeadline).toLocaleString(
                      i18n.resolvedLanguage,
                    ),
                  })}
                </span>
              )}
          </div>
          <div className="flex items-center gap-1.5">
            {vnc && (
              <BrowserDisplay
                t={t}
                panel={panel}
                episode={painted ? `${generation}:${episode}` : undefined}
                painted={painted}
                desktop={dimensions}
                viewport={pageSize}
                canResizeDesktop={canResizeDesktop}
                canResizeViewport={!!desktopSize}
                scale={scale}
                onScale={setScale}
                onResize={changeGeometry}
                describeError={(cause) =>
                  cause instanceof ApiError &&
                  cause.details.reason === "browser_selection_missing"
                    ? t("Open or select a page tab to resize its viewport")
                    : t("Could not resize the browser")
                }
                triggerVariant="outline"
              />
            )}
            <Button
              variant="outline"
              size="sm"
              disabled={renewing}
              onClick={() => renewRef.current()}
            >
              {t("Renew control")}
            </Button>
          </div>
        </div>
      )}
      {!error &&
        (iframe ? (
          <iframe
            title={t("Browser viewer")}
            src={iframe}
            referrerPolicy="no-referrer"
            className="aspect-[8/5] w-full rounded-lg border-0"
          />
        ) : (
          <div
            ref={panel}
            className="relative aspect-[8/5] w-full overflow-auto rounded-lg bg-black"
          >
            <div
              ref={screen}
              aria-label={t("Browser viewer")}
              className={scale === "fit" ? "absolute inset-0" : "relative"}
              style={
                scale === "fit" || !dimensions
                  ? undefined
                  : {
                      width: dimensions.width * zoom,
                      height: dimensions.height * zoom,
                    }
              }
            />
          </div>
        ))}
    </div>
  );
}
