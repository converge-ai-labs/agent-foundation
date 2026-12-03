import { ArrowsClockwise, Monitor } from "@phosphor-icons/react";
import { useEffect, useRef, useState } from "react";
import { Button } from "../components/button";
import {
  Popover,
  PopoverPopup,
  PopoverTitle,
  PopoverTrigger,
} from "../components/popover";

export type DisplaySize = { width: number; height: number };
export type ResizeMode = "desktop" | "viewport";
export type DisplayScale = "fit" | "50" | "75" | "100" | "125" | "150" | "200";
type ResizeOutcome = {
  status: "ok" | "clamped" | "cannot_fit" | "unsupported";
  actual?: DisplaySize | null;
};

export const displayScales: readonly DisplayScale[] = [
  "fit",
  "50",
  "75",
  "100",
  "125",
  "150",
  "200",
];
const presets = [
  { label: "Desktop", width: 1280, height: 800 },
  { label: "Desktop HD", width: 1920, height: 1080 },
  { label: "Tablet", width: 768, height: 1024 },
  { label: "Phone", width: 390, height: 844 },
];

export function validDisplaySize(mode: ResizeMode, size: DisplaySize) {
  return (
    Number.isInteger(size.width) &&
    Number.isInteger(size.height) &&
    size.width >= 320 &&
    size.width <= 3840 &&
    size.height >= 320 &&
    size.height <= 2160 &&
    (mode === "viewport" || (size.width % 2 === 0 && size.height % 2 === 0))
  );
}

export function panelDisplaySize(
  element: HTMLElement | null,
): DisplaySize | undefined {
  if (!element) return;
  const width = Math.min(3840, Math.floor(element.clientWidth / 2) * 2);
  const height = Math.min(2160, Math.floor(element.clientHeight / 2) * 2);
  const size = { width, height };
  if (validDisplaySize("desktop", size)) return size;
}

function dimensions(size: DisplaySize) {
  return `${size.width} × ${size.height}`;
}

