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
  return (
    <span
      className={className}
      title={title}
      data-running-label={running || undefined}
    >
      {children}
      {running && <RunningSweep label={children} />}
    </span>
  );
}

function RunningSweep({ label }: { label: string }) {
  const visible = usePageVisible();
  return visible ? (
    <span
      className={styles.executionSweep}
      data-label={label}
      aria-hidden="true"
    />
  ) : null;
}
