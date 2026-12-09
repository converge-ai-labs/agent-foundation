import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent,
} from "react";
import {
  Button,
  Popover,
  PopoverPopup,
  PopoverTitle,
  PopoverTrigger,
} from "a13n-ui";
import { markGeometry as mark } from "a13n-ui/brand/mark";
import { useHostActivity } from "../app-plugins/host-activity";
import { useHostActions, useHostContext } from "../app-plugins/context";
import type { AppNotification } from "../app-plugins/contract";
import type { CompanionPosition } from "../appearance/model";
import { useAppearance } from "../appearance/react";
import { useTranslation } from "../i18n";
import styles from "./companion.module.css";

function MarkBars({ inner = false }: { inner?: boolean }) {
  return mark.angles.map((angle) => (
    <rect
      key={angle}
      {...(inner ? mark.cutout : mark.bar)}
      transform={`rotate(${angle} ${mark.center} ${mark.center})`}
    />
  ));
}

function AsterMark({ waiting }: { waiting: boolean }) {
  return (
    <svg aria-hidden="true" viewBox={mark.viewBox} className={styles.mark}>
      <g className={styles.shadow} transform="translate(34 30)">
        <MarkBars />
      </g>
      <g className={styles.body}>
        <MarkBars />
      </g>
      <g className={styles.face}>
        <MarkBars inner />
      </g>
      <g className={styles.eyes}>
        {[-38, 38].map((offset) => (
          <g key={offset}>
            <ellipse cx={mark.center + offset} cy="510" rx="21" ry="29" />
            <circle
              cx={mark.center + offset + 6}
              cy="501"
              r="7.5"
              className={styles.glint}
            />
          </g>
        ))}
      </g>
      {waiting && (
        <g transform="translate(736 293)">
          <circle r="68" className={styles.badge} />
          <path
            d="M0 -28v30 M0 24v1"
            stroke="currentColor"
            strokeWidth="16"
            strokeLinecap="round"
          />
        </g>
      )}
    </svg>
  );
}

export function CompanionBubble({ notice }: { notice: AppNotification }) {
  const { t } = useTranslation();
  return (
    <section className={styles.bubble} aria-label={t("Aster notification")}>
      <div role="status" className={styles.copy}>
        <strong>{notice.title}</strong>
        <p>{notice.message}</p>
      </div>
      <div className={styles.actions}>
        <Button size="sm" variant="outline" onClick={notice.open}>
          {t("Open")}
        </Button>
        <Button size="sm" variant="ghost" onClick={notice.dismiss}>
          {t("Dismiss")}
        </Button>
      </div>
    </section>
  );
}

const size = 52;
const gap = 16;
const viewport = () => ({
  width: window.innerWidth,
  height: window.innerHeight,
});
function within(
  pos: CompanionPosition | null,
  bounds: ReturnType<typeof viewport>,
) {
  const x = bounds.width - gap - size,
    y = bounds.height - gap - size;
  return {
    x: Math.max(gap, Math.min(pos?.x ?? x, x)),
    y: Math.max(gap, Math.min(pos?.y ?? y, y)),
  };
}
type AnchorProps = { anchor(node: HTMLElement | null): void };

export function AsterCompanion({ anchor }: AnchorProps) {
  const { isMobile } = useHostContext();
  return isMobile ? null : <DesktopPet anchor={anchor} />;
}

