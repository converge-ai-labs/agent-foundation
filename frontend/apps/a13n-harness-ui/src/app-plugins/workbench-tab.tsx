import { Button } from "a13n-ui";
import { useTranslation } from "../i18n";
import { AppWorkbenchTabContext } from "./context";
import type { AppTabTarget } from "./contract";
import { AppSlot, useAppRegistry } from "./registry";
import { AppUnavailable } from "./slots";

export function AppWorkbenchPanel({
  tab,
  close,
  setTitle,
}: {
  tab: AppTabTarget;
  close(): void;
  setTitle(title: string): void;
}) {
  const { apps, records } = useAppRegistry();
  const { t } = useTranslation();
  const app = apps.find(({ entry }) => entry.app_id === tab.appId);
  const View = app?.contribution.workbenchTabs?.find(
    ({ id }) => id === tab.tabId,
  )?.component;
  const fallback = (
    <AppUnavailable>
      <Button variant="ghost" onClick={close}>
        {t("Close tab")}
      </Button>
    </AppUnavailable>
  );
  if (!app || !View)
    return records.get(tab.appId)?.state === "loading" ? (
      <p role="status">{t("Loading App…")}</p>
    ) : (
      fallback
    );
  return (
    <AppSlot app={app} slot={`tab:${tab.tabId}`} fallback={fallback}>
      <AppWorkbenchTabContext
        value={{
          tabId: tab.tabId,
          instanceKey: tab.instanceKey,
          params: tab.params,
          close,
          setTitle,
        }}
      >
        <View />
      </AppWorkbenchTabContext>
    </AppSlot>
  );
}
