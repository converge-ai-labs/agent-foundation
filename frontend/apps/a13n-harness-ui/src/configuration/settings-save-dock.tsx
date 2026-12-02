import { createContext, useContext, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "../i18n";
import styles from "./resource-editor.module.css";

// undefined is a standalone editor; null is a SettingsLayout whose ref is not yet mounted.
export const SettingsSaveDockContext = createContext<
  HTMLElement | null | undefined
>(undefined);

export function SettingsSaveDock({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const slot = useContext(SettingsSaveDockContext);
  const bar = (
    <div
      className={styles.dockBar}
      role="region"
      aria-label={t("Configuration actions")}
    >
      {children}
    </div>
  );
  return slot === undefined ? bar : slot && createPortal(bar, slot);
}
