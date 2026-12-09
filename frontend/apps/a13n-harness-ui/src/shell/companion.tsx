import {
  useEffect,
  useId,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent,
} from "react";
import { Button, Menu, MenuPopup, MenuItem, MenuSeparator } from "a13n-ui";
import {
  BellSimple,
  ChatCircle,
  SlidersHorizontal,
  Tray,
  X,
} from "@phosphor-icons/react";
import { useNavigate } from "react-router";
import { markGeometry } from "a13n-ui/brand/mark";
import {
  useHostActivity,
  type HostActivity,
} from "../app-plugins/host-activity";
import { useHostActions, useHostContext } from "../app-plugins/context";
import type { AppNotification } from "../app-plugins/contract";
import type { CompanionPosition } from "../appearance/model";
import { useAppearance } from "../appearance/react";
import { useTranslation } from "../i18n";
import styles from "./companion.module.css";

function SparkBars() {
  return markGeometry.angles.map((angle) => (
    <rect
      key={angle}
      x="-1.6"
      y="-6.2"
      width="3.2"
      height="12.4"
      rx="1.4"
      transform={`rotate(${angle})`}
    />
  ));
}

function DeskBot({
  phase,
  waiting,
}: {
  phase: HostActivity["state"] | undefined;
  waiting: boolean;
}) {
  const alert = phase === "waiting",
    busy = phase === "busy";
  return (
    <svg aria-hidden="true" viewBox="0 0 72 72" className={styles.mark}>
      <ellipse cx="36" cy="65.5" rx="18" ry="3.2" fill="var(--bot-ground)" />
      <g className={styles.chassis}>
        <line
          x1="36"
          y1="22"
          x2="36"
          y2="14.5"
          stroke="var(--bot-shell-edge)"
          strokeWidth="2.6"
          strokeLinecap="round"
        />
        <g transform="translate(36 11.5)">
          <g className={styles.spark}>
            <g
              transform="translate(.7 .7)"
              opacity=".65"
              fill="var(--spark-shadow)"
            >
              <SparkBars />
            </g>
            <g fill="var(--spark-color)">
              <SparkBars />
            </g>
            <circle r="1.4" fill="#fbfbfd" />
          </g>
        </g>
        {[8.5, 59].map((x) => (
          <rect
            key={x}
            x={x}
            y="34"
            width="4.5"
            height="12"
            rx="2.25"
            fill="var(--bot-shell-edge)"
          />
        ))}
        <rect
          x="12"
          y="21.5"
          width="48"
          height="39.5"
          rx="16.5"
          fill="var(--bot-shell)"
          stroke="var(--bot-shell-edge)"
          strokeWidth="2"
        />
        <path
          d="M15.5 52C18.5 57.5 23 59.5 36 59.5S53.5 57.5 56.5 52"
          fill="none"
          stroke="var(--bot-shell-shade)"
          strokeWidth="3"
          strokeLinecap="round"
        />
        <rect
          x="17.5"
          y="28.5"
          width="37"
          height="24.5"
          rx="10.5"
          fill="var(--bot-visor)"
          stroke="var(--bot-visor-rim)"
          strokeWidth="1.2"
        />
        <path
          d="M24 31.5H48"
          stroke="white"
          strokeOpacity=".1"
          strokeWidth="1.4"
          strokeLinecap="round"
        />
        <g className={styles.eyes}>
          {phase ? (
            (alert ? [24, 41.5] : [24.2, 41.8]).map((x) => (
              <g key={x}>
                <rect
                  x={x}
                  y={alert ? 35 : busy ? 36 : 36.5}
                  width={alert ? 6.5 : 6}
                  height={alert ? 9.5 : busy ? 8.5 : 8.2}
                  rx={alert ? 3.25 : 3}
                  fill={
                    alert
                      ? "var(--bot-waiting)"
                      : busy
                        ? "var(--bot-eye-working)"
                        : "var(--bot-eye)"
                  }
                />
                <circle
                  cx={x + 4}
                  cy={alert ? 37.3 : 38.4}
                  r={alert ? 1.5 : 1.3}
                  fill="white"
                />
              </g>
            ))
          ) : (
            <path
              d="M24 41.5Q27.5 44 31 41.5M41 41.5Q44.5 44 48 41.5"
              fill="none"
              stroke="var(--bot-muted)"
              strokeWidth="2.4"
              strokeLinecap="round"
            />
          )}
        </g>
        {busy && (
          <rect
            x="33.5"
            y="47.2"
            width="5"
            height="1.8"
            rx=".9"
            fill="var(--bot-eye-working)"
            opacity=".65"
          />
        )}
        {waiting && (
          <g transform="translate(57 20)">
            <circle
              r="8.2"
              fill="var(--bot-waiting)"
              stroke="var(--bot-shell)"
              strokeWidth="2.2"
            />
            <path
              d="M0 -3.4V.8M0 3.3V3.6"
              stroke="#181a24"
              strokeWidth="2.1"
              strokeLinecap="round"
            />
          </g>
        )}
      </g>
    </svg>
  );
}

