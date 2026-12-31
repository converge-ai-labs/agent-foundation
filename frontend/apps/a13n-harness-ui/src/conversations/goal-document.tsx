import { useEffect, useRef, useState, type RefObject } from "react";
import { Copy, X } from "@phosphor-icons/react";
import {
  Button,
  ModalFrame,
  Sheet,
  SheetDescription,
  SheetPopup,
  SheetTitle,
} from "a13n-ui";
import { useTranslation } from "../i18n";
import { copyText } from "../platform";
import { useSwipeDismiss } from "../shell/swipe-dismiss";
import { ApiError, type Schema } from "../transport/client";
import {
  GoalPhaseBadge,
  goalIsActive,
  useGoalPhase,
  type GoalDocumentMode,
  type GoalEdit,
} from "./goal-status";
import { MessageText } from "./message-text";
import styles from "./goal-document.module.css";

export type GoalDocumentHead = {
  goal: Schema<"GoalView"> | null;
  continuationId?: string | null;
};

export type GoalDocumentTarget = {
  threadId: string;
  goal: Schema<"GoalView">;
  continuationId?: string | null;
  mode: GoalDocumentMode;
};

export function GoalDocumentSheet({
  target,
  live,
  activity,
  writable,
  onSave,
  onReadLatest,
  onClosed,
  returnFocus,
}: {
  target: GoalDocumentTarget;
  live: GoalDocumentHead;
  activity?: Schema<"RootActivityView">;
  writable: boolean;
  onSave: (threadId: string, change: GoalEdit) => Promise<unknown>;
  onReadLatest: () => Promise<void>;
  onClosed: () => void;
  returnFocus: RefObject<HTMLButtonElement | null>;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(true);
  const [base, setBase] = useState(target);
  const [draft, setDraft] = useState(target.goal.objective);
  const [mode, setMode] = useState(target.mode);
  const [reviewing, setReviewing] = useState(false);
  const [backup, setBackup] = useState<string>();
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [saving, setSaving] = useState<"save" | "notify">();
  const [saveError, setSaveError] = useState<string>();
  const [conflict, setConflict] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [copyStatus, setCopyStatus] = useState<string>();
  const keepEditing = useRef<HTMLButtonElement>(null);

  const revision = base.goal.revision ?? 1;
  const sameGoal =
    live.goal && live.goal.goal_id === base.goal.goal_id ? live.goal : null;
  const shown =
    sameGoal && (sameGoal.revision ?? 1) >= revision ? sameGoal : base.goal;
  const { status, active, phaseLabel, tone } = useGoalPhase(shown, activity);
  // On a disconnect the last projection can briefly disappear. Keep the open
  // document and disable writes until the owning Thread is readable again.
  const ended = (!sameGoal && (writable || !!live.goal)) || !active;
  const editable = target.mode === "edit" && !ended;
  const dirty = draft !== base.goal.objective;
  const savedHead = status === "waiting" || status === "suspended";
  const selectedHeadChanged =
    savedHead && !!sameGoal && live.continuationId !== base.continuationId;
  const latestRevision = sameGoal?.revision ?? revision;
  const advanced =
    editable && (latestRevision > revision || selectedHeadChanged);
  const conflicted = conflict || advanced;
  const notifyAvailable =
    status === "waiting" &&
    !!live.continuationId &&
    activity?.state === "inactive";
  const canSave =
    editable &&
    writable &&
    !!sameGoal &&
    dirty &&
    !!draft.trim() &&
    !saving &&
    !conflicted &&
    (!savedHead || !!base.continuationId);
  const editView = editable && !conflicted && mode === "edit";
  const viewedText =
    reviewing && sameGoal && conflicted ? sameGoal.objective : draft;

  useEffect(() => {
    if (!open || !dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [open, dirty]);

  function close() {
    if (saving) return false;
    if (dirty) {
      setConfirmDiscard(true);
      return false;
    }
    setOpen(false);
    return true;
  }
  const swipe = useSwipeDismiss(close, "right");

  async function refreshLatest() {
    setRefreshing(true);
    setSaveError(undefined);
    try {
      await onReadLatest();
    } catch {
      setSaveError(t("Could not load the latest objective."));
    } finally {
      setRefreshing(false);
    }
  }

  async function save(notify: boolean) {
    if (!canSave || (notify && !notifyAvailable)) return;
    setSaving(notify ? "notify" : "save");
    setSaveError(undefined);
    try {
      await onSave(target.threadId, {
        objective: draft,
        expected_revision: revision,
        expected_goal_id: base.goal.goal_id,
        expected_continuation_id: savedHead ? base.continuationId : undefined,
        notify,
      });
      setOpen(false);
    } catch (error) {
      if (
        error instanceof ApiError &&
        error.status === 409 &&
        error.code === "goal_edit_conflict"
      ) {
        setConflict(true);
        await refreshLatest();
      } else {
        setSaveError(
          error instanceof Error
            ? error.message
            : t("Could not save the objective."),
        );
      }
    } finally {
      setSaving(undefined);
    }
  }

  async function copy(text: string) {
    try {
      await copyText(text);
      setCopyStatus(t("Copied"));
    } catch {
      setCopyStatus(t("Could not copy Markdown."));
    }
  }

  function editLatest() {
    if (!sameGoal || !writable || refreshing || saving) return;
    if (dirty) setBackup(draft);
    setBase({ ...target, goal: sameGoal, continuationId: live.continuationId });
    setDraft(sameGoal.objective);
    setMode("edit");
    setReviewing(false);
    setConflict(false);
    setSaveError(undefined);
  }

  const headerRevision = shown.revision ?? 1;
  const delivered = shown.delivered_revision ?? 0;
  const delivery =
    delivered > 0 && delivered === headerRevision
      ? t("Received by Agent")
      : delivered > 0 && delivered < headerRevision
        ? t("Agent received revision {{revision}}", { revision: delivered })
        : undefined;
  const consequence = !editable
    ? undefined
    : status === "waiting"
      ? t(
          "Save & notify wakes the Coordinator now. Save only keeps it waiting.",
        )
      : status === "suspended"
        ? t("Applies when you resume.")
        : t("Applies on the next request.");

  return (
    <Sheet
      open={open}
      onOpenChange={(next, details) => {
        if (!next) {
          if (dirty || saving) details.cancel();
          close();
        }
      }}
      onOpenChangeComplete={(next) => {
        if (!next) onClosed();
      }}
    >
      <SheetPopup
        ref={swipe}
        side="right"
        showCloseButton={false}
        className={styles.drawer}
        finalFocus={() => returnFocus.current ?? false}
        onKeyDownCapture={(event) => {
          if (
            !editable ||
            confirmDiscard ||
            event.nativeEvent.isComposing ||
            event.keyCode === 229 ||
            !(event.metaKey || event.ctrlKey) ||
            event.altKey ||
            event.shiftKey ||
            event.key.toLowerCase() !== "s"
          )
            return;
          event.preventDefault();
          event.stopPropagation();
          if (!event.repeat) void save(notifyAvailable);
        }}
      >
        <header className={styles.header}>
          <div className={styles.identity}>
            <SheetTitle className={styles.title}>{t("Goal")}</SheetTitle>
            <GoalPhaseBadge label={phaseLabel} tone={tone} />
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={close}
              aria-label={t("Close Goal")}
              disabled={!!saving}
            >
              <X />
            </Button>
          </div>
          <SheetDescription className={styles.meta}>
            {t("Revision {{revision}}", { revision: headerRevision })}
            {delivery && ` · ${delivery}`}
          </SheetDescription>
        </header>
        <div className={styles.toolbar}>
          <div
            className={styles.viewControls}
            role="group"
            aria-label={t("Objective view")}
          >
            {editable && !conflicted && (
              <Button
                variant={editView ? "secondary" : "ghost"}
                size="sm"
                aria-pressed={editView}
                onClick={() => setMode("edit")}
              >
                {t("Edit")}
              </Button>
            )}
            <Button
              variant={editView ? "ghost" : "secondary"}
              size="sm"
              aria-pressed={!editView}
              onClick={() => setMode("preview")}
            >
              {t("Preview")}
            </Button>
          </div>
          <div className={styles.toolbarActions}>
            {dirty && (
              <span className={styles.unsaved}>{t("Unsaved changes")}</span>
            )}
            <Button
              variant="ghost"
              size="sm"
              onClick={() => void copy(viewedText)}
            >
              <Copy aria-hidden />
              {t("Copy Markdown")}
            </Button>
            <span className="sr-only" role="status">
              {copyStatus}
            </span>
          </div>
        </div>
        <div className={styles.body}>
          {editable && conflicted && (
            <div className={styles.banner}>
              <p role="status">
                {latestRevision > revision
                  ? t(
                      "Revision {{revision}} is available. Your draft is kept.",
                      { revision: latestRevision },
                    )
                  : t("The Goal changed. Your draft is kept.")}
              </p>
              <div className={styles.bannerActions}>
                <Button
                  variant="ghost"
                  size="sm"
                  loading={refreshing}
                  disabled={!!saving}
                  aria-pressed={reviewing}
                  onClick={() => {
                    if (!sameGoal || saveError) void refreshLatest();
                    setReviewing(!reviewing);
                  }}
                >
                  {reviewing ? t("My draft") : t("Review latest")}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={
                    !sameGoal ||
                    !writable ||
                    !!saving ||
                    refreshing ||
                    !!saveError
                  }
                  onClick={editLatest}
                >
                  {t("Edit latest")}
                </Button>
              </div>
            </div>
          )}
          {target.mode === "edit" && ended && (
            <div className={styles.banner}>
              <p role="status">
                {t("This Goal is no longer editable. Your draft is kept.")}
              </p>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => void copy(draft)}
              >
                {t("Copy draft")}
              </Button>
            </div>
          )}
          {backup !== undefined && (
            <div className={styles.banner}>
              <p>{t("You are editing the latest revision.")}</p>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => void copy(backup)}
              >
                {t("Copy previous draft")}
              </Button>
            </div>
          )}
          {saveError && (
            <p className={styles.error} role="alert">
              {saveError}
            </p>
          )}
          {target.mode === "edit" && (
            <textarea
              className={`${styles.editor} a13n-scrollbar`}
              hidden={!editView}
              aria-label={t("Goal objective")}
              value={draft}
              readOnly={!!saving}
              onChange={(event) => setDraft(event.target.value)}
            />
          )}
          {!editView && (
            <div className={`${styles.markdown} a13n-scrollbar`}>
              <MessageText text={viewedText} />
            </div>
          )}
        </div>
        <footer className={styles.footer}>
          {consequence && <p>{consequence}</p>}
          <div className={styles.footerActions}>
            <Button variant="ghost" onClick={close} disabled={!!saving}>
              {t("Cancel")}
            </Button>
            {editable && notifyAvailable && (
              <Button
                variant="outline"
                disabled={!canSave}
                loading={saving === "save"}
                onClick={() => void save(false)}
              >
                {t("Save only")}
              </Button>
            )}
            {editable && (
              <Button
                disabled={!canSave}
                loading={saving === (notifyAvailable ? "notify" : "save")}
                onClick={() => void save(notifyAvailable)}
              >
                {notifyAvailable ? t("Save & notify") : t("Save")}
              </Button>
            )}
          </div>
        </footer>
        <ModalFrame
          open={confirmDiscard}
          onOpenChange={setConfirmDiscard}
          title={t("Discard objective changes?")}
          closeLabel={t("Close confirmation")}
          initialFocus={keepEditing}
          footer={
            <>
              <Button
                ref={keepEditing}
                variant="outline"
                onClick={() => setConfirmDiscard(false)}
              >
                {t("Keep editing")}
              </Button>
              <Button
                variant="destructive"
                onClick={() => {
                  setConfirmDiscard(false);
                  setOpen(false);
                }}
              >
                {t("Discard")}
              </Button>
            </>
          }
        />
      </SheetPopup>
    </Sheet>
  );
}