function DesktopPet({ anchor }: AnchorProps) {
  const { t } = useTranslation();
  const { store, appearance } = useAppearance();
  const activity = useHostActivity();
  const { activeThreadId } = useHostContext();
  const { navigateToThread } = useHostActions();
  const [open, setOpen] = useState(false);
  const [bounds, setBounds] = useState(viewport);
  const [preview, setPreview] = useState<CompanionPosition | null>(null);
  const drag = useRef<{
    id: number;
    start: CompanionPosition;
    origin: CompanionPosition;
    moved: boolean;
  } | null>(null);
  const suppressClick = useRef(false);
  useEffect(() => {
    const resize = () => setBounds(viewport());
    window.addEventListener("resize", resize);
    return () => window.removeEventListener("resize", resize);
  }, []);
  const pos = within(preview ?? appearance.companionPosition, bounds);
  const phase = activity.freshness === "fresh" ? activity.state : undefined;
  const waiting = phase ? (activity.waiting_threads ?? []) : [];
  const target =
    activeThreadId && waiting.includes(activeThreadId)
      ? activeThreadId
      : waiting.length === 1
        ? waiting[0]
        : undefined;
  const status = !phase
    ? t("Activity unavailable")
    : phase === "busy"
      ? t("Working")
      : phase === "waiting"
        ? t("Waiting for input")
        : t("Idle");
  const detail =
    phase === "busy" && waiting.length
      ? `${status} · ${t("Waiting for input")}`
      : status;

  function move(e: PointerEvent) {
    const d = drag.current;
    if (!d || d.id !== e.pointerId) return null;
    const dx = e.clientX - d.start.x,
      dy = e.clientY - d.start.y;
    if (!d.moved && Math.hypot(dx, dy) < 5) return null;
    d.moved = true;
    return within({ x: d.origin.x + dx, y: d.origin.y + dy }, viewport());
  }
  const isLeft = pos.x + size / 2 < bounds.width / 2;
  const isTop = pos.y + size / 2 < bounds.height / 2;
  return (
    <div
      className={styles.pet}
      data-phase={phase ?? "unknown"}
      data-left={isLeft || undefined}
      data-top={isTop || undefined}
      data-dragging={!!preview || undefined}
      style={
        {
          "--aster-x": `${pos.x}px`,
          "--aster-y": `${pos.y}px`,
          "--aster-size": `${size}px`,
        } as CSSProperties
      }
    >
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger
          className={styles.trigger}
          aria-label={t("Aster · {{status}}", { status: detail })}
          onContextMenu={(e) => {
            e.preventDefault();
            setOpen(true);
          }}
          onPointerDown={(e) => {
            if (!e.isPrimary || e.button !== 0) return;
            suppressClick.current = false;
            const rect = e.currentTarget.getBoundingClientRect();
            drag.current = {
              id: e.pointerId,
              start: { x: e.clientX, y: e.clientY },
              origin: { x: rect.left, y: rect.top },
              moved: false,
            };
            e.currentTarget.setPointerCapture(e.pointerId);
          }}
          onPointerMove={(e) => {
            const next = move(e);
            if (next) {
              setOpen(false);
              setPreview(next);
            }
          }}
          onPointerUp={(e) => {
            if (drag.current?.id !== e.pointerId) return;
            const final = move(e);
            suppressClick.current = !!final;
            if (final) store.setCompanionPosition(final);
            drag.current = null;
            setPreview(null);
            if (e.currentTarget.hasPointerCapture?.(e.pointerId) ?? true)
              e.currentTarget.releasePointerCapture(e.pointerId);
          }}
          onLostPointerCapture={(e) => {
            if (drag.current?.id === e.pointerId) {
              drag.current = null;
              setPreview(null);
            }
          }}
          onPointerCancel={(e) => {
            if (drag.current?.id === e.pointerId) {
              drag.current = null;
              setPreview(null);
            }
          }}
          onClickCapture={(e) => {
            if (suppressClick.current && e.detail !== 0) {
              e.preventDefault();
              e.stopPropagation();
            }
            suppressClick.current = false;
          }}
        >
          <AsterMark waiting={waiting.length > 0} />
        </PopoverTrigger>
        <PopoverPopup
          side={isTop ? "bottom" : "top"}
          align={isLeft ? "start" : "end"}
          className={styles.menu}
        >
          <PopoverTitle>{t("Aster")}</PopoverTitle>
          <p>{detail}</p>
          {target ? (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setOpen(false);
                navigateToThread(target);
              }}
            >
              {t("Open waiting chat")}
            </Button>
          ) : (
            waiting.length > 1 && (
              <small>
                {t("Waiting chats: {{count}}", { count: waiting.length })}
              </small>
            )
          )}
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              store.setCompanionPosition(null);
              setOpen(false);
            }}
          >
            {t("Reset position")}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              setOpen(false);
              store.setCompanion("current");
            }}
          >
            {t("Keep current notifications")}
          </Button>
        </PopoverPopup>
      </Popover>
      {!open && (
        <span className={styles.hint} aria-hidden="true">
          {detail}
        </span>
      )}
      <div className={styles.anchor} ref={anchor} />
    </div>
  );
}
