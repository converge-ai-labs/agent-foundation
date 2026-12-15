import { CaretLeft, CaretRight } from "@phosphor-icons/react";
import { Button } from "a13n-ui";
import { useNavigate } from "react-router";
import { useTranslation } from "../i18n";
import styles from "./workbench.module.css";

export function DesktopNavigation() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  // Prefer the current document's navigation entries. Joint history can include iframes.
  const navigation = (
    window as Window & {
      navigation?: { canGoBack: boolean; canGoForward: boolean };
    }
  ).navigation;
  const index = window.history.state?.idx ?? 0;
  return (
    <div className={styles.desktopNavigation}>
      <Button
        variant="ghost"
        size="icon-sm"
        aria-label={t("Back")}
        title={t("Back")}
        disabled={!(navigation?.canGoBack ?? index > 0)}
        onClick={() => navigate(-1)}
      >
        <CaretLeft />
      </Button>
      <Button
        variant="ghost"
        size="icon-sm"
        aria-label={t("Forward")}
        title={t("Forward")}
        disabled={
          !(navigation?.canGoForward ?? index < window.history.length - 1)
        }
        onClick={() => navigate(1)}
      >
        <CaretRight />
      </Button>
    </div>
  );
}
