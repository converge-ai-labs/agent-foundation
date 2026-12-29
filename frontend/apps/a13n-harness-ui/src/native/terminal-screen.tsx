import { canConnect, pageLifecycle, usePageState } from "../page-lifecycle";
import { useAppearance } from "../appearance/react";
import {
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import { SearchAddon } from "@xterm/addon-search";
import { WebLinksAddon } from "@xterm/addon-web-links";
import { ComposerDrafts } from "../conversations/composer";
import type { Schema } from "../transport/client";
import { terminalFileLinks } from "./terminal-links";
import { Input } from "a13n-ui";
import { BUILTIN_THEMES, themeText } from "a13n-ui/themes";
import { ReturnToChat } from "./capture";
import { Terminal, type ITheme } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import {
  MagnifyingGlass,
  Copy,
  ClipboardText,
  ChatText,
  Plug,
  Plugs,
  Hand,
  HandPalm,
  CircleNotch,
  ArrowUp,
  ArrowDown,
  X,
  ArrowBendUpLeft,
  Check,
  Info,
  WarningCircle,
  Moon,
  Sun,
} from "@phosphor-icons/react";
import { TerminalAction } from "./terminal-action";
import { terminalShortcut, terminalShortcutLabels } from "./terminal-shortcuts";
import { useTransport } from "../transport/context";
import { useTranslation } from "../i18n";
import { TerminalConnection, type TerminalState } from "./terminal-connection";
import "@xterm/xterm/css/xterm.css";
import styles from "./terminal.module.css";
import { copyText, readText, openExternal } from "../platform";

const defaultSearchDecorations = {
  matchOverviewRuler: "#a16207",
  activeMatchColorOverviewRuler: "#2563eb",
  matchBackground: "#854d0e",
  activeMatchBackground: "#1d4ed8",
};

const darkTerminalTheme: ITheme = {
  background: "#141416",
  foreground: "#e4e4e7",
  cursor: "#e4e4e7",
  cursorAccent: "#141416",
  selectionBackground: "#3f3f4680",
};

const lightTerminalTheme: ITheme = {
  background: "#fefefe",
  foreground: "#27272a",
  cursor: "#27272a",
  cursorAccent: "#fefefe",
  selectionBackground: "#a1a1aa60",
};

const ansiThemeKeys = [
  "black",
  "red",
  "green",
  "yellow",
  "blue",
  "magenta",
  "cyan",
  "white",
  "brightBlack",
  "brightRed",
  "brightGreen",
  "brightYellow",
  "brightBlue",
  "brightMagenta",
  "brightCyan",
  "brightWhite",
] as const;

function cssToken(
  styles: CSSStyleDeclaration,
  ...names: string[]
): string | undefined {
  for (const name of names) {
    const value = styles.getPropertyValue(name).trim();
    if (value) return value;
  }
  return undefined;
}

function resolveTerminalTheme(
  dark: boolean,
  host: HTMLElement | null = null,
): ITheme {
  const base = dark ? darkTerminalTheme : lightTerminalTheme;
  const computed = getComputedStyle(host ?? document.documentElement);
  const mode = dark ? "dark" : "light";
  const background =
    cssToken(
      computed,
      "--harness-terminal-bg",
      `--harness-terminal-${mode}-bg`,
    ) ?? base.background;
  const foreground =
    cssToken(
      computed,
      "--harness-terminal-fg",
      `--harness-terminal-${mode}-fg`,
    ) ?? base.foreground;
  const cursor =
    cssToken(
      computed,
      "--harness-terminal-cursor",
      `--harness-terminal-${mode}-cursor`,
    ) ?? base.cursor;
  const cursorAccent =
    cssToken(computed, "--harness-terminal-cursor-accent") ?? background;
  const selectionBackground =
    cssToken(
      computed,
      "--harness-terminal-selection",
      `--harness-terminal-${mode}-selection`,
    ) ?? base.selectionBackground;
  const theme: ITheme = {
    background,
    foreground,
    cursor,
    cursorAccent,
    selectionBackground,
  };
  ansiThemeKeys.forEach((key, index) => {
    const color = cssToken(computed, `--harness-terminal-ansi-${index}`);
    if (color) theme[key] = color;
  });
  return theme;
}

function resolveSearchOptions(host: HTMLElement | null = null) {
  const computed = getComputedStyle(host ?? document.documentElement);
  return {
    decorations: {
      matchOverviewRuler:
        cssToken(computed, "--harness-terminal-match-ruler") ??
        defaultSearchDecorations.matchOverviewRuler,
      activeMatchColorOverviewRuler:
        cssToken(computed, "--harness-terminal-match-active-ruler") ??
        defaultSearchDecorations.activeMatchColorOverviewRuler,
      matchBackground:
        cssToken(computed, "--harness-terminal-match") ??
        defaultSearchDecorations.matchBackground,
      activeMatchBackground:
        cssToken(computed, "--harness-terminal-match-active") ??
        defaultSearchDecorations.activeMatchBackground,
    },
  };
}

type Feedback = {
  id: number;
  kind: "copied" | "attached" | "warning";
  message: string;
};

function TerminalNotice({
  kind,
  message,
  children,
  dismiss,
  restoreFocus,
  noticeId,
}: {
  kind: Feedback["kind"] | "connection";
  message: string;
  children?: ReactNode;
  dismiss: () => void;
  restoreFocus: () => void;
  noticeId: number;
}) {
  const { t } = useTranslation();
  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  const duration = kind === "copied" ? 2200 : kind === "attached" ? 4500 : 0;
  const remaining = useRef(duration);
  const dismissRef = useRef(dismiss);
  dismissRef.current = dismiss;
  useEffect(() => {
    remaining.current = duration;
  }, [noticeId, duration]);
  const paused = hovered || focused;
  useEffect(() => {
    if (!duration || paused) return;
    const started = performance.now();
    const timer = setTimeout(() => dismissRef.current(), remaining.current);
    return () => {
      clearTimeout(timer);
      remaining.current = Math.max(
        0,
        remaining.current - (performance.now() - started),
      );
    };
  }, [noticeId, duration, paused]);
  const Icon =
    kind === "warning" ? WarningCircle : kind === "connection" ? Info : Check;
  return (
    <div
      className={styles.notice}
      data-kind={kind}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      onFocus={() => setFocused(true)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget))
          setFocused(false);
      }}
    >
      <Icon size={16} className={styles.noticeIcon} aria-hidden="true" />
      <p className={styles.noticeMessage} role="status">
        {message}
      </p>
      {children}
      <TerminalAction
        label={t("Dismiss notice")}
        onClick={(event) => {
          const hadFocus = event.currentTarget === document.activeElement;
          dismiss();
          if (hadFocus) restoreFocus();
        }}
      >
        <X />
      </TerminalAction>
    </div>
  );
}

