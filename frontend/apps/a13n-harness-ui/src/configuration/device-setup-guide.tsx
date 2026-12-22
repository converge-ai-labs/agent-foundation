import { ArrowSquareOut, Info } from "@phosphor-icons/react";
import {
  Button,
  Popover,
  PopoverPopup,
  PopoverTitle,
  PopoverTrigger,
} from "a13n-ui";
import {
  remoteDebuggingUrl,
  type DeviceBrowserIssue,
} from "../browser/device-status";
import { useTranslation } from "../i18n";
import { docsUrl } from "../shell/docs-url";
import { CopyableValue } from "./resource-editor-shell";
import styles from "./environments.module.css";

export function DeviceSetupGuide({ browser = false }: { browser?: boolean }) {
  const { t } = useTranslation();
  const page = browser
    ? "host-browser#device-browser"
    : "environments-and-projects#connect-and-approve-envd";
  return (
    <a
      className={styles.setupGuide}
      href={docsUrl(`a13n-harness-ui/${page}`)}
      target="_blank"
      rel="noreferrer"
    >
      {t("Setup guide")} <ArrowSquareOut size={14} aria-hidden />
    </a>
  );
}

export function DeviceBrowserHelp({ issue }: { issue: DeviceBrowserIssue }) {
  const { t } = useTranslation();
  return (
    <Popover>
      <PopoverTrigger
        aria-label={issue.label}
        render={
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            className={styles.browserHelp}
          />
        }
      >
        <Info aria-hidden />
      </PopoverTrigger>
      <PopoverPopup align="end" className={styles.browserPopup}>
        <PopoverTitle>{issue.label}</PopoverTitle>
        {issue.guidance ? (
          <p>{issue.guidance}</p>
        ) : (
          <ol>
            <li>
              {t("Restart Envd on the device with your usual options:")}
              <CopyableValue
                label={t("Copy command")}
                value={`a13n-envd connect --browser auto '${window.location.origin}'`}
              />
            </li>
            <li>
              {t("To use your open tabs, enable remote debugging:")}
              <CopyableValue
                label={t("Copy remote debugging address")}
                value={remoteDebuggingUrl(issue.channel)}
              />
            </li>
          </ol>
        )}
        <DeviceSetupGuide browser />
      </PopoverPopup>
    </Popover>
  );
}
