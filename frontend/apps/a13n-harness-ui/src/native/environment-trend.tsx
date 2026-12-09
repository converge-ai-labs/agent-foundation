import { formatBytes } from "a13n-ui";
import { useTranslation } from "../i18n";
import { useId, useState, type PointerEvent } from "react";
import type { Schema } from "../transport/client";
import styles from "./environment-monitor.module.css";

type Point = Schema<"HistoryPoint"> & { value?: Schema<"Gauge"> | null };
type Metric = Exclude<keyof Point, "minute" | "segment">;
export type ScaleKind = "percent" | "bytes" | "count";
export type TimeRange = { start: number; end: number };

const VIEW_WIDTH = 400;
const VIEW_HEIGHT = 128;
const PLOT_TOP = 8;
const PLOT_BOTTOM = 120;
const PLOT_HEIGHT = PLOT_BOTTOM - PLOT_TOP;
const BYTE_STEPS = [
  1, 2, 4, 5, 8, 10, 16, 20, 25, 32, 50, 64, 100, 128, 200, 256, 512, 1024,
];
const COUNT_STEPS = [1, 2, 5, 10];

export const percent = (value: number | null | undefined) =>
  value == null ? "—" : `${value.toFixed(1)}%`;

export function bytes(value: number | null | undefined): string {
  return value == null ? "—" : formatBytes(value);
}

export const timeLabel = (minute: number) =>
  new Date(minute * 60000).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });

export function zoomRange(
  range: TimeRange,
  factor: number,
  latest: number,
): TimeRange {
  const width = Math.min(60, Math.max(2, (range.end - range.start) * factor));
  const end = Math.min(
    latest,
    Math.max(latest - 60 + width, (range.start + range.end + width) / 2),
  );
  return { start: end - width, end };
}

export function niceCeiling(maxPeak: number, scale: ScaleKind): number {
  if (scale === "percent") return 100;
  if (scale === "bytes") {
    if (maxPeak <= 0) return 1024;
    const target = maxPeak * 1.15;
    const unit =
      1024 ** Math.floor(Math.log(Math.max(1, target)) / Math.log(1024));
    const normalized = target / unit;
    const step =
      BYTE_STEPS.find((candidate) => candidate >= normalized) ?? 1024;
    return step * unit;
  }
  if (maxPeak <= 0) return 2;
  const target = Math.max(2, maxPeak * 1.15);
  const magnitude = 10 ** Math.floor(Math.log10(target));
  const normalized = target / magnitude;
  const step = COUNT_STEPS.find((candidate) => candidate >= normalized) ?? 10;
  return step * magnitude;
}

/** Missing minutes, missing gauges and connection generations break each line. */
export function trendSegments(history: Point[], metric: Metric): Point[][] {
  const segments: Point[][] = [];
  let current: Point[] = [];
  for (const point of history) {
    const previous = current.at(-1);
    if (!point[metric]) {
      current = [];
      continue;
    }
    if (
      !previous ||
      point.minute !== previous.minute + 1 ||
      point.segment !== previous.segment
    ) {
      current = [];
      segments.push(current);
    }
    current.push(point);
  }
  return segments;
}

/** Cubic interpolation through every observation; bounded controls prevent overshoot. */
export function smoothPath(points: { x: number; y: number }[]): string {
  if (!points.length) return "";
  const slopes = points
    .slice(1)
    .map((p, i) => (p.y - points[i]!.y) / (p.x - points[i]!.x));
  const tangents = points.map((_, i) => {
    const before = slopes[i - 1] ?? slopes[0] ?? 0;
    const after = slopes[i] ?? before;
    return before * after <= 0
      ? 0
      : Math.sign(before) * Math.min(Math.abs(before), Math.abs(after));
  });
  let path = `M${points[0]!.x},${points[0]!.y}`;
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1]!;
    const b = points[i]!;
    const dx = (b.x - a.x) / 3;
    path += ` C${a.x + dx},${a.y + tangents[i - 1]! * dx} ${b.x - dx},${b.y - tangents[i]! * dx} ${b.x},${b.y}`;
  }
  return path;
}

function areaPath(points: { x: number; y: number }[]): string {
  if (points.length < 2) return "";
  const first = points[0]!;
  const last = points[points.length - 1]!;
  return `${smoothPath(points)} L${last.x},${PLOT_BOTTOM} L${first.x},${PLOT_BOTTOM} Z`;
}

