import { useId, useRef, useState, type FocusEvent } from "react";
import { Popover, PopoverPopup, PopoverTitle, PopoverTrigger } from "a13n-ui";
import { useTranslation } from "../i18n";
import {
  compactUrlLabel,
  UrlIcon,
  UrlStatusBadge,
} from "../native/url-link-display";
import type { Schema } from "../transport/client";
import styles from "./conversation.module.css";

type Url = Schema<"UrlLinkView">;

export function ThreadLinkChip({
  primary,
  others,
}: {
  primary: Url;
  others: Url[];
}) {
  const { t } = useTranslation();
  const id = useId();
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLAnchorElement>(null);
  const popupRef = useRef<HTMLDivElement>(null);
  const single = others.length === 0;
  const label = compactUrlLabel(primary);
  function closeOnBlur(event: FocusEvent) {
    const { relatedTarget } = event;
    if (
      single &&
      !triggerRef.current?.contains(relatedTarget) &&
      !popupRef.current?.contains(relatedTarget)
    ) {
      setOpen(false);
    }
  }
  return (
    <Popover
      open={open}
      triggerId={id}
      onOpenChange={(next, details) => {
        if (details.reason === "trigger-press") {
          if (single) details.cancel();
          else setOpen(!open);
        } else setOpen(next);
      }}
    >
      <PopoverTrigger
        id={id}
        openOnHover
        delay={250}
        closeDelay={150}
        nativeButton={!single}
        render={
          single ? (
            <a
              ref={triggerRef}
              href={primary.url}
              target="_blank"
              rel="noopener noreferrer"
              role="link"
            />
          ) : (
            <button type="button" />
          )
        }
        onFocus={(event) => {
          if (single && event.currentTarget.matches(":focus-visible"))
            setOpen(true);
        }}
        onBlur={closeOnBlur}
        className={`${styles.metadataItem} ${styles.threadLinkChip}`}
        data-field="link"
        data-compact={!!primary.github || label.length <= 12 || undefined}
      >
        <UrlIcon artifact={primary.github} />
        <span className={styles.metadataValue}>{label}</span>
        {!single && (
          <span>+{t("{{count, number}}", { count: others.length })}</span>
        )}
      </PopoverTrigger>
      <PopoverPopup
        ref={popupRef}
        onBlur={closeOnBlur}
        side="right"
        align="start"
        sideOffset={10}
        initialFocus={single ? false : undefined}
        className={styles.threadLinkPreview}
      >
        <PopoverTitle className={styles.threadLinkPreviewTitle}>
          {t("Linked URLs")}
        </PopoverTitle>
        <ul className={styles.threadLinkPreviewList}>
          {[primary, ...others].map((link) => (
            <li key={link.url}>
              <a
                href={link.url}
                target="_blank"
                rel="noopener noreferrer"
                title={link.github?.title || link.url}
              >
                <UrlIcon artifact={link.github} />
                <span className={styles.threadLinkPreviewName}>
                  {compactUrlLabel(link)}
                  {link.github?.title ? ` ${link.github.title}` : ""}
                </span>{" "}
                <UrlStatusBadge artifact={link.github} />
              </a>
            </li>
          ))}
        </ul>
      </PopoverPopup>
    </Popover>
  );
}
