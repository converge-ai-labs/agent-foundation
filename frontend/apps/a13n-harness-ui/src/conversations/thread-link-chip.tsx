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
        if (single && details.reason === "trigger-press") {
          if (open) setOpen(false);
          else details.cancel();
          return;
        }
        setOpen(next);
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
        data-compact={!!primary.artifact || label.length <= 12 || undefined}
      >
        <UrlIcon artifact={primary.artifact} />
        <span className={styles.metadataValue}>{label}</span>
        {!single && (
          <span className={styles.threadLinkCount}>
            +{t("{{count, number}}", { count: others.length })}
          </span>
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
                title={link.url}
              >
                <UrlIcon artifact={link.artifact} />
                <span className={styles.threadLinkPreviewName}>
                  {link.artifact?.title ? (
                    <>
                      <span className={styles.threadLinkPreviewRef}>
                        {compactUrlLabel(link)}
                      </span>{" "}
                      {link.artifact.title}
                    </>
                  ) : (
                    compactUrlLabel(link)
                  )}
                </span>{" "}
                <UrlStatusBadge artifact={link.artifact} />
              </a>
            </li>
          ))}
        </ul>
      </PopoverPopup>
    </Popover>
  );
}
