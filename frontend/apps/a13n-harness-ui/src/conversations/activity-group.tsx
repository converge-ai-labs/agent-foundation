import type { ReactNode } from "react";
import { CaretRight } from "@phosphor-icons/react";
import { Collapsible, CollapsiblePanel, CollapsibleTrigger } from "a13n-ui";
import styles from "./background.module.css";

export function ActivityGroup({
  title,
  count,
  children,
}: {
  title: string;
  count: number;
  children: ReactNode;
}) {
  return (
    <Collapsible defaultOpen render={<section aria-label={title} />}>
      <h3 className={styles.groupHeader}>
        <CollapsibleTrigger>
          {title}{" "}
          {count > 0 && <span className={styles.groupCount}>{count}</span>}
          <CaretRight size={12} aria-hidden="true" />
        </CollapsibleTrigger>
      </h3>
      <CollapsiblePanel>{children}</CollapsiblePanel>
    </Collapsible>
  );
}
