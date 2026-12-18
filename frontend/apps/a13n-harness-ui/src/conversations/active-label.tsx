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
  return running ? (
    <RunningLabel className={className} title={title}>
      {children}
    </RunningLabel>
  ) : (
    <span className={className} title={title}>
      {children}
    </span>
  );
}

function RunningLabel({
  children,
  className,
  title,
}: {
  children: string;
  className?: string;
  title?: string;
}) {
  const visible = usePageVisible();
  const classes = visible
    ? className
      ? `${className} ${styles.runningSweep}`
      : styles.runningSweep
    : className;
  return (
    <span
      className={classes}
      title={title}
      data-running-label="true"
      data-running-sweep={visible ? "true" : undefined}
    >
      {children}
    </span>
  );
}