export function BrowserDisplay({
  t,
  panel,
  episode,
  painted,
  desktop,
  viewport,
  canResizeDesktop,
  canResizeViewport,
  scale,
  onScale,
  onResize,
  describeError,
}: {
  t: (key: string) => string;
  panel: { current: HTMLElement | null };
  episode?: string;
  painted: boolean;
  desktop?: DisplaySize | null;
  viewport?: DisplaySize | null;
  canResizeDesktop: boolean;
  canResizeViewport: boolean;
  scale: DisplayScale;
  onScale: (scale: DisplayScale) => void;
  onResize: (mode: ResizeMode, size: DisplaySize) => Promise<ResizeOutcome>;
  describeError: (error: unknown) => string;
}) {
  const [mode, setMode] = useState<ResizeMode>("viewport");
  const [draft, setDraft] = useState({ width: "", height: "" });
  const [rotated, setRotated] = useState(false);
  const [autoEpisode, setAutoEpisode] = useState<string>();
  const [panelFits, setPanelFits] = useState(false);
  const [pending, setPending] = useState(false);
  const [outcome, setOutcome] = useState<ResizeOutcome>();
  const [error, setError] = useState<string>();
  const supported = canResizeDesktop || canResizeViewport;
  const modeSupported =
    mode === "desktop" ? canResizeDesktop : canResizeViewport;
  const active = !!episode && painted && canResizeDesktop;
  const auto = active && autoEpisode === episode;
  const latest = useRef({
    episode,
    painted,
    onResize,
    describeError,
    canResizeDesktop,
    canResizeViewport,
  });
  latest.current = {
    episode,
    painted,
    onResize,
    describeError,
    canResizeDesktop,
    canResizeViewport,
  };
  const inFlight = useRef(false);
  const attempted = useRef<DisplaySize | undefined>(undefined);
  const apply = useRef(
    async (kind: ResizeMode, next: DisplaySize, lease: string) => {
      const settings = latest.current;
      if (
        inFlight.current ||
        !settings.painted ||
        settings.episode !== lease ||
        !validDisplaySize(kind, next) ||
        !(kind === "desktop"
          ? settings.canResizeDesktop
          : settings.canResizeViewport)
      )
        return;
      inFlight.current = true;
      setPending(true);
      setError(undefined);
      setOutcome(undefined);
      try {
        const result = await settings.onResize(kind, next);
        if (latest.current.episode === lease) {
          setOutcome(result);
          if (result.status === "unsupported") setAutoEpisode(undefined);
        }
      } catch (cause) {
        if (latest.current.episode === lease) {
          setError(settings.describeError(cause));
          setAutoEpisode(undefined);
        }
      } finally {
        inFlight.current = false;
        setPending(false);
      }
    },
  );
  useEffect(() => {
    setAutoEpisode(undefined);
    setOutcome(undefined);
    setError(undefined);
    attempted.current = undefined;
  }, [episode, painted]);
  useEffect(() => {
    const element = panel.current;
    if (!active || !element || !episode) return;
    let timer: ReturnType<typeof setTimeout>;
    const schedule = () => {
      setPanelFits(!!panelDisplaySize(element));
      clearTimeout(timer);
      if (!auto) return;
      timer = setTimeout(() => {
        const next = panelDisplaySize(element);
        const previous = attempted.current;
        if (!next || inFlight.current) return;
        if (
          previous &&
          Math.abs(next.width - previous.width) < 16 &&
          Math.abs(next.height - previous.height) < 16
        )
          return;
        attempted.current = next;
        void apply.current("desktop", next, episode);
      }, 250);
    };
    const observer =
      typeof ResizeObserver === "undefined"
        ? undefined
        : new ResizeObserver(schedule);
    observer?.observe(element);
    schedule();
    return () => {
      observer?.disconnect();
      clearTimeout(timer);
    };
  }, [active, auto, episode, panel, pending]);

  const manual = (kind: ResizeMode, next: DisplaySize) => {
    setAutoEpisode(undefined);
    if (episode) void apply.current(kind, next, episode);
  };
  const custom = { width: Number(draft.width), height: Number(draft.height) };
  const modeValue = mode === "desktop" ? desktop : viewport;
  const label =
    outcome &&
    (
      {
        ok: "Size applied",
        clamped: "Limited by the native browser",
        cannot_fit: "Does not fit the available desktop",
        unsupported: "Resizing is unavailable on this Host",
      } as const
    )[outcome.status];
  const disabled = !episode || !painted || pending;
  return (
    <Popover>
      <PopoverTrigger render={<Button size="sm" variant="ghost" />}>
        <Monitor /> {t("Display")}
        {auto && <span className="text-primary">{t("Auto-fit")}</span>}
      </PopoverTrigger>
      <PopoverPopup align="end" className="w-80 max-w-[calc(100vw-2rem)]">
        <div className="flex flex-col gap-3 text-xs">
          <div className="space-y-1">
            <PopoverTitle>{t("Display")}</PopoverTitle>
            <dl className="grid grid-cols-2 gap-x-2 gap-y-0.5 text-muted-foreground tabular-nums">
              {desktop && (
                <>
                  <dt>{t("Desktop")}</dt>
                  <dd>{dimensions(desktop)} px</dd>
                </>
              )}
              {viewport && (
                <>
                  <dt>{t("Page viewport")}</dt>
                  <dd>{dimensions(viewport)} CSS px</dd>
                </>
              )}
            </dl>
          </div>
          <label className="flex items-center justify-between gap-3">
            {t("Viewer zoom")}
            <select
              className="min-w-24 rounded-md border bg-background px-2 py-1 text-foreground"
              value={scale}
              onChange={(event) => onScale(event.target.value as DisplayScale)}
            >
              {displayScales.map((choice) => (
                <option key={choice} value={choice}>
                  {choice === "fit" ? t("Fit to panel") : `${choice}%`}
                </option>
              ))}
            </select>
          </label>
          <div className="space-y-2 border-t pt-3">
            {!supported ? (
              <p className="text-muted-foreground">
                {t("Resizing is unavailable on this Host")}
              </p>
            ) : !episode ? (
              <p className="text-muted-foreground">
                {t("Take control to resize the page")}
              </p>
            ) : (
              <>
                <div className="flex items-center justify-between gap-2">
                  <label className="flex items-center gap-2">
                    {t("Resize")}
                    <select
                      className="rounded-md border bg-background px-2 py-1 text-foreground"
                      value={mode}
                      onChange={(event) => {
                        setMode(event.target.value as ResizeMode);
                        setAutoEpisode(undefined);
                      }}
                    >
                      <option value="viewport">{t("Page viewport")}</option>
                      <option value="desktop">{t("Desktop")}</option>
                    </select>
                  </label>
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    aria-label={t("Rotate presets")}
                    title={t("Rotate presets")}
                    aria-pressed={rotated}
                    onClick={() => {
                      setRotated(!rotated);
                      setAutoEpisode(undefined);
                    }}
                  >
                    <ArrowsClockwise />
                  </Button>
                </div>
                {!modeSupported && (
                  <p className="text-muted-foreground">
                    {t("This mode is unavailable on this Host")}
                  </p>
                )}
                <div className="grid grid-cols-2 gap-1.5">
                  {presets.map(({ label, width, height }) => {
                    const size = rotated
                      ? { width: height, height: width }
                      : { width, height };
                    return (
                      <Button
                        key={label}
                        size="sm"
                        variant="outline"
                        className="min-h-11 min-w-0 flex-col items-start justify-center gap-0.5 py-1.5 leading-tight"
                        disabled={
                          disabled ||
                          !modeSupported ||
                          !validDisplaySize(mode, size)
                        }
                        onClick={() => manual(mode, size)}
                      >
                        {t(label)}{" "}
                        <span className="text-muted-foreground tabular-nums">
                          {dimensions(size)}
                        </span>
                      </Button>
                    );
                  })}
                </div>
                <form
                  className="flex items-end gap-1.5"
                  onSubmit={(event) => {
                    event.preventDefault();
                    manual(mode, custom);
                  }}
                >
                  {(["width", "height"] as const).map((field) => (
                    <label className="min-w-0 flex-1 space-y-1" key={field}>
                      <span>{t(field === "width" ? "Width" : "Height")}</span>
                      <input
                        className="w-full rounded-md border bg-background px-2 py-1 text-foreground tabular-nums"
                        type="number"
                        min={320}
                        max={field === "width" ? 3840 : 2160}
                        step={mode === "desktop" ? 2 : 1}
                        placeholder={modeValue?.[field]?.toString()}
                        value={draft[field]}
                        onChange={(event) => {
                          setDraft({ ...draft, [field]: event.target.value });
                          setAutoEpisode(undefined);
                        }}
                      />
                    </label>
                  ))}
                  <Button
                    size="sm"
                    type="submit"
                    disabled={
                      disabled ||
                      !modeSupported ||
                      !validDisplaySize(mode, custom)
                    }
                  >
                    {t("Apply")}
                  </Button>
                </form>
                {canResizeDesktop && (
                  <div className="flex flex-wrap gap-1.5">
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={disabled || !panelFits}
                      onClick={() => {
                        const size = panelDisplaySize(panel.current);
                        if (size) manual("desktop", size);
                      }}
                    >
                      {t("Match panel")}
                    </Button>
                    <Button
                      size="sm"
                      variant={auto ? "default" : "outline"}
                      disabled={(!auto && disabled) || !active}
                      aria-pressed={auto}
                      onClick={() => {
                        attempted.current = undefined;
                        setAutoEpisode(auto ? undefined : episode);
                      }}
                    >
                      {t("Auto-fit")}
                    </Button>
                  </div>
                )}
              </>
            )}
            <div
              role="status"
              aria-live="polite"
              className="text-muted-foreground"
            >
              {pending
                ? t("Resizing…")
                : error ||
                  (label && (
                    <>
                      {t(label)}
                      {outcome?.actual
                        ? ` · ${dimensions(outcome.actual)}`
                        : ""}
                    </>
                  ))}
            </div>
          </div>
        </div>
      </PopoverPopup>
    </Popover>
  );
}
