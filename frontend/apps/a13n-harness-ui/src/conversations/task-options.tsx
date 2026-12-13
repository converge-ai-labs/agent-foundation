import { useTranslation } from "../i18n";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
  type Ref,
} from "react";
import {
  Button,
  Popover,
  PopoverPopup,
  PopoverTitle,
  PopoverTrigger,
} from "a13n-ui";
import {
  GitBranch,
  SlidersHorizontal,
  Target,
  TreeStructure,
} from "@phosphor-icons/react";
import styles from "./composer-settings.module.css";

const TaskDialogContext = createContext<((open: boolean) => void) | null>(null);

/** Keep a dialog's owner mounted, but retire the menu when the dialog closes. */
export function useTaskOptionsDialog(open: boolean) {
  const onOpenChange = useContext(TaskDialogContext);
  useEffect(() => {
    if (!open || !onOpenChange) return;
    onOpenChange(true);
    return () => onOpenChange(false);
  }, [open, onOpenChange]);
}

/** Infrequent work choices stay together, without taking space from the draft. */
export function TaskOptions({
  triggerRef,
  goal,
  goalHint,
  worktree,
  coordinator,
  coordinatorEnabled = false,
  environment,
  context,
}: {
  triggerRef?: Ref<HTMLButtonElement>;
  goal: ReactNode;
  goalHint?: string;
  worktree?: ReactNode;
  coordinator?: ReactNode;
  coordinatorEnabled?: boolean;
  environment?: ReactNode;
  context?: ReactNode;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  const onDialogOpenChange = useCallback((next: boolean) => {
    if (next) setDialogOpen(true);
    else setOpen(false);
  }, []);
  const content = (
    <>
      <PopoverTitle className={styles.srOnly}>{t("Chat options")}</PopoverTitle>
      <div className={styles.optionList}>
        <label
          className={styles.optionRow}
          aria-label={t("Goal")}
          title={
            goalHint ??
            t(
              "Keep working until the goal is done or the follow-up limit is reached.",
            )
          }
        >
          <Target aria-hidden />
          <span>{t("Goal")}</span>
          {goal}
        </label>
        {coordinator && (
          <label
            className={styles.optionRow}
            aria-label={t("Coordinate agents")}
            title={t(
              "Plan and delegate work to agents. Can't be turned off after sending.",
            )}
          >
            <TreeStructure aria-hidden />
            <span>{t("Coordinate agents")}</span>
            {coordinator}
          </label>
        )}
        {coordinator && coordinatorEnabled && (
          <p className={styles.optionHint}>
            {t("Agent coordination stays on after sending.")}
          </p>
        )}
        {worktree && (
          <label
            className={styles.optionRow}
            aria-label={t("Worktree")}
            title={t("Work in an isolated Git worktree for this task.")}
          >
            <GitBranch aria-hidden />
            <span>{t("Worktree")}</span>
            {worktree}
          </label>
        )}
        {(environment || context) && (
          <div className={styles.optionActions}>
            {environment}
            {context}
          </div>
        )}
      </div>
    </>
  );
  const trigger = <Button ref={triggerRef} variant="ghost" size="icon-sm" />;
  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        if (next) setDialogOpen(false);
        setOpen(next);
      }}
    >
      <PopoverTrigger
        render={trigger}
        aria-label={t("Chat options")}
        title={t("Chat options")}
      >
        <SlidersHorizontal />
      </PopoverTrigger>
      <PopoverPopup
        side="top"
        align="end"
        sideOffset={6}
        data-dialog-open={dialogOpen || undefined}
        className={`${styles.popup} ${styles.taskPopup}`}
      >
        <TaskDialogContext value={onDialogOpenChange}>
          {content}
        </TaskDialogContext>
      </PopoverPopup>
    </Popover>
  );
}
