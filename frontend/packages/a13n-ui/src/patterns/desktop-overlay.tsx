import { useEffect, useId, useState, type CSSProperties } from "react";

type OverlayTone = "accent" | "info" | "warning" | "success";
type ItemBase = { id: string; tone?: OverlayTone; label?: string | null };
type Position = { x: number; y: number };
export type DesktopOverlayItem = ItemBase &
  (
    | (Position & { kind: "box" | "ellipse"; width: number; height: number })
    | (Position & { kind: "point" })
    | (Position & { kind: "label"; text: string })
    | { kind: "arrow"; x1: number; y1: number; x2: number; y2: number }
  );

export type DesktopOverlaySnapshot = {
  items: readonly DesktopOverlayItem[];
  virtual_cursor?: (Position & { action: string }) | null;
  ttl_ms?: number | null;
};

const tones: Record<OverlayTone, string> = {
  accent: "var(--a13n-signal)",
  info: "var(--a13n-info)",
  warning: "var(--a13n-warning)",
  success: "var(--a13n-success)",
};

function place(x: number, y: number): CSSProperties {
  return { left: `${x / 10}%`, top: `${y / 10}%` };
}

function Label({
  x,
  y,
  text,
  color,
  cursor = false,
}: Position & { text: string; color: string; cursor?: boolean }) {
  const horizontal = x > 750 ? "calc(-100% - 8px)" : cursor ? "14px" : "0px";
  // Near the top, leave the cursor badge's row free when both marks share an anchor.
  const vertical = cursor ? "16px" : y < 70 ? "42px" : "calc(-100% - 8px)";
  return (
    <span
      className="absolute max-w-[70%] truncate rounded-md px-1.5 py-0.5 text-xs font-medium leading-4 shadow-sm"
      style={{
        ...place(x, y),
        color: "var(--a13n-text)",
        background: "var(--a13n-elevated)",
        boxShadow: `0 0 0 1px ${color}`,
        transform: `translate(${horizontal}, ${vertical})`,
      }}
    >
      {text}
    </span>
  );
}

/** Render on the frame itself, inside any letterboxing. The overlay never receives input. */
export function DesktopOverlay({
  snapshot,
}: {
  snapshot: DesktopOverlaySnapshot | null;
}) {
  const id = useId();
  const [expired, setExpired] = useState<DesktopOverlaySnapshot | null>(null);
  useEffect(() => {
    if (!snapshot || snapshot.ttl_ms == null) return;
    const timer = setTimeout(() => setExpired(snapshot), snapshot.ttl_ms);
    return () => clearTimeout(timer);
  }, [snapshot]);
  if (!snapshot || snapshot === expired) return null;
  const cursor = snapshot.virtual_cursor;
  return (
    <div
      className="pointer-events-none absolute inset-0 overflow-hidden select-none"
      aria-hidden="true"
    >
      <svg
        className="absolute inset-0 size-full"
        viewBox="0 0 1000 1000"
        preserveAspectRatio="none"
      >
        {snapshot.items.map((item, index) => {
          const stroke = tones[item.tone ?? "accent"];
          const shape = {
            stroke,
            strokeWidth: 2,
            vectorEffect: "non-scaling-stroke",
            fill: stroke,
            fillOpacity: 0.12,
          };
          if (item.kind === "box")
            return (
              <rect
                key={item.id}
                x={item.x}
                y={item.y}
                width={item.width}
                height={item.height}
                {...shape}
              />
            );
          if (item.kind === "ellipse")
            return (
              <ellipse
                key={item.id}
                cx={item.x + item.width / 2}
                cy={item.y + item.height / 2}
                rx={item.width / 2}
                ry={item.height / 2}
                {...shape}
              />
            );
          if (item.kind !== "arrow") return null;
          const marker = `${id}-${index}`;
          return (
            <g key={item.id}>
              <marker
                id={marker}
                markerWidth="7"
                markerHeight="7"
                refX="6"
                refY="3.5"
                orient="auto"
              >
                <path d="M0 0 L7 3.5 L0 7 Z" fill={stroke} />
              </marker>
              <line
                x1={item.x1}
                y1={item.y1}
                x2={item.x2}
                y2={item.y2}
                {...shape}
                markerEnd={`url(#${marker})`}
              />
            </g>
          );
        })}
      </svg>
      {snapshot.items.map((item) => {
        const color = tones[item.tone ?? "accent"];
        const x = item.kind === "arrow" ? item.x2 : item.x;
        const y = item.kind === "arrow" ? item.y2 : item.y;
        const text = item.kind === "label" ? item.text : item.label;
        return (
          <div key={item.id}>
            {item.kind === "point" && (
              <span
                className="absolute size-2 -translate-x-1/2 -translate-y-1/2 rounded-full"
                style={{ ...place(x, y), background: color }}
              />
            )}
            {text && <Label x={x} y={y} text={text} color={color} />}
          </div>
        );
      })}
      {cursor && (
        <>
          <svg
            className="absolute size-5"
            viewBox="0 0 20 20"
            style={place(cursor.x, cursor.y)}
          >
            <path
              d="M1 1v15l4-4 3 6 3-1-3-6h6Z"
              fill={tones.accent}
              stroke="white"
              strokeWidth="1.25"
            />
          </svg>
          <Label {...cursor} text={cursor.action} color={tones.accent} cursor />
        </>
      )}
    </div>
  );
}
