import { createContext, useContext, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "../i18n";
import styles from "./resource-editor.module.css";

export type SettingsActionSlots = {
  bottomSlot: HTMLElement | null;
  headerSlot: HTMLElement | null;
  setHeaderSlot: (slot: HTMLElement) => void;
  clearHeaderSlot: (slot: HTMLElement) => void;
};

// undefined is a standalone editor outside SettingsLayout.
export const SettingsSaveDockContext = createContext<
  SettingsActionSlots | undefined
>(undefined);

export function SettingsSaveDock({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const slots = useContext(SettingsSaveDockContext);
  const bar = (
    <div
      className={styles.dockBar}
      role="region"
      aria-label={t("Configuration actions")}
    >
      {children}
    </div>
  );
  return slots === undefined
    ? bar
    : slots.bottomSlot && createPortal(bar, slots.bottomSlot);
}

export function SettingsHeaderActions({
  active = false,
  children,
}: {
  active?: boolean;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const slots = useContext(SettingsSaveDockContext);
  if (!slots?.headerSlot) return null;
  return createPortal(
    <div
      className={styles.headerBar}
      role="region"
      aria-label={t("Configuration actions")}
      data-settings-save-active={active ? "" : undefined}
    >
      {children}
    </div>,
    slots.headerSlot,
  );
}
