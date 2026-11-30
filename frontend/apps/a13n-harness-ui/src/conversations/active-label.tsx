import { usePageVisible } from "../page-lifecycle";
import styles from "./conversation.module.css";

export function ActiveLabel({
  children,
  running,
  className,
  title,
}: {
  children: string;
  running?: boolean;
  className?: string;
  title?: string;
}) {
  const visible = usePageVisible();
  return (
    <span
      className={className}
      title={title}
      data-running-label={running || undefined}
    >
      {children}
      {running && visible && (
        <span
          className={styles.executionSweep}
          data-label={children}
          aria-hidden="true"
        />
      )}
    </span>
  );
}
