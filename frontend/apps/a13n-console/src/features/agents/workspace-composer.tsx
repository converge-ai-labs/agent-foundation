import { Button, cn, Tooltip, TooltipPopup, TooltipTrigger } from "a13n-ui";
import { SparkleIcon } from "@phosphor-icons/react";
import {
  lazy,
  Suspense,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useLocation } from "react-router";
import { useTranslation } from "react-i18next";
import { useWorkspace } from "../../layout/workspace";
import { pageName } from "../../layout/page-name";
import { sectionName } from "../../layout/page-title";
import { ErrorToast, Loading } from "../../shared/feedback";
import { useAgentComposer } from "./composer";
import { ComposerPanelContext, type ComposerReference } from "./panel-context";
import styles from "./workspace-composer.module.css";

const Panel = lazy(() => import("./workspace-composer-panel"));

export function ComposerShortcut({
  className,
  compact,
  onClick,
}: {
  className?: string;
  compact?: boolean;
  onClick?: () => void;
}) {
  const panel = useContext(ComposerPanelContext);
  const { t } = useTranslation();
  if (!panel?.available) return null;
  const label = t("Ask Composer");
  const button = (
    <Button
      type="button"
      variant="ghost"
      size={compact ? "icon-sm" : "default"}
      tooltip={false}
      className={cn(styles.shortcut, className)}
      data-open={panel.open}
      aria-label={compact ? label : undefined}
      aria-expanded={panel.open}
      loading={panel.pending}
      onClick={() => {
        onClick?.();
        panel.show();
      }}
    >
      <SparkleIcon className="size-4" weight="duotone" aria-hidden="true" />
      {!compact && <span className="min-w-0 truncate text-left">{label}</span>}
    </Button>
  );
  return compact ? (
    <Tooltip
      disabled={panel.pending}
      onOpenChange={(_open, details) => {
        if (details.reason === "escape-key") details.allowPropagation();
      }}
    >
      <TooltipTrigger delay={120} render={button} />
      <TooltipPopup side="right">{label}</TooltipPopup>
    </Tooltip>
  ) : (
    button
  );
}

export function WorkspaceComposer({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const { workspace, basePath } = useWorkspace();
  const { pathname } = useLocation();
  const [fullPage, setFullPage] = useState(false);
  const [wide, setWide] = useState(false);
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<{
    agentId: string;
    reference?: ComposerReference;
    message?: string;
    key: number;
  }>();
  const trigger = useRef<HTMLElement | null>(null);
  const panel = useRef<HTMLElement>(null);
  // App-owned subpaths can contain arbitrary application data. Only Console routes supply references.
  const name = sectionName(pathname) ?? pageName(pathname);
  const parts = pathname
    .slice(basePath.length + 1)
    .split("/")
    .filter(Boolean);
  const run = parts[4] === "runs" ? parts[5] : undefined;
  const item =
    parts.length > 1 && parts.at(-1) !== "new" ? parts.at(-1) : undefined;
  const [pageReference, setPageReference] = useState<ComposerReference>();
  const current: ComposerReference | undefined =
    pageReference?.value.page === pathname
      ? pageReference
      : name
        ? {
            label: run
              ? `Run · ${run}`
              : [t(name), item].filter(Boolean).join(" · "),
            value: {
              page: pathname,
              workspace_id: workspace.id,
              ...(parts[0] === "schedules" && parts.length === 2
                ? { schedule_id: parts[1] }
                : {}),
              ...(run
                ? { session_id: parts[1], thread_id: parts[3], run_id: run }
                : {}),
            },
          }
        : undefined;
  function launch(
    agentId: string,
    reference: ComposerReference | undefined = current,
    message?: string,
  ) {
    setWide(false);
    setDraft((previous) => ({
      agentId,
      reference,
      message,
      key: (previous?.key ?? 0) + 1,
    }));
    setOpen(true);
  }
  const composer = useAgentComposer(launch);
  function show() {
    if (fullPage) {
      setOpen(false);
      const main = document.getElementById("main-content");
      (
        main?.querySelector<HTMLElement>(
          "[data-composer-page] textarea:not(:disabled)",
        ) ?? main
      )?.focus();
      return;
    }
    trigger.current =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    if (!draft) composer.start();
    else {
      setOpen(true);
      panel.current?.querySelector("textarea")?.focus();
    }
  }
  function close() {
    setOpen(false);
    setWide(false);
    requestAnimationFrame(() => {
      const back = trigger.current;
      if (back?.isConnected && back.getClientRects().length) back.focus();
      else document.getElementById("main-content")?.focus();
    });
  }
  useEffect(() => {
    if (fullPage) setOpen(false);
  }, [fullPage]);
  return (
    <ComposerPanelContext.Provider
      value={{
        launch,
        setPageReference,
        setFullPage,
        show,
        open,
        available: composer.available,
        pending: composer.pending,
      }}
    >
      <div className={styles.shell} data-open={open} data-wide={open && wide}>
        <div className={styles.workspace}>{children}</div>
        {draft && (
          <aside
            ref={panel}
            className={styles.panel}
            aria-label={t("Agent Composer")}
            hidden={!open}
          >
            <Suspense fallback={<Loading />}>
              <Panel
                key={draft.key}
                agentId={draft.agentId}
                initial={draft.message}
                initialReference={draft.reference}
                current={current}
                open={open}
                wide={wide}
                onToggleWidth={() => setWide((value) => !value)}
                onClose={close}
                onNew={() => composer.start()}
              />
            </Suspense>
          </aside>
        )}
      </div>
      {composer.setup}
      <ErrorToast error={composer.error} />
    </ComposerPanelContext.Provider>
  );
}
