import { CaretLeft, CaretRight } from "@phosphor-icons/react";
import { Button } from "a13n-ui";
import { useNavigate } from "react-router";
import { useTranslation } from "../i18n";
import styles from "./workbench.module.css";

interface NavigationResult {
  committed?: Promise<unknown>;
  finished?: Promise<unknown>;
}

interface DocumentNavigation {
  canGoBack: boolean;
  canGoForward: boolean;
  back?: () => NavigationResult | void;
  forward?: () => NavigationResult | void;
}

function ignoreAbortedTraversal(result: NavigationResult | void) {
  result?.committed?.catch(() => {});
  result?.finished?.catch(() => {});
}

export function DesktopNavigation() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  // Prefer the current document's navigation entries. Joint history can include iframes.
  const navigation = (window as Window & { navigation?: DocumentNavigation })
    .navigation;
  const index = window.history.state?.idx ?? 0;
  const canGoBack = navigation ? navigation.canGoBack : index > 0;
  const canGoForward = navigation
    ? navigation.canGoForward
    : index < window.history.length - 1;
  return (
    <div className={styles.desktopNavigation}>
      <Button
        variant="ghost"
        size="icon-sm"
        aria-label={t("Back")}
        title={t("Back")}
        disabled={!canGoBack}
        onClick={() => {
          if (typeof navigation?.back === "function") {
            if (navigation.canGoBack) {
              ignoreAbortedTraversal(navigation.back());
            }
            return;
          }
          void navigate(-1);
        }}
      >
        <CaretLeft />
      </Button>
      <Button
        variant="ghost"
        size="icon-sm"
        aria-label={t("Forward")}
        title={t("Forward")}
        disabled={!canGoForward}
        onClick={() => {
          if (typeof navigation?.forward === "function") {
            if (navigation.canGoForward) {
              ignoreAbortedTraversal(navigation.forward());
            }
            return;
          }
          void navigate(1);
        }}
      >
        <CaretRight />
      </Button>
    </div>
  );
}
