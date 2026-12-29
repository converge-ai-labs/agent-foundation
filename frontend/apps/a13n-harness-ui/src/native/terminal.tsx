import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { useTranslation } from "../i18n";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, ModalFrame } from "a13n-ui";
import { Plus, ArrowClockwise, X, TerminalWindow } from "@phosphor-icons/react";
import { TerminalAction } from "./terminal-action";
import { terminalShortcut, terminalShortcutLabels } from "./terminal-shortcuts";
import { useTransport } from "../transport/context";
import { ApiError, result, type Schema } from "../transport/client";
import { ErrorNotice } from "../shell/ui";
import { useWorkbenchShortcut } from "../shell/workbench-shortcuts";
import styles from "./terminal.module.css";

type Session = Schema<"TerminalView">;
type Confirmation = {
  item: Session;
  label: string;
  error?: unknown;
  uncertain?: boolean;
};
const terminalSessionsKey = ["native", "terminals"] as const;

function sessionLabels(sessions: Session[], fallback: string) {
  const paths = sessions.map(({ cwd }) => cwd.split(/[\\/]/).filter(Boolean));
  const seen = new Map<string, number>();
  return sessions.map(({ cwd }, index) => {
    const parts = paths[index];
    let base = parts.at(-1) || cwd || fallback;
    for (let depth = 1; depth <= parts.length; depth += 1) {
      base = parts.slice(-depth).join("/");
      const collision = paths.some(
        (other, i) =>
          sessions[i].cwd !== cwd && other.slice(-depth).join("/") === base,
      );
      if (!collision) break;
      if (depth === parts.length) base = cwd;
    }
    if (!sessions.some((other, i) => i !== index && other.cwd === cwd))
      return base;
    const number = (seen.get(cwd) ?? 0) + 1;
    seen.set(cwd, number);
    return `${base} · ${number}`;
  });
}

export type TerminalRequest = { cwd: string; projectId: string };

