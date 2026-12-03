import {
  ArrowsClockwise,
  CaretDown,
  Check,
  CornersOut,
  Desktop,
  DeviceMobile,
  DeviceTablet,
  LockSimple,
  Monitor,
} from "@phosphor-icons/react";
import { useEffect, useId, useRef, useState } from "react";
import { Button } from "../components/button";
import { Input } from "../components/input";
import { Popover, PopoverPopup, PopoverTrigger } from "../components/popover";
import {
  Select,
  SelectItem,
  SelectPopup,
  SelectTrigger,
  SelectValue,
} from "../components/select";
import { Spinner } from "../components/spinner";
import { Switch } from "../components/switch";
import { cn } from "../lib/utils";
import { SegmentedControl } from "./segmented-control";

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
  { label: "Desktop", width: 1280, height: 800, icon: Desktop },
  { label: "Desktop HD", width: 1920, height: 1080, icon: Monitor },
  { label: "Tablet", width: 768, height: 1024, icon: DeviceTablet },
  { label: "Phone", width: 390, height: 844, icon: DeviceMobile },
] as const;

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

function sameSize(
  left: DisplaySize | null | undefined,
  right: DisplaySize | null | undefined,
) {
  return (
    !!left &&
    !!right &&
    left.width === right.width &&
    left.height === right.height
  );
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
  triggerVariant = "ghost",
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
  triggerVariant?: "ghost" | "outline";
}) {
  const autoFitId = useId();
  const [mode, setMode] = useState<ResizeMode>(() =>
    canResizeViewport && (viewport != null || !canResizeDesktop)
      ? "viewport"
      : "desktop",
  );
  const [draft, setDraft] = useState({ width: "", height: "" });
  const [rotated, setRotated] = useState(false);
  const [autoEpisode, setAutoEpisode] = useState<string>();
  const [panelSize, setPanelSize] = useState<DisplaySize>();
  const [pending, setPending] = useState(false);
  const [outcome, setOutcome] = useState<ResizeOutcome>();
  const [error, setError] = useState<string>();
  const supported = canResizeDesktop || canResizeViewport;
  const effectiveMode: ResizeMode =
    mode === "desktop" && !canResizeDesktop && canResizeViewport
      ? "viewport"
      : mode === "viewport" && !canResizeViewport && canResizeDesktop
        ? "desktop"
        : mode;
  const modeSupported =
    effectiveMode === "desktop" ? canResizeDesktop : canResizeViewport;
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
      const measured = panelDisplaySize(element);
      setPanelSize((current) =>
        sameSize(current, measured) ? current : measured,
      );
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
  const customValid =
    draft.width !== "" &&
    draft.height !== "" &&
    validDisplaySize(effectiveMode, custom);
  const modeValue = effectiveMode === "desktop" ? desktop : viewport;
  const triggerSize = viewport ?? desktop;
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
  const scaleLabel = scale === "fit" ? t("Fit to panel") : `${scale}%`;
  return (
    <Popover>
      <PopoverTrigger
        render={
          <Button
            size="sm"
            variant={triggerVariant}
            aria-label={t("Display")}
            tooltip={false}
            className="gap-1.5 font-normal"
          />
        }
      >
        <Monitor className="size-3.5 text-muted-foreground" />
        <span className="tabular-nums text-xs font-medium text-foreground">
          {triggerSize ? dimensions(triggerSize) : t("Display")}
        </span>
        {auto && (
          <span
            aria-hidden="true"
            className="size-1.5 shrink-0 rounded-full bg-emerald-500"
          />
        )}
        <CaretDown className="size-3 text-muted-foreground" />
      </PopoverTrigger>
      <PopoverPopup
        align="end"
        aria-label={t("Display")}
        className="w-[308px] max-w-[calc(100vw-2rem)]"
      >
        <div className="flex flex-col gap-3 text-xs">
          {(desktop || viewport) && (
            <dl className="space-y-1.5 rounded-lg bg-muted/70 px-3 py-2 tabular-nums">
              {desktop && (
                <div className="flex items-center justify-between gap-4">
                  <dt className="text-muted-foreground">{t("Desktop")}</dt>
                  <dd className="font-medium text-foreground">
                    {dimensions(desktop)}{" "}
                    <span className="font-normal text-muted-foreground">
                      px
                    </span>
                  </dd>
                </div>
              )}
              {viewport && (
                <div className="flex items-center justify-between gap-4">
                  <dt className="text-muted-foreground">
                    {t("Page viewport")}
                  </dt>
                  <dd className="font-medium text-foreground">
                    {dimensions(viewport)}{" "}
                    <span className="font-normal text-muted-foreground">
                      CSS px
                    </span>
                  </dd>
                </div>
              )}
            </dl>
          )}

          {!supported ? (
            <p className="text-muted-foreground">
              {t("Resizing is unavailable on this Host")}
            </p>
          ) : !episode ? (
            <div className="flex items-center gap-2 rounded-lg bg-muted/50 px-2.5 py-2 text-muted-foreground">
              <LockSimple className="size-3.5 shrink-0" />
              <span>{t("Take control to resize the page")}</span>
            </div>
          ) : (
            <div className="flex flex-col gap-2.5">
              <div className="flex items-center gap-1.5">
                <SegmentedControl
                  label={t("Resize")}
                  size="sm"
                  className="grid flex-1 grid-cols-2 [&_button]:text-xs"
                  value={effectiveMode}
                  onValueChange={(next) => {
                    setMode(next as ResizeMode);
                    setAutoEpisode(undefined);
                  }}
                  options={[
                    {
                      value: "viewport",
                      label: t("Page viewport"),
                      disabled: !canResizeViewport,
                    },
                    {
                      value: "desktop",
                      label: t("Desktop"),
                      disabled: !canResizeDesktop,
                    },
                  ]}
                />
                <Button
                  variant={rotated ? "secondary" : "ghost"}
                  size="icon-sm"
                  aria-label={t("Rotate presets")}
                  title={t("Rotate presets")}
                  aria-pressed={rotated}
                  onClick={() => {
                    setRotated(!rotated);
                    setAutoEpisode(undefined);
                  }}
                >
                  <ArrowsClockwise className="size-3.5" />
                </Button>
              </div>

              {!modeSupported && (
                <p className="text-muted-foreground">
                  {t("This mode is unavailable on this Host")}
                </p>
              )}

              <div className="grid grid-cols-2 gap-1.5">
                {presets.map(
                  ({ label: presetLabel, width, height, icon: Icon }) => {
                    const size = rotated
                      ? { width: height, height: width }
                      : { width, height };
                    const isActive = sameSize(modeValue, size);
                    const presetDisabled =
                      disabled ||
                      !modeSupported ||
                      !validDisplaySize(effectiveMode, size);
                    return (
                      <button
                        key={presetLabel}
                        type="button"
                        disabled={presetDisabled}
                        onClick={() => manual(effectiveMode, size)}
                        className={cn(
                          "group relative flex min-w-0 cursor-pointer flex-col gap-0.5 rounded-lg border px-2.5 py-2 text-left transition-colors outline-none focus-visible:border-ring focus-visible:ring-1 focus-visible:ring-ring/80 disabled:pointer-events-none disabled:opacity-50",
                          isActive
                            ? "border-foreground/25 bg-accent/80"
                            : "border-border bg-transparent hover:bg-accent",
                        )}
                      >
                        <span className="flex items-center justify-between gap-1.5">
                          <span className="flex min-w-0 items-center gap-1.5 font-medium text-foreground">
                            <Icon className="size-3.5 shrink-0 text-muted-foreground" />
                            <span className="truncate">{t(presetLabel)}</span>
                          </span>
                          {isActive && (
                            <Check className="size-3 shrink-0 text-foreground" />
                          )}
                        </span>{" "}
                        <span className="ps-5 text-[11px] text-muted-foreground tabular-nums">
                          {dimensions(size)}
                        </span>
                      </button>
                    );
                  },
                )}
              </div>

              <form
                className="flex items-center gap-1.5"
                onSubmit={(event) => {
                  event.preventDefault();
                  manual(effectiveMode, custom);
                }}
              >
                <div className="relative min-w-0 flex-1">
                  <span
                    aria-hidden="true"
                    className="pointer-events-none absolute start-2.5 top-1/2 z-10 -translate-y-1/2 text-[11px] font-medium text-muted-foreground"
                  >
                    W
                  </span>
                  <Input
                    size="sm"
                    type="number"
                    aria-label={t("Width")}
                    min={320}
                    max={3840}
                    step={effectiveMode === "desktop" ? 2 : 1}
                    placeholder={modeValue?.width?.toString() ?? "1280"}
                    value={draft.width}
                    className="[&_input]:ps-6.5 [&_input]:pe-2 [&_input]:text-xs [&_input]:tabular-nums"
                    onChange={(event) => {
                      setDraft({ ...draft, width: event.target.value });
                      setAutoEpisode(undefined);
                    }}
                  />
                </div>
                <span
                  aria-hidden="true"
                  className="shrink-0 select-none text-muted-foreground"
                >
                  ×
                </span>
                <div className="relative min-w-0 flex-1">
                  <span
                    aria-hidden="true"
                    className="pointer-events-none absolute start-2.5 top-1/2 z-10 -translate-y-1/2 text-[11px] font-medium text-muted-foreground"
                  >
                    H
                  </span>
                  <Input
                    size="sm"
                    type="number"
                    aria-label={t("Height")}
                    min={320}
                    max={2160}
                    step={effectiveMode === "desktop" ? 2 : 1}
                    placeholder={modeValue?.height?.toString() ?? "800"}
                    value={draft.height}
                    className="[&_input]:ps-6.5 [&_input]:pe-2 [&_input]:text-xs [&_input]:tabular-nums"
                    onChange={(event) => {
                      setDraft({ ...draft, height: event.target.value });
                      setAutoEpisode(undefined);
                    }}
                  />
                </div>
                <Button
                  size="sm"
                  variant={customValid ? "default" : "outline"}
                  type="submit"
                  className="text-xs sm:text-xs"
                  disabled={disabled || !modeSupported || !customValid}
                >
                  {t("Apply")}
                </Button>
              </form>

              {canResizeDesktop && (
                <div className="flex flex-col gap-2 pt-0.5">
                  <Button
                    size="sm"
                    variant="outline"
                    className="w-full justify-between font-normal text-xs sm:text-xs"
                    disabled={disabled || !panelSize}
                    onClick={() => {
                      const size = panelDisplaySize(panel.current);
                      if (size) manual("desktop", size);
                    }}
                  >
                    <span className="flex items-center gap-1.5 font-medium text-foreground">
                      <CornersOut className="size-3.5 text-muted-foreground" />
                      {t("Match panel")}
                    </span>{" "}
                    {panelSize && (
                      <span className="text-[11px] text-muted-foreground tabular-nums">
                        {dimensions(panelSize)}
                      </span>
                    )}
                  </Button>
                  <div className="flex items-center justify-between gap-3 px-0.5">
                    <label
                      htmlFor={autoFitId}
                      className="cursor-pointer select-none font-medium text-foreground"
                    >
                      {t("Auto-fit")}
                    </label>
                    <Switch
                      id={autoFitId}
                      checked={auto}
                      disabled={(!auto && disabled) || !active}
                      onCheckedChange={(checked) => {
                        attempted.current = undefined;
                        setAutoEpisode(checked ? episode : undefined);
                      }}
                    />
                  </div>
                </div>
              )}

              {(pending || error || label) && (
                <div
                  role="status"
                  aria-live="polite"
                  className={cn(
                    "flex items-center gap-1.5 rounded-md px-2.5 py-1.5",
                    pending
                      ? "bg-muted/70 text-muted-foreground"
                      : error
                        ? "bg-destructive/8 text-destructive-foreground"
                        : outcome?.status === "ok"
                          ? "bg-emerald-500/8 text-[var(--success-foreground)]"
                          : "bg-amber-500/10 text-[var(--warning-foreground)]",
                  )}
                >
                  {pending ? (
                    <>
                      <Spinner className="size-3 shrink-0" />
                      <span>{t("Resizing…")}</span>
                    </>
                  ) : error ? (
                    <span>{error}</span>
                  ) : (
                    label && (
                      <>
                        {outcome?.status === "ok" && (
                          <Check className="size-3.5 shrink-0" />
                        )}
                        <span className="tabular-nums">
                          {t(label)}
                          {outcome?.actual
                            ? ` · ${dimensions(outcome.actual)}`
                            : ""}
                        </span>
                      </>
                    )
                  )}
                </div>
              )}
            </div>
          )}

          <div className="flex items-center justify-between gap-3 border-t border-border pt-3">
            <span className="font-medium text-muted-foreground">
              {t("Viewer zoom")}
            </span>
            <Select
              value={scale}
              onValueChange={(next) => {
                if (next) onScale(next as DisplayScale);
              }}
            >
              <SelectTrigger
                size="sm"
                aria-label={t("Viewer zoom")}
                className="w-32 min-w-0 text-xs sm:text-xs"
              >
                <SelectValue>{scaleLabel}</SelectValue>
              </SelectTrigger>
              <SelectPopup align="end">
                {displayScales.map((choice) => (
                  <SelectItem
                    key={choice}
                    value={choice}
                    className="text-xs sm:text-xs"
                  >
                    {choice === "fit" ? t("Fit to panel") : `${choice}%`}
                  </SelectItem>
                ))}
              </SelectPopup>
            </Select>
          </div>
        </div>
      </PopoverPopup>
    </Popover>
  );
}
