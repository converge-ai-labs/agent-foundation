import { useId } from "react";
import { SidebarSimple } from "@phosphor-icons/react";
import { Button } from "a13n-ui";
import { useTranslation } from "../i18n";
import styles from "./background.module.css";

export function ActivitySectionHeading({
  title,
  count,
  onOpen,
}: {
  title: string;
  count: number;
  onOpen: () => void;
}) {
  const { t } = useTranslation();
  const headingId = useId();
  return (
    <div className={styles.groupHeader}>
      <h3 id={headingId}>
        {title}
        {count > 0 && (
          <>
            {" "}
            <span className={styles.groupCount}>{count}</span>
          </>
        )}
      </h3>
      <Button
        variant="ghost"
        size="icon-sm"
        aria-label={t("Open in side panel")}
        aria-describedby={headingId}
        tooltip
        onClick={onOpen}
      >
        <SidebarSimple mirrored aria-hidden="true" />
      </Button>
    </div>
  );
}