export function CompanionBubble({
  notice,
  onPauseChange,
}: {
  notice: AppNotification;
  onPauseChange(paused: boolean): void;
}) {
  const held = useRef({ hover: false, focus: false });
  function hold(source: "hover" | "focus", active: boolean) {
    held.current[source] = active;
    onPauseChange(held.current.hover || held.current.focus);
  }
  const { t } = useTranslation();
  return (
    <section
      className={styles.bubble}
      aria-label={t("Desktop pet notification")}
      onMouseEnter={() => hold("hover", true)}
      onMouseLeave={() => hold("hover", false)}
      onFocus={() => hold("focus", true)}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) hold("focus", false);
      }}
    >
      <div className={styles.bubbleHeader}>
        <div role="status" className={styles.copy}>
          <strong>{notice.title}</strong>
          {notice.message && <p>{notice.message}</p>}
        </div>
        <Button
          size="icon"
          variant="ghost"
          className={styles.bubbleClose}
          aria-label={t("Dismiss")}
          onClick={notice.dismiss}
        >
          <X aria-hidden="true" size={14} />
        </Button>
      </div>
      <div className={styles.actions}>
        <Button size="sm" variant="outline" onClick={notice.open}>
          {t("Open")}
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

export function DefaultCompanion({ anchor }: AnchorProps) {
  const { isMobile } = useHostContext();
  return isMobile ? null : <DesktopPet anchor={anchor} />;
}

function DesktopPet({ anchor }: AnchorProps) {
  const { t } = useTranslation();
  const { store, appearance } = useAppearance();
  const activity = useHostActivity();
  const { activeThreadId } = useHostContext();
  const { navigateToThread } = useHostActions();
  const navigate = useNavigate();
  const trigger = useRef<HTMLButtonElement>(null);
  const menuId = useId();
  const [menuOpen, setMenuOpen] = useState(false);
  const [feedback, setFeedback] = useState<{
    phase: "reacting" | "hint";
    parity: "a" | "b";
  } | null>(null);
  const hopParity = useRef<"a" | "b">("a");
  const feedbackTimers = useRef<number[]>([]);
  useEffect(() => () => feedbackTimers.current.forEach(clearTimeout), []);
  function reactToClick() {
    feedbackTimers.current.forEach(clearTimeout);
    const parity = hopParity.current === "a" ? "b" : "a";
    hopParity.current = parity;
    setFeedback({ phase: "reacting", parity });
    feedbackTimers.current = [
      window.setTimeout(() => setFeedback({ phase: "hint", parity }), 420),
      window.setTimeout(() => setFeedback(null), 2200),
    ];
  }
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
  const unread = activity.unreadInboxCount ?? 0;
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
      data-reacting={
        feedback?.phase === "reacting" ? feedback.parity : undefined
      }
      style={
        {
          "--companion-x": `${pos.x}px`,
          "--companion-y": `${pos.y}px`,
          "--companion-size": `${size}px`,
        } as CSSProperties
      }
    >
      <button
        ref={trigger}
        type="button"
        aria-haspopup="menu"
        aria-expanded={menuOpen}
        aria-controls={menuOpen ? menuId : undefined}
        aria-keyshortcuts="Shift+F10 ContextMenu"
        className={styles.trigger}
        aria-label={t("Desktop pet · {{status}}", { status: detail })}
        onContextMenu={(e) => {
          e.preventDefault();
          setMenuOpen(true);
        }}
        onKeyDown={(e) => {
          if (e.key === "ContextMenu" || (e.key === "F10" && e.shiftKey)) {
            e.preventDefault();
            setMenuOpen(true);
          }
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
            setMenuOpen(false);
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
        onClick={(e) => {
          const blocked = suppressClick.current && e.detail !== 0;
          suppressClick.current = false;
          if (blocked) return;
          if (target && target !== activeThreadId) navigateToThread(target);
          else if (e.detail === 0) setMenuOpen(true);
          else reactToClick();
        }}
      >
        <DeskBot phase={phase} waiting={waiting.length > 0} />
      </button>
      <Menu open={menuOpen} onOpenChange={setMenuOpen}>
        <MenuPopup
          id={menuId}
          aria-label={t("Desktop pet")}
          anchor={trigger}
          finalFocus={trigger}
          side={isTop ? "bottom" : "top"}
          align={isLeft ? "start" : "end"}
        >
          <div className={styles.menuStatus} data-phase={phase}>
            <span>
              {detail}
              {waiting.length > 1 && (
                <small>
                  {t("Waiting chats: {{count}}", { count: waiting.length })}
                </small>
              )}
            </span>
          </div>
          <MenuSeparator />
          {target && (
            <MenuItem onClick={() => navigateToThread(target)}>
              <ChatCircle aria-hidden="true" size={16} />
              {t("Open waiting chat")}
            </MenuItem>
          )}
          {(waiting.length > 1 || unread > 0) && (
            <MenuItem onClick={() => void navigate("/inbox")}>
              <Tray aria-hidden="true" size={16} />
              {unread > 0
                ? t("Open Inbox ({{count}})", { count: unread })
                : t("Open Inbox")}
            </MenuItem>
          )}
          <MenuItem onClick={() => void navigate("/settings/notifications")}>
            <SlidersHorizontal aria-hidden="true" size={16} />
            {t("Notification settings")}
          </MenuItem>
          <MenuSeparator />
          <MenuItem
            onClick={() => {
              setMenuOpen(false);
              store.setCompanion("current");
            }}
          >
            <BellSimple aria-hidden="true" size={16} />
            {t("Keep current notifications")}
          </MenuItem>
        </MenuPopup>
      </Menu>
      {!menuOpen && (
        <span
          className={styles.hint}
          data-clicked={!!feedback || undefined}
          aria-hidden="true"
        >
          {detail}
        </span>
      )}
      <div className={styles.anchor} ref={anchor} />
    </div>
  );
}
