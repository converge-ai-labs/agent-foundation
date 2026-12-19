import { useLayoutEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";
import {
  Button,
  Dialog,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogPanel,
  DialogPopup,
  DialogTitle,
  DialogTrigger,
} from "a13n-ui";
import { useTranslation } from "../i18n";
import { useConnectivity } from "../shell/connection";
import { useSetup, useTransport } from "../transport/context";
import { triggerBlobDownload } from "./attachment-preview";
import { draftPath } from "./drafts-page";
import {
  clearLegacyDraftStorage,
  readLegacyDraftSlot,
  readLegacyDraftStorage,
  type LegacyDraftSlot,
} from "./new-draft";
import { importLegacyDraft } from "./new-draft-session";
import styles from "./new-conversation.module.css";

type Recovery =
  | Awaited<ReturnType<typeof importLegacyDraft>>
  | { kind: "pending" | "failed" };

export function LegacyDraftRecovery() {
  const { t } = useTranslation();
  const transport = useTransport();
  const setup = useSetup().data;
  const { canSubmit } = useConnectivity();
  const queries = useQueryClient();
  const [available, setAvailable] = useState(
    () => !transport.shareId && readLegacyDraftStorage() !== null,
  );
  const [open, setOpen] = useState(false);
  const [slot, setSlot] = useState<LegacyDraftSlot | null>(null);
  const [target, setTarget] = useState<{
    scope: string;
    configuration: string;
  }>();
  const [result, setResult] = useState<Recovery>();
  const request = useRef<AbortController>(null);
  useLayoutEffect(() => () => request.current?.abort(), []);

  if (!available || transport.shareId) return null;
  const pending = result?.kind === "pending";
  const outcome =
    !pending && target && setup && setup.draft_scope !== target.scope
      ? ({ kind: "instance_changed" } as const)
      : result;
  function changeOpen(next: boolean) {
    if (request.current) return;
    if (next) {
      const current = readLegacyDraftSlot();
      setSlot(current);
      setTarget(
        setup?.draft_scope
          ? {
              scope: setup.draft_scope,
              configuration: setup.configuration_path,
            }
          : undefined,
      );
      setResult(undefined);
      if (!current) {
        setAvailable(false);
        return;
      }
    } else {
      setAvailable(readLegacyDraftStorage() !== null);
    }
    setOpen(next);
  }

  async function recover() {
    if (!slot || slot.kind === "empty_or_invalid" || request.current) return;
    if (!canSubmit || !target || outcome?.kind === "instance_changed") return;
    if (readLegacyDraftStorage() !== slot.raw) {
      setResult({ kind: "changed" });
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setResult({ kind: "pending" });
    try {
      const result = await importLegacyDraft(
        transport,
        slot,
        target.scope,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      if (result.kind === "imported") {
        clearLegacyDraftStorage(slot.raw);
        void queries.invalidateQueries({ queryKey: ["new-drafts"] });
      } else if (result.kind === "instance_changed") {
        void queries.invalidateQueries({ queryKey: ["setup"] });
      }
      setResult(result);
    } catch {
      if (!controller.signal.aborted) setResult({ kind: "failed" });
    } finally {
      request.current = null;
    }
  }

  function recoveryStatus() {
    switch (outcome?.kind) {
      case "imported":
        return t("Draft imported. Review it before sending.");
      case "existing_thread":
        return t("Check the previous chat before sending its recovered draft.");
      case "conflict":
        return t(
          "A draft with this ID already exists. Your browser copy is unchanged.",
        );
      case "failed":
        return t(
          "Could not confirm the import. Your browser copy is unchanged.",
        );
      case "changed":
        return t(
          "The browser copy changed. Reopen recovery to see the current copy.",
        );
      case "instance_changed":
        return t(
          "The connected instance changed. Reopen recovery to review the new destination.",
        );
      case "unavailable":
        return t("This copy cannot be imported. You can still download it.");
      case "pending":
        return undefined;
      default:
        if (slot?.kind === "empty_or_invalid")
          return t("This copy cannot be imported. You can still download it.");
        if (!target)
          return t("Connection required. Reopen recovery after connecting.");
        if (!canSubmit)
          return t("Connect to this instance to import the draft.");
    }
  }
  const status = recoveryStatus();

  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      <div className={styles.legacyRecovery}>
        <span>{t("An older draft is saved in this browser.")}</span>
        <DialogTrigger render={<Button size="sm" variant="outline" />}>
          {t("Recover draft")}
        </DialogTrigger>
      </div>
      <DialogPopup
        className={styles.legacyDialog}
        closeProps={{ "aria-label": t("Close"), disabled: pending }}
      >
        <DialogHeader className={styles.legacyHeader}>
          <DialogTitle>{t("Recover a browser draft")}</DialogTitle>
          <DialogDescription>
            {t(
              "This browser copy is not linked to an instance. Import it here only if it belongs to this instance, or download a local backup.",
            )}
          </DialogDescription>
        </DialogHeader>
        <DialogPanel className={styles.legacyDetails}>
          {target && (
            <>
              <p>
                {t("Target configuration")}
                <code>{target.configuration}</code>
              </p>
              <p>
                {t("Instance ID")}
                <code>{target.scope}</code>
              </p>
            </>
          )}
          {slot?.kind === "needs_reconcile" && !status && (
            <p>
              {t(
                "A previous send may have succeeded. Check the original chat before sending again.",
              )}
            </p>
          )}
          {status && <p role="status">{status}</p>}
        </DialogPanel>
        <DialogFooter className={styles.legacyActions} variant="bare">
          {slot && outcome?.kind !== "imported" && (
            <Button
              variant="outline"
              onClick={() =>
                triggerBlobDownload(
                  new Blob([slot.raw], { type: "application/json" }),
                  "harness-browser-draft.json",
                )
              }
            >
              {t("Download backup")}
            </Button>
          )}
          {outcome?.kind === "existing_thread" ? (
            <Button
              render={
                <Link
                  to={`/threads/${encodeURIComponent(outcome.threadId)}?compose=1`}
                />
              }
            >
              {t("Open chat")}
            </Button>
          ) : outcome?.kind === "imported" ? (
            <Button render={<Link to={draftPath(outcome.draftId)} />}>
              {t("Open draft")}
            </Button>
          ) : (
            <Button
              disabled={
                !canSubmit ||
                !target ||
                pending ||
                slot?.kind === "empty_or_invalid" ||
                outcome?.kind === "unavailable" ||
                outcome?.kind === "conflict" ||
                outcome?.kind === "changed" ||
                outcome?.kind === "instance_changed"
              }
              onClick={() => void recover()}
            >
              {pending ? t("Importing…") : t("Import into this instance")}
            </Button>
          )}
        </DialogFooter>
      </DialogPopup>
    </Dialog>
  );
}