export default function TerminalScreen({
  id,
  visible,
  claimCreated,
  unauthorized,
  threadId,
  openFile,
}: {
  id: string;
  visible: boolean;
  claimCreated?: () => boolean;
  unauthorized: () => void;
  threadId?: string;
  openFile?: (path: string, line?: number) => void;
}) {
  const { t, i18n } = useTranslation();
  const language = i18n.resolvedLanguage ?? "en";
  const transport = useTransport();
  const { appearance, terminalDark, terminalSkin, store } = useAppearance();
  const terminalEntry = terminalSkin
    ? BUILTIN_THEMES.find((item) => item.ref === terminalSkin)
    : undefined;
  const terminalThemeLabel = terminalEntry
    ? themeText(terminalEntry.label, language)
    : terminalDark
      ? t("Dark")
      : t("Light");
  const fontSize = useRef(appearance.sizes.terminal);
  fontSize.current = appearance.sizes.terminal;
  const isTerminalDark = useRef(terminalDark);
  isTerminalDark.current = terminalDark;
  const scheduleResize = useRef<(() => void) | null>(null);
  const shortcuts = terminalShortcutLabels();
  const page = usePageState();
  const shown = useRef(visible);
  shown.current = visible;
  const queries = useQueryClient();
  const drafts = useContext(ComposerDrafts);
  const returnToChat = useContext(ReturnToChat);
  const searchInput = useRef<HTMLInputElement>(null);
  const opener = useRef(openFile);
  opener.current = openFile;
  const resumeOnShow = useRef(false);
  const search = useRef<SearchAddon | null>(null);
  const [finding, setFinding] = useState(false);
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<{
    index: number;
    count: number;
  } | null>(null);
  const [selection, setSelection] = useState("");
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const [checked, setChecked] = useState<"copied" | "attached" | null>(null);
  const feedbackId = useRef(0);
  const clipboardScope = useRef(0);
  const [unavailable, setUnavailable] = useState(false);
  const [showRecoverableNotice, setShowRecoverableNotice] = useState(false);
  const claim = useRef(claimCreated);
  claim.current = claimCreated;
  const element = useRef<HTMLDivElement>(null);
  const connection = useRef<TerminalConnection | null>(null);
  const terminal = useRef<Terminal | null>(null);
  const [state, setState] = useState<TerminalState>({
    connection: "Connecting",
    frame: null,
    pendingControl: false,
    message: "",
    noticeId: 0,
    noticeKind: null,
  });
  useEffect(() => {
    const host = element.current!;
    const term = new Terminal({
      // Search decorations use xterm's proposed decoration API.
      allowProposedApi: true,
      cursorBlink: true,
      fontSize: fontSize.current,
      fontFamily:
        cssToken(getComputedStyle(document.documentElement), "--a13n-mono") ??
        "ui-monospace, SFMono-Regular, Menlo, monospace",
      scrollback: 2000,
      disableStdin: true,
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    const finder = new SearchAddon();
    term.loadAddon(finder);
    search.current = finder;
    term.loadAddon(
      new WebLinksAddon((_event, uri) => {
        if (/^https?:\/\//i.test(uri)) openExternal(uri);
      }),
    );
    term.open(host);
    const linkProvider = term.registerLinkProvider({
      provideLinks: (y, callback) => {
        const row = term.buffer.active.getLine(y - 1);
        if (!row || !opener.current) {
          callback(undefined);
          return;
        }
        const text = row.translateToString(true);
        // Wide characters and wrapped lines require cell-aware mapping. Do not
        // mis-link an approximate location; leave those paths selectable instead.
        if (row.isWrapped || /[^\x20-\x7e]/.test(text)) {
          callback(undefined);
          return;
        }
        callback(
          terminalFileLinks(text).map((link) => ({
            range: {
              start: { x: link.start + 1, y },
              end: { x: link.start + link.text.length, y },
            },
            text: link.text,
            activate: () => opener.current?.(link.path, link.line),
          })),
        );
      },
    });
    const selected = term.onSelectionChange(() =>
      setSelection(term.getSelection()),
    );
    const searchResults = finder.onDidChangeResults(
      ({ resultIndex, resultCount }) =>
        setMatches({ index: resultIndex, count: resultCount }),
    );

    terminal.current = term;
    term.options.theme = resolveTerminalTheme(isTerminalDark.current, host);
    let animation = 0;
    const resize = () => {
      cancelAnimationFrame(animation);
      animation = requestAnimationFrame(() => {
        if (!host.clientWidth || !host.clientHeight) return;
        if (session.controls) {
          const dimensions = fit.proposeDimensions();
          if (dimensions) {
            const cols = Math.min(1000, Math.max(2, dimensions.cols));
            const rows = Math.min(1000, Math.max(1, dimensions.rows));
            term.resize(cols, rows);
            session.resize(rows, cols);
          }
        } else if (session.state.frame) {
          const view = session.state.frame.terminal;
          term.resize(view.columns ?? 80, view.rows ?? 24);
        }
      });
    };
    scheduleResize.current = resize;
    let lastLayout = "";
    let controlled = false;
    let lastState = "";
    const session = new TerminalConnection(
      id,
      {
        write: (text, done) => {
          const wrapSync =
            text.includes("\x1b[") &&
            !text.includes("\x1b[?2026") &&
            /\x1b\[(?:\d*;?\d*[JKH]|\?25l)/.test(text);
          term.write(wrapSync ? `\x1b[?2026h${text}\x1b[?2026l` : text, done);
        },
        reset: () => term.reset(),
      },
      (next) => {
        setState(next);
        if (next.frame && next.frame.terminal.state !== lastState) {
          lastState = next.frame.terminal.state;
          const view = next.frame.terminal;
          queries.setQueryData<Schema<"TerminalView">[]>(
            ["native", "terminals"],
            (items) =>
              items?.map((item) => (item.terminal_id === id ? view : item)),
          );
        }
        term.options.disableStdin = !session.controls;
        if (
          shown.current &&
          session.controls &&
          !controlled &&
          !searchInput.current
        )
          term.focus();
        controlled = session.controls;
        // A confirmed control/size change, not output volume, drives fitting.
        const layout = `${session.controls}:${next.frame?.terminal.rows}:${next.frame?.terminal.columns}`;
        if (layout !== lastLayout) {
          lastLayout = layout;
          resize();
        }
      },
      unauthorized,
      () => {
        setUnavailable(true);
        void queries.invalidateQueries({ queryKey: ["native", "terminals"] });
      },
    );
    connection.current = session;
    const data = term.onData((text) => session.input(text));
    const binary = term.onBinary(() =>
      showFeedback(
        "warning",
        "This terminal accepts UTF-8 input. Older binary mouse input isn't supported.",
      ),
    );
    const observer = new ResizeObserver(resize);
    observer.observe(host);
    if (visible && canConnect())
      session.connect(
        window.location.origin,
        transport.key,
        () => claim.current?.() ?? false,
      );
    else resumeOnShow.current = true;
    const unsubscribe = pageLifecycle.subscribe(() => {
      if (
        !canConnect() &&
        (session.state.connection !== "Detached" || session.recoverable)
      ) {
        resumeOnShow.current = true;
        session.parkPage();
      }
    });
    return () => {
      unsubscribe();
      session.dispose();
      connection.current = null;
      terminal.current = null;
      scheduleResize.current = null;
      observer.disconnect();
      cancelAnimationFrame(animation);
      data.dispose();
      binary.dispose();
      selected.dispose();
      searchResults.dispose();
      linkProvider.dispose();
      search.current = null;
      term.dispose();
    };
  }, [id, transport, unauthorized]);
  useEffect(() => {
    const syncTheme = () => {
      if (!terminal.current) return;
      terminal.current.options.theme = resolveTerminalTheme(
        isTerminalDark.current,
        element.current,
      );
      const mono = cssToken(
        getComputedStyle(element.current ?? document.documentElement),
        "--a13n-mono",
      );
      if (mono && terminal.current.options.fontFamily !== mono) {
        terminal.current.options.fontFamily = mono;
        scheduleResize.current?.();
      }
    };
    syncTheme();
    const observer = new MutationObserver(syncTheme);
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class", "data-skin"],
    });
    return () => observer.disconnect();
  }, [terminalDark, terminalSkin]);
  useEffect(() => {
    if (terminal.current)
      terminal.current.options.fontSize = appearance.sizes.terminal;
    scheduleResize.current?.();
  }, [appearance.sizes.terminal, visible]);
  useEffect(() => {
    const session = connection.current;
    if (!session || !canConnect() || unavailable) return;
    if (!visible) {
      if (session.state.connection !== "Detached") {
        resumeOnShow.current = true;
        session.suspend();
      } else if (session.recoverable) {
        resumeOnShow.current = true;
      }
      return;
    }
    if (session.draining || session.state.connection !== "Detached") return;
    if (resumeOnShow.current) {
      resumeOnShow.current = false;
      session.connect(window.location.origin, transport.key);
      return;
    }
    if (!session.recoverable) return;
    const delay = Math.min(
      5000,
      250 * 2 ** Math.max(0, session.reconnectAttempts - 1),
    );
    const reconnect = () => {
      if (
        shown.current &&
        canConnect() &&
        connection.current === session &&
        session.state.connection === "Detached" &&
        session.recoverable &&
        !session.draining
      ) {
        session.connect(window.location.origin, transport.key);
      }
    };
    const timer = setTimeout(reconnect, delay);
    const onResume = () => {
      if (!canConnect()) return;
      clearTimeout(timer);
      reconnect();
    };
    const offRecovery = transport.connectivity?.onRecovery(onResume);
    window.addEventListener("focus", onResume);
    const unobserve = pageLifecycle.subscribe(() => {
      clearTimeout(timer);
      if (canConnect()) reconnect();
    });
    return () => {
      clearTimeout(timer);
      window.removeEventListener("focus", onResume);
      offRecovery?.();
      unobserve();
    };
  }, [visible, page.generation, state, transport, unavailable]);
  useEffect(() => {
    if (visible && !searchInput.current) terminal.current?.focus();
  }, [visible]);
  useLayoutEffect(() => {
    setFeedback((value) => (value?.kind === "warning" ? value : null));
    setChecked(null);
    return () => {
      clipboardScope.current += 1;
    };
  }, [threadId, visible, id, transport]);
  useEffect(() => {
    if (!feedback || feedback.kind === "warning") {
      setChecked(null);
      return;
    }
    setChecked(feedback.kind);
    const timer = setTimeout(
      () => setChecked(null),
      feedback.kind === "copied" ? 1800 : 1600,
    );
    return () => clearTimeout(timer);
  }, [feedback]);
  useLayoutEffect(() => {
    if (finding && visible) {
      searchInput.current?.focus();
      searchInput.current?.select();
    }
  }, [finding, visible]);
  useEffect(() => {
    if (!finding) {
      search.current?.clearDecorations();
      setMatches(null);
      return;
    }
    if (!query) {
      search.current?.clearDecorations();
      setMatches(null);
      return;
    }
    search.current?.findNext(query, {
      incremental: true,
      ...resolveSearchOptions(element.current),
    });
  }, [finding, query, terminalDark, terminalSkin]);
  function showFeedback(kind: Feedback["kind"], message: string) {
    if (!shown.current) return;
    setFeedback({ id: ++feedbackId.current, kind, message });
  }
  const addSelection = () => {
    const draft = threadId ? drafts.get(threadId) : undefined;
    if (!draft?.synchronized || draft.replacement) {
      showFeedback("warning", "Reconnect the chat's shared input first.");
      return;
    }
    const text = draft.doc.getText("text");
    const fence = "`".repeat(
      Math.max(
        3,
        ...[...selection.matchAll(/`+/g)].map((match) => match[0].length + 1),
      ),
    );
    const excerpt = `\n\nSelected output from Server terminal ${id} (not a complete log):\n${fence}text\n${selection}\n${fence}\n`;
    if (text.length + excerpt.length > 256 * 1024 || excerpt.includes("\0")) {
      showFeedback(
        "warning",
        "Selection is too large or contains NUL characters. Select less output. Nothing was attached.",
      );
      return;
    }
    draft.undo.stopCapturing();
    text.insert(text.length, excerpt);
    draft.undo.stopCapturing();
    showFeedback(
      "attached",
      "Added to this chat's input. Review before sending.",
    );
  };
  const copySelection = async () => {
    const text = terminal.current?.getSelection();
    if (!text) return;
    const scope = clipboardScope.current;
    try {
      await copyText(text);
      if (scope === clipboardScope.current)
        showFeedback("copied", "Selection copied.");
    } catch {
      if (scope === clipboardScope.current)
        showFeedback(
          "warning",
          "Copy unavailable. Use your browser's copy action.",
        );
    }
  };
  const pasteClipboard = async () => {
    const session = connection.current;
    const term = terminal.current;
    if (!session?.controls || !term) return;
    const scope = clipboardScope.current;
    const epoch = session.state.frame?.terminal.control_epoch;
    const stillControls = () =>
      scope === clipboardScope.current &&
      shown.current &&
      connection.current === session &&
      session.controls &&
      session.state.frame?.terminal.control_epoch === epoch;
    try {
      const text = await readText();
      // Clipboard permission can resolve after a detach or control transfer.
      if (!stillControls()) return;
      term.paste(text);
      term.focus();
    } catch {
      if (stillControls())
        showFeedback(
          "warning",
          "Paste unavailable. Use your browser's paste action.",
        );
    }
  };
  const openSearch = () => {
    setFinding(true);
    searchInput.current?.focus();
    searchInput.current?.select();
  };
  const closeSearch = () => {
    setFinding(false);
    terminal.current?.focus();
  };
  const session = connection.current;
  const view = state.frame?.terminal;
  const suspended = !visible || resumeOnShow.current || !canConnect();
  const deferNotice =
    !suspended && state.noticeKind === "connection" && !!session?.recoverable;
  useEffect(() => {
    if (!deferNotice) {
      setShowRecoverableNotice(false);
      return;
    }
    const timer = setTimeout(() => setShowRecoverableNotice(true), 700);
    return () => clearTimeout(timer);
  }, [deferNotice]);
  const showNotice =
    !suspended &&
    !unavailable &&
    !!state.noticeKind &&
    (!deferNotice || showRecoverableNotice);
  const canReconnect =
    !suspended && !unavailable && state.connection === "Detached";
  const noticeReconnect =
    canReconnect && showNotice && state.noticeKind === "connection";
  const reconnect = () =>
    session?.connect(window.location.origin, transport.key);
  const restoreNoticeFocus = () => {
    if (finding) searchInput.current?.focus();
    else terminal.current?.focus();
  };
  const showControlLabel =
    state.connection === "Live" &&
    view?.state === "running" &&
    !session?.controls &&
    !state.pendingControl;
  const controlLabel = state.pendingControl
    ? t("Confirming…")
    : session?.controls
      ? t("Release control")
      : view?.controller
        ? t("Take over input")
        : t("Take control");
  const statusTone =
    state.connection === "Detached"
      ? "disconnected"
      : state.connection === "Connecting" || state.pendingControl
        ? "pending"
        : session?.controls
          ? "active"
          : "viewer";
  return (
    <div
      className={styles.screen}
      onKeyDownCapture={(event) => {
        if (!visible || event.defaultPrevented) return;
        const action = terminalShortcut(event.nativeEvent);
        if (action === "find") {
          event.preventDefault();
          event.stopPropagation();
          openSearch();
        } else if (
          element.current?.contains(event.target as Node) &&
          (action === "copy" || action === "paste")
        ) {
          event.preventDefault();
          event.stopPropagation();
          if (!event.repeat)
            void (action === "copy" ? copySelection() : pasteClipboard());
        }
      }}
    >
      <div className={styles.controlBar}>
        <div className={styles.connectionStatus}>
          <span
            className={styles.statusDot}
            data-tone={statusTone}
            aria-hidden="true"
          />
          <span role="status">
            {unavailable
              ? t("Closed")
              : state.connection === "Connecting"
                ? t("Connecting…")
                : state.connection === "Detached"
                  ? t("Disconnected")
                  : state.pendingControl
                    ? t("Confirming control…")
                    : session?.controls
                      ? t("You have control")
                      : t("Viewing only")}
          </span>
          {view &&
            (view.state === "exited" || view.participants.length > 1) && (
              <small
                title={t(
                  "Session {{id}} - {{columns}} × {{rows}} - control epoch {{epoch}}",
                  {
                    id,
                    columns: view.columns,
                    rows: view.rows,
                    epoch: view.control_epoch,
                  },
                )}
              >
                {view.state === "exited"
                  ? t("{{count}} connected - Exited ({{code}})", {
                      count: view.participants.length,
                      code: view.exit_code ?? t("unknown"),
                    })
                  : t("{{count}} connected", {
                      count: view.participants.length,
                    })}
              </small>
            )}
        </div>
        <div className={styles.actions}>
          <TerminalAction
            label={t("Find in output")}
            shortcut={shortcuts.find}
            aria-pressed={finding}
            onClick={openSearch}
          >
            <MagnifyingGlass />
          </TerminalAction>
          <TerminalAction
            label={t("Copy selection")}
            shortcut={shortcuts.copy}
            disabled={!selection}
            onClick={() => void copySelection()}
          >
            {checked === "copied" ? <Check /> : <Copy />}
          </TerminalAction>
          <TerminalAction
            label={t("Paste")}
            shortcut={shortcuts.paste}
            disabled={!session?.controls}
            onClick={() => void pasteClipboard()}
          >
            <ClipboardText />
          </TerminalAction>
          <TerminalAction
            label={t("Attach selection")}
            disabled={!selection || !threadId}
            onClick={addSelection}
          >
            {checked === "attached" ? <Check /> : <ChatText />}
          </TerminalAction>
          <TerminalAction
            label={t("Terminal theme")}
            description={terminalThemeLabel}
            onClick={() =>
              store.setTerminalTheme(terminalDark ? "core:light" : "core:dark")
            }
          >
            {terminalDark ? <Moon /> : <Sun />}
          </TerminalAction>
          <span className={styles.divider} aria-hidden="true" />
          <TerminalAction
            label={controlLabel}
            size={showControlLabel ? "sm" : "icon-sm"}
            className={showControlLabel ? styles.takeControl : undefined}
            aria-pressed={!!session?.controls}
            disabled={
              state.connection !== "Live" ||
              state.pendingControl ||
              view?.state !== "running"
            }
            onClick={() => {
              session?.control(!!session.controls);
              terminal.current?.focus();
            }}
          >
            {state.pendingControl ? (
              <CircleNotch />
            ) : session?.controls ? (
              <HandPalm />
            ) : (
              <Hand />
            )}
            {showControlLabel && <span>{controlLabel}</span>}
          </TerminalAction>
          <span className={styles.connectionAction}>
            {canReconnect && !noticeReconnect && (
              <TerminalAction
                label={t("Reconnect")}
                disabled={session?.draining}
                onClick={reconnect}
              >
                <Plug />
              </TerminalAction>
            )}
            {!unavailable && state.connection !== "Detached" && (
              <TerminalAction
                label={t("Disconnect")}
                onClick={() => {
                  resumeOnShow.current = false;
                  session?.detach();
                }}
              >
                <Plugs />
              </TerminalAction>
            )}
          </span>
        </div>
      </div>
      <div
        className={styles.viewport}
        data-terminal-theme={terminalDark ? "dark" : "light"}
        data-terminal-skin={terminalSkin ?? undefined}
      >
        <div
          ref={element}
          className={styles.emulator}
          aria-label={t("Native terminal output and input")}
        />
        <div className={styles.overlayStack}>
          {showNotice && state.noticeKind && (
            <TerminalNotice
              kind={state.noticeKind}
              noticeId={state.noticeId}
              message={[state.serverMessage, t(state.message)]
                .filter(Boolean)
                .join(" ")}
              dismiss={() => session?.clearMessage()}
              restoreFocus={restoreNoticeFocus}
            >
              {noticeReconnect && (
                <TerminalAction
                  size="sm"
                  label={t("Reconnect")}
                  disabled={session?.draining}
                  onClick={reconnect}
                >
                  <Plug /> {t("Reconnect")}
                </TerminalAction>
              )}
            </TerminalNotice>
          )}
          {feedback && visible && (
            <TerminalNotice
              kind={feedback.kind}
              noticeId={feedback.id}
              message={t(feedback.message)}
              dismiss={() => setFeedback(null)}
              restoreFocus={restoreNoticeFocus}
            >
              {feedback.kind === "attached" && (
                <TerminalAction
                  size="sm"
                  label={t("Return to chat")}
                  onClick={returnToChat}
                >
                  <ArrowBendUpLeft /> {t("Return to chat")}
                </TerminalAction>
              )}
            </TerminalNotice>
          )}
          {finding && (
            <div
              className={styles.search}
              onKeyDown={(event) => {
                if (event.key === "Escape") {
                  event.preventDefault();
                  event.stopPropagation();
                  closeSearch();
                }
              }}
            >
              <Input
                ref={searchInput}
                size="sm"
                aria-label={t("Find in terminal output")}
                placeholder={t("Find in terminal output")}
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (
                    event.key !== "Enter" ||
                    event.nativeEvent.isComposing ||
                    !query
                  )
                    return;
                  event.preventDefault();
                  const options = resolveSearchOptions(element.current);
                  if (event.shiftKey)
                    search.current?.findPrevious(query, options);
                  else search.current?.findNext(query, options);
                }}
              />
              <small role="status">
                {matches &&
                  (matches.index < 0 && matches.count
                    ? t("{{count}}+ matches", { count: matches.count })
                    : `${matches.index + 1} / ${matches.count}`)}
              </small>
              <TerminalAction
                label={t("Previous match")}
                shortcut="Shift+Enter"
                disabled={!query || matches?.count === 0}
                onClick={() =>
                  search.current?.findPrevious(
                    query,
                    resolveSearchOptions(element.current),
                  )
                }
              >
                <ArrowUp />
              </TerminalAction>
              <TerminalAction
                label={t("Next match")}
                shortcut="Enter"
                disabled={!query || matches?.count === 0}
                onClick={() =>
                  search.current?.findNext(
                    query,
                    resolveSearchOptions(element.current),
                  )
                }
              >
                <ArrowDown />
              </TerminalAction>
              <TerminalAction
                label={t("Close search")}
                shortcut="Escape"
                onClick={closeSearch}
              >
                <X />
              </TerminalAction>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