const blockedTerminalAction = new Error(
  "Check the previous terminal action before opening another terminal.",
);
const TerminalScreen = lazy(() => import("./terminal-screen"));
export function TerminalPanel({
  visible,
  directory,
  projectId,
  selected,
  select,
  onActive,
  unauthorized,
  request,
  threadId,
  openFile,
}: {
  visible: boolean;
  directory: string;
  projectId: string;
  projectName?: string;
  selected: string;
  select: (id: string) => void;
  onActive?: (id: string) => void;
  unauthorized: () => void;
  request?: TerminalRequest;
  threadId?: string;
  openFile?: (path: string, line?: number) => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const shortcuts = terminalShortcutLabels();
  const terminalBinding = useWorkbenchShortcut("terminal");
  const newTerminal = useRef<HTMLButtonElement>(null);
  const activeTab = useRef<HTMLButtonElement>(null);
  const activeTabItem = useRef<HTMLSpanElement>(null);
  const sessionBar = useRef<HTMLDivElement>(null);
  const cancelClose = useRef<HTMLButtonElement>(null);
  const returnFocus = useRef<HTMLElement | null>(null);
  const [overflow, setOverflow] = useState({ left: false, right: false });
  const queries = useQueryClient();
  const currentProject = useRef(projectId);
  currentProject.current = projectId;
  const selectedRef = useRef(selected);
  selectedRef.current = selected;
  const choose = (id: string) => {
    selectedRef.current = id;
    select(id);
  };
  const sessions = useQuery({
    queryKey: terminalSessionsKey,
    queryFn: ({ signal }) =>
      result(client.GET("/api/host/terminals", { signal })),
    enabled: visible,
  });
  const [closing, setClosing] = useState<Confirmation | null>(null);
  const [creating, setCreating] = useState(false);
  const creationInFlight = useRef(false);
  const [createUncertain, setCreateUncertain] = useState(false);
  const closeUncertain = !!closing?.uncertain;
  const [deletingIds, setDeletingIds] = useState<ReadonlySet<string>>(
    new Set(),
  );
  const deleting = useRef(deletingIds);
  const pending = !!closing && deletingIds.has(closing.item.terminal_id);
  const [createError, setCreateError] = useState<unknown>(null);
  const [closeError, setCloseError] = useState<unknown>(null);
  const [visited, setVisited] = useState<string[]>([]);
  const handledRequest = useRef<TerminalRequest | undefined>(undefined);
  const created = useRef<string | null>(null);
  const refresh = () =>
    void queries.invalidateQueries({ queryKey: terminalSessionsKey });
  const refreshExplicitly = async () => {
    const recoverCreate = createUncertain;
    setCloseError(null);
    try {
      await sessions.refetch({ throwOnError: true, cancelRefetch: false });
      if (recoverCreate) setCreateUncertain(false);
      setCreateError(null);
    } catch {
      // The list query owns its error and keeps creation locked on failure.
    }
  };
  const projectSessions =
    sessions.data?.filter(
      (item) =>
        !!projectId && item.project_id === projectId && item.state !== "closed",
    ) ?? [];
  const selectedSession = sessions.data?.find(
    (item) => item.terminal_id === selected,
  );
  const active = projectSessions.find((item) => item.terminal_id === selected);
  const labels = sessionLabels(projectSessions, t("Terminal"));
  const canCreate = !!projectId && !!directory && !creating && !createUncertain;
  const activeId = active?.terminal_id ?? "";
  const retained = [
    ...visited.filter(
      (id) =>
        id !== activeId &&
        projectSessions.some((item) => item.terminal_id === id),
    ),
    ...(activeId ? [activeId] : []),
  ].slice(-3);
  useEffect(() => {
    if (activeId)
      setVisited((items) =>
        [...items.filter((id) => id !== activeId), activeId].slice(-3),
      );
  }, [activeId]);
  useEffect(() => {
    if (visible && !activeId) newTerminal.current?.focus();
  }, [visible, activeId]);
  useEffect(() => {
    onActive?.(visible ? activeId : "");
  }, [activeId, visible, onActive]);
  useEffect(() => {
    if (visible)
      activeTabItem.current?.scrollIntoView?.({
        block: "nearest",
        inline: "nearest",
      });
  }, [visible, activeId]);
  useEffect(() => {
    if (projectSessions.length === 0 || !visible) return;
    const bar = sessionBar.current;
    if (!bar) return;
    const measure = () => {
      const start = Math.abs(bar.scrollLeft);
      const left = start > 1;
      const right = bar.scrollWidth - bar.clientWidth - start > 1;
      setOverflow((previous) =>
        previous.left === left && previous.right === right
          ? previous
          : { left, right },
      );
    };
    const observer = new ResizeObserver(measure);
    observer.observe(bar);
    for (const tab of bar.children) observer.observe(tab);
    bar.addEventListener("scroll", measure, { passive: true });
    measure();
    return () => {
      observer.disconnect();
      bar.removeEventListener("scroll", measure);
    };
  }, [visible, projectId, sessions.data]);
  useEffect(() => {
    if (!createUncertain) setCreateError(null);
    setCloseError(null);
    // On a Project switch the old confirmation no longer owns the view.
    setClosing(null);
  }, [projectId]);
  const create = async (cwd = directory) => {
    if (creationInFlight.current || createUncertain || !cwd || !projectId)
      return;
    creationInFlight.current = true;
    setCreating(true);
    setCreateError(null);
    try {
      const value = await result(
        client.POST("/api/host/terminals", {
          body: { cwd, project_id: projectId },
        }),
      );
      created.current = value.terminal_id;
      queries.setQueryData<Session[]>(terminalSessionsKey, (items = []) => [
        ...items.filter((item) => item.terminal_id !== value.terminal_id),
        value,
      ]);
      if (currentProject.current === projectId) choose(value.terminal_id);
    } catch (failure) {
      const rejected =
        failure instanceof ApiError &&
        failure.status >= 400 &&
        failure.status < 500;
      if (!rejected) setCreateUncertain(true);
      if (!rejected || currentProject.current === projectId)
        setCreateError(failure);
    } finally {
      creationInFlight.current = false;
      setCreating(false);
      refresh();
    }
  };
  useEffect(() => {
    if (
      !request ||
      handledRequest.current === request ||
      request.projectId !== projectId
    )
      return;
    handledRequest.current = request;
    if (creationInFlight.current || createUncertain) {
      setCreateError(blockedTerminalAction);
      return;
    }
    void create(request.cwd);
  }, [request, projectId]);
  const close = async (item: Session, confirmation?: Confirmation) => {
    const id = item.terminal_id;
    const indexAtClose = projectSessions.findIndex(
      (entry) => entry.terminal_id === id,
    );
    if (deleting.current.has(id)) return;
    deleting.current = new Set([...deleting.current, id]);
    setDeletingIds(deleting.current);
    try {
      try {
        await result(
          client.DELETE("/api/host/terminals/{terminal_id}", {
            params: { path: { terminal_id: id } },
          }),
        );
      } catch (failure) {
        if (!(failure instanceof ApiError && failure.status === 404))
          throw failure;
      }
      const items = queries.getQueryData<Session[]>(terminalSessionsKey) ?? [];
      const projectItems = items.filter(
        (entry) =>
          entry.project_id === item.project_id &&
          (entry.state !== "closed" || entry.terminal_id === id),
      );
      const remaining = projectItems.filter(
        (entry) => entry.terminal_id !== id,
      );
      if (
        currentProject.current === item.project_id &&
        selectedRef.current === id
      ) {
        const index = projectItems.findIndex(
          (entry) => entry.terminal_id === id,
        );
        choose(
          remaining[
            Math.max(
              0,
              Math.min(index < 0 ? indexAtClose : index, remaining.length - 1),
            )
          ]?.terminal_id ?? "",
        );
      }
      queries.setQueryData<Session[]>(
        terminalSessionsKey,
        items.filter((entry) => entry.terminal_id !== id),
      );
      if (confirmation)
        setClosing((value) => (value === confirmation ? null : value));
    } catch (failure) {
      if (currentProject.current !== item.project_id) return;
      if (confirmation) {
        const uncertain = !(
          failure instanceof ApiError &&
          failure.status >= 400 &&
          failure.status < 500
        );
        setClosing((value) =>
          value === confirmation
            ? { ...confirmation, error: failure, uncertain }
            : value,
        );
      } else {
        setCloseError(failure);
      }
    } finally {
      const next = new Set(deleting.current);
      next.delete(id);
      deleting.current = next;
      setDeletingIds(next);
      refresh();
    }
  };
  const requestClose = (item: Session, label: string) => {
    if (closing || deleting.current.has(item.terminal_id)) return;
    if (item.state === "closed") {
      refresh();
    } else if (item.state === "exited") {
      setCloseError(null);
      void close(item);
    } else {
      returnFocus.current =
        document.activeElement instanceof HTMLElement
          ? document.activeElement
          : null;
      setClosing({ item, label });
    }
  };
  const statusNotice =
    createUncertain &&
    !closing &&
    t(
      "Couldn't confirm the result. Refresh the session list before starting another terminal.",
    );
  return (
    <section
      onKeyDownCapture={(event) => {
        if (!visible || event.defaultPrevented) return;
        const action = terminalShortcut(event.nativeEvent);
        if (action !== "previous" && action !== "next") return;
        if (!projectSessions.length) return;
        event.preventDefault();
        event.stopPropagation();
        const index = projectSessions.findIndex(
          (item) => item.terminal_id === activeId,
        );
        const next =
          index < 0
            ? 0
            : (index + (action === "next" ? 1 : -1) + projectSessions.length) %
              projectSessions.length;
        choose(projectSessions[next].terminal_id);
      }}
      hidden={!visible}
      className={styles.panel}
      aria-label={t("Shared native terminals")}
    >
      <header className={styles.header}>
        {projectSessions.length > 0 ? (
          <div
            ref={sessionBar}
            className={styles.sessionBar}
            role="group"
            aria-label={t("Terminal sessions")}
            data-overflow-left={overflow.left || undefined}
            data-overflow-right={overflow.right || undefined}
          >
            {projectSessions.map((item, index) => {
              const label = labels[index];
              const isActive = activeId === item.terminal_id;
              const exited = item.state !== "running";
              return (
                <span
                  key={item.terminal_id}
                  ref={isActive ? activeTabItem : undefined}
                  className={styles.sessionTab}
                  data-active={isActive || undefined}
                  data-exited={exited || undefined}
                  onMouseDown={(event) => {
                    if (event.button === 1) event.preventDefault();
                  }}
                  onAuxClick={(event) => {
                    if (
                      event.button === 1 &&
                      event.currentTarget.contains(event.target as Node)
                    )
                      requestClose(item, label);
                  }}
                >
                  <Button
                    ref={isActive ? activeTab : undefined}
                    className={styles.sessionLabel}
                    size="sm"
                    variant="ghost"
                    aria-pressed={isActive}
                    aria-description={exited ? t("Exited") : undefined}
                    title={[
                      t(
                        "{{cwd}} - {{id}} - Switch sessions: {{previous}} / {{next}}",
                        {
                          cwd: item.cwd,
                          id: item.terminal_id,
                          previous: shortcuts.previous,
                          next: shortcuts.next,
                        },
                      ),
                      exited
                        ? t("Exit code: {{code}}", {
                            code: item.exit_code ?? t("unknown"),
                          })
                        : "",
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                    onClick={() => choose(item.terminal_id)}
                  >
                    {exited && <span className={styles.exitedDot} />}
                    <span className={styles.sessionName}>{label}</span>
                  </Button>
                  <Button
                    size="icon-sm"
                    variant="ghost"
                    className={styles.closeSession}
                    disabled={deletingIds.has(item.terminal_id)}
                    aria-label={
                      exited
                        ? t("Close exited session: {{label}}", { label })
                        : t("End session: {{label}}", { label })
                    }
                    onClick={() => requestClose(item, label)}
                  >
                    <X />
                  </Button>
                </span>
              );
            })}
          </div>
        ) : (
          <strong className={styles.headerTitle}>{t("Terminal")}</strong>
        )}
        <TerminalAction
          ref={newTerminal}
          className={styles.headerAction}
          label={t("New terminal")}
          shortcut={
            terminalBinding === "ctrl-backtick" ? shortcuts.create : undefined
          }
          disabled={!canCreate}
          description={
            directory
              ? t("Start in {{directory}}", { directory })
              : t("Open a project chat first")
          }
          onClick={() => void create()}
        >
          <Plus />
        </TerminalAction>
        <TerminalAction
          className={styles.refreshSessions}
          label={t("Refresh terminal sessions")}
          onClick={() => void refreshExplicitly()}
        >
          <ArrowClockwise />
        </TerminalAction>
      </header>
      <div className={styles.panelNotices}>
        <ErrorNotice
          inline
          error={sessions.error}
          retry={() => void refreshExplicitly()}
        />
        {!closing && (
          <>
            <ErrorNotice
              inline
              error={createError}
              message={
                createError === blockedTerminalAction
                  ? t(
                      "Check the previous terminal action before opening another terminal.",
                    )
                  : undefined
              }
            />
            <ErrorNotice inline error={closeError} />
          </>
        )}
        {statusNotice && (
          <p className={styles.statusNotice} role="status">
            {statusNotice}
          </p>
        )}
      </div>
      {!active && (
        <div className={styles.empty}>
          <TerminalWindow size={28} />
          <h3>
            {!projectId
              ? t("No project selected")
              : projectSessions.length
                ? t("Choose a terminal")
                : t("Open a terminal")}
          </h3>
          <p>
            {selected &&
            selectedSession?.project_id &&
            selectedSession.state !== "closed" &&
            selectedSession.project_id !== projectId
              ? t(
                  "This terminal belongs to another project. Open a chat in that project to view it.",
                )
              : selected && sessions.data
                ? t("This terminal session is no longer available.")
                : projectId
                  ? t(
                      "Start a terminal in this project's folder, or open an existing session.",
                    )
                  : t("Open a chat in a project to see its terminals.")}
          </p>
          {projectId &&
            directory &&
            sessions.data &&
            projectSessions.length === 0 && (
              <Button
                size="sm"
                disabled={!canCreate}
                onClick={() => void create()}
              >
                <Plus /> {t("New terminal")}
              </Button>
            )}
        </div>
      )}
      {retained.map((id) => (
        <div
          key={id}
          className={styles.retainedScreen}
          hidden={!visible || id !== activeId}
        >
          <Suspense
            fallback={
              <p className={styles.loading}>{t("Loading terminal…")}</p>
            }
          >
            <TerminalScreen
              id={id}
              visible={visible && id === activeId}
              threadId={threadId}
              openFile={openFile}
              claimCreated={() => {
                if (created.current !== id) return false;
                created.current = null;
                return true;
              }}
              unauthorized={unauthorized}
            />
          </Suspense>
        </div>
      ))}
      <ModalFrame
        open={!!closing}
        onOpenChange={(open) => {
          if (!open && !pending) setClosing(null);
        }}
        initialFocus={cancelClose}
        finalFocus={() =>
          returnFocus.current?.isConnected
            ? returnFocus.current
            : (activeTab.current ?? newTerminal.current ?? false)
        }
        title={t("End this terminal session?")}
        description={
          closing &&
          t(
            "End {{label}} ({{id}}) for everyone? This closes the shared terminal, discards its saved output, and stops its jobs.",
            {
              label: closing.label,
              id: closing.item.terminal_id.slice(-8),
            },
          )
        }
        closeLabel={t("Close")}
        footer={
          <>
            <Button
              ref={cancelClose}
              variant="outline"
              disabled={pending}
              onClick={() => setClosing(null)}
            >
              {t("Cancel")}
            </Button>
            <Button
              variant="destructive"
              disabled={pending || closeUncertain}
              onClick={() => closing && void close(closing.item, closing)}
            >
              {pending ? t("Waiting…") : t("End session")}
            </Button>
          </>
        }
      >
        <ErrorNotice error={closing?.error} />
        {closeUncertain && (
          <p role="status">
            {t(
              "Couldn't confirm the result. Nothing was retried. Close this dialog and refresh the session list before continuing.",
            )}
          </p>
        )}
      </ModalFrame>
    </section>
  );
}
