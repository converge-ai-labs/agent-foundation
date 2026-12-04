import { HostIcon, type AppIcon } from "./icons";
import { AppSlot, type LoadedApp } from "./registry";
import styles from "./slots.module.css";

export function AppSlotIcon({
  app,
  slot,
  icon: Icon,
}: {
  app: LoadedApp;
  slot: string;
  icon?: AppIcon;
}) {
  const fallback = <HostIcon name="puzzle" />;
  return (
    <span className={styles.slotIcon} aria-hidden="true">
      {typeof Icon === "string" ? (
        <HostIcon name={Icon} />
      ) : Icon ? (
        <AppSlot app={app} slot={`icon:${slot}`} fallback={fallback}>
          <Icon />
        </AppSlot>
      ) : (
        fallback
      )}
    </span>
  );
}