export function Trend({
  title,
  metric,
  scale = "bytes",
  history,
  format,
  range,
  cursor,
  onCursor,
  onZoom,
  wide = false,
}: {
  title: string;
  metric: Metric;
  scale?: ScaleKind;
  history: Point[];
  format: (value: number | null | undefined) => string;
  range: TimeRange;
  cursor: number | null;
  onCursor: (minute: number | null) => void;
  onZoom: (range: TimeRange) => void;
  wide?: boolean;
}) {
  const { t } = useTranslation();
  const helpId = useId();
  const gradientId = useId();
  const [drag, setDrag] = useState<TimeRange | null>(null);
  const span = Math.max(0.001, range.end - range.start);
  const visible = history.filter(
    (p) => p.minute >= range.start && p.minute <= range.end,
  );
  const segments = trendSegments(visible, metric);
  const points = segments.flat();
  const selected =
    cursor == null ? points.at(-1) : points.find((p) => p.minute === cursor);
  const peakMax = points.reduce(
    (highest, point) => Math.max(highest, point[metric]!.peak),
    0,
  );
  const maximum =
    scale === "percent"
      ? 100
      : points.length > 0
        ? niceCeiling(peakMax, scale)
        : null;

  const fractionOf = (minute: number) =>
    Math.max(0, Math.min(1, (minute - range.start) / span));
  const x = (minute: number) => fractionOf(minute) * VIEW_WIDTH;
  const y = (value: number) =>
    maximum == null
      ? PLOT_BOTTOM
      : PLOT_BOTTOM - Math.min(1, Math.max(0, value / maximum)) * PLOT_HEIGHT;

  const minuteAt = (event: PointerEvent<SVGSVGElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const ratio =
      rect.width > 0
        ? Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width))
        : 0;
    return range.start + ratio * span;
  };

  const cursorInRange =
    cursor != null && cursor >= range.start && cursor <= range.end;
  const ticks = wide ? [0, 0.25, 0.5, 0.75, 1] : [0, 0.5, 1];
  const singlePoints = segments
    .filter((segment) => segment.length === 1)
    .map((segment) => segment[0]!);
  const dragStartPct = drag
    ? fractionOf(Math.min(drag.start, drag.end)) * 100
    : 0;
  const dragEndPct = drag
    ? fractionOf(Math.max(drag.start, drag.end)) * 100
    : 0;

  return (
    <section
      className={styles.trendCard}
      aria-label={t("{{title}} history", { title })}
    >
      <div className={styles.trendHeader}>
        <div className={styles.trendTitleGroup}>
          <h3>{title}</h3>
          {cursor != null && (
            <span className={styles.cursorStamp}>
              {selected ? timeLabel(selected.minute) : timeLabel(cursor)}
            </span>
          )}
        </div>
        {points.length > 0 && (
          <div className={styles.trendReadout}>
            <span className={styles.readoutMetric}>
              <i className={styles.averageKey} aria-hidden="true" />
              <span className={styles.readoutLabel}>{t("Average")}</span>
              <strong>{format(selected?.[metric]?.average)}</strong>
            </span>
            <span className={styles.readoutMetric}>
              <i className={styles.peakKey} aria-hidden="true" />
              <span className={styles.readoutLabel}>{t("Peak")}</span>
              <strong>{format(selected?.[metric]?.peak)}</strong>
            </span>
          </div>
        )}
      </div>
      <div
        className={maximum != null ? styles.plotFrame : styles.plotFrameNoAxis}
      >
        {maximum != null && (
          <div className={styles.axis} aria-hidden="true">
            <span>{format(maximum)}</span>
            <span>{format(maximum / 2)}</span>
            <span>{format(0)}</span>
          </div>
        )}
        <div className={styles.plotArea}>
          <div className={styles.canvas}>
            <svg
              viewBox={`0 0 ${VIEW_WIDTH} ${VIEW_HEIGHT}`}
              preserveAspectRatio="none"
              role="group"
              tabIndex={0}
              aria-label={t("{{title}} interactive chart", { title })}
              aria-describedby={helpId}
              onPointerDown={(event) => {
                if (event.button !== 0) return;
                const minute = minuteAt(event);
                event.currentTarget.setPointerCapture(event.pointerId);
                setDrag({ start: minute, end: minute });
              }}
              onPointerMove={(event) => {
                const minute = minuteAt(event);
                onCursor(Math.round(minute));
                if (drag) setDrag({ ...drag, end: minute });
              }}
              onPointerUp={(event) => {
                if (drag) {
                  const end = minuteAt(event);
                  if (Math.abs(end - drag.start) >= 2)
                    onZoom({
                      start: Math.min(drag.start, end),
                      end: Math.max(drag.start, end),
                    });
                }
                setDrag(null);
              }}
              onPointerCancel={() => {
                setDrag(null);
                onCursor(null);
              }}
              onLostPointerCapture={() => setDrag(null)}
              onPointerLeave={() => {
                if (!drag) onCursor(null);
              }}
              onBlur={() => onCursor(null)}
              onKeyDown={(event) => {
                if (event.key === "Escape") {
                  setDrag(null);
                  onCursor(null);
                }
                if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
                  event.preventDefault();
                  onCursor(
                    Math.max(
                      Math.ceil(range.start),
                      Math.min(
                        Math.floor(range.end),
                        (cursor ??
                          points.at(-1)?.minute ??
                          Math.floor(range.end)) +
                          (event.key === "ArrowLeft" ? -1 : 1),
                      ),
                    ),
                  );
                }
              }}
            >
              <defs>
                <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                  <stop
                    offset="0%"
                    stopColor="var(--a13n-signal)"
                    stopOpacity="0.16"
                  />
                  <stop
                    offset="100%"
                    stopColor="var(--a13n-signal)"
                    stopOpacity="0"
                  />
                </linearGradient>
              </defs>
              <path
                d={`M0 ${PLOT_TOP}H${VIEW_WIDTH} M0 ${(PLOT_TOP + PLOT_BOTTOM) / 2}H${VIEW_WIDTH}`}
                className={styles.gridDashed}
              />
              <path
                d={`M0 ${PLOT_BOTTOM}H${VIEW_WIDTH}`}
                className={styles.gridBaseline}
              />
              {segments.map((segment, i) => {
                if (segment.length < 2) return null;
                const peakCoords = segment.map((p) => ({
                  x: x(p.minute),
                  y: y(p[metric]!.peak),
                }));
                const avgCoords = segment.map((p) => ({
                  x: x(p.minute),
                  y: y(p[metric]!.average),
                }));
                return (
                  <g key={i}>
                    <path
                      d={areaPath(avgCoords)}
                      fill={`url(#${gradientId})`}
                      className={styles.areaFill}
                    />
                    <path
                      d={smoothPath(peakCoords)}
                      className={styles.peakLine}
                    />
                    <path
                      d={smoothPath(avgCoords)}
                      className={styles.averageLine}
                    />
                  </g>
                );
              })}
            </svg>
            {drag && (
              <div
                aria-hidden="true"
                className={styles.selectionBand}
                style={{
                  left: `${dragStartPct}%`,
                  width: `${Math.max(0.5, dragEndPct - dragStartPct)}%`,
                }}
              />
            )}
            {cursorInRange && (
              <div
                aria-hidden="true"
                className={styles.crosshairLine}
                style={{ left: `${fractionOf(cursor) * 100}%` }}
              />
            )}
            {singlePoints.map((point) => (
              <span
                key={`dot-${point.minute}-${point.segment}`}
                aria-hidden="true"
                className={styles.singleDot}
                style={{
                  left: `${fractionOf(point.minute) * 100}%`,
                  top: `${(y(point[metric]!.average) / VIEW_HEIGHT) * 100}%`,
                }}
              />
            ))}
            {selected && cursorInRange && (
              <span
                aria-hidden="true"
                className={styles.markerDot}
                style={{
                  left: `${fractionOf(selected.minute) * 100}%`,
                  top: `${(y(selected[metric]!.average) / VIEW_HEIGHT) * 100}%`,
                }}
              />
            )}
            {!points.length && (
              <span className={styles.emptyPlot}>
                {t("No observations in this range")}
              </span>
            )}
          </div>
          <div className={styles.timeAxis} data-slot="time-axis">
            {ticks.map((fraction) => (
              <span key={fraction}>
                {timeLabel(range.start + fraction * span)}
              </span>
            ))}
          </div>
        </div>
      </div>
      <span id={helpId} className={styles.srOnly}>
        {t(
          "Drag to zoom, down to 2 minutes. Arrow keys move by a minute. Escape clears the selection.",
        )}
      </span>
    </section>
  );
}
