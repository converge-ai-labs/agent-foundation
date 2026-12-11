import { useLayoutEffect, useRef, useState } from "react";
import { NavLink, useLocation, useNavigate } from "react-router";
import { NotePencil, Trash } from "@phosphor-icons/react";
import { Button } from "a13n-ui";
import { useTranslation } from "../i18n";
import { ErrorNotice } from "../shell/ui";
import type { Schema } from "../transport/client";
import { draftPath, draftPreview } from "./drafts-page";
import { useDiscardNewDraft } from "./new-draft-session";
import row from "../shell/navigation-row.module.css";
import styles from "./conversation.module.css";

export function DraftNavigationRows({
  drafts,
}: {
  drafts: readonly Schema<"NewDraftSummary">[];
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const currentPath = useRef(pathname);
  useLayoutEffect(() => {
    currentPath.current = pathname;
  }, [pathname]);
  const discard = useDiscardNewDraft();
  const [expanded, setExpanded] = useState(false);
  if (!drafts.length) return null;
  return (
    <>
      {(expanded ? drafts : drafts.slice(0, 3)).map((draft) => {
        const preview = draftPreview(draft, t);
        const path = draftPath(draft.draft_id);
        return (
          <div key={draft.draft_id} className={styles.draftRow}>
            <NavLink
              to={path}
              end
              className={`${row.row} ${styles.draftLink}`}
              title={preview}
            >
              <NotePencil aria-hidden="true" />
              <span>{preview}</span>
            </NavLink>
            <div className={styles.draftTrailing}>
              <span className={styles.draftMark} aria-hidden="true">
                {t("Draft")}
              </span>
              <Button
                type="button"
                size="icon-sm"
                variant="ghost"
                className={styles.draftDiscard}
                aria-label={t("Discard draft: {{title}}", { title: preview })}
                title={t("Discard draft")}
                disabled={
                  discard.isPending && discard.variables === draft.draft_id
                }
                onClick={() =>
                  discard.mutate(draft.draft_id, {
                    onSuccess: () => {
                      if (currentPath.current === path)
                        void navigate(
                          `/new?${new URLSearchParams({ project: draft.project_id ?? "" })}`,
                          { replace: true },
                        );
                    },
                  })
                }
              >
                <Trash aria-hidden="true" />
              </Button>
            </div>
          </div>
        );
      })}
      {drafts.length > 3 && (
        <Button
          variant="ghost"
          size="xs"
          className={styles.showMore}
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? t("Show fewer drafts") : t("Show more drafts")}
        </Button>
      )}
      <ErrorNotice inline error={discard.error} />
    </>
  );
}
