import { useTranslation } from "../i18n";
import { DeviceSetupGuide } from "./device-setup-guide";
import {
  SettingsChoice as ChoiceField,
  SettingsSection,
  SettingsToggle,
} from "../shell/settings";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, ModalFrame } from "a13n-ui";
import { useTransport } from "../transport/context";
import { result, type Schema } from "../transport/client";
import { ErrorNotice } from "../shell/ui";
import { NewResourceButton } from "./sources";
import { useDeviceInfo } from "./device-directory";
import {
  deviceBrowserIssue,
  useDeviceBrowserStatus,
} from "../browser/device-status";

import {
  browserChannels,
  isBrowserChannel,
  readDeviceBrowserPreference,
  saveDeviceBrowserPreference,
} from "./device-browser-preference";
import { connectCommand } from "./device-command";
import { copyText } from "../platform";
import layout from "../shell/workbench.module.css";
import settingsLayout from "./settings.module.css";
import styles from "./connect-device.module.css";

const channelOptions = Object.entries(browserChannels).map(
  ([value, label]) => ({
    value,
    label,
  }),
);

export function ConnectDevice({
  onConnected,
  label,
  compact = false,
}: {
  onConnected?: (device: Schema<"DeviceSummary">) => void;
  label?: string;
  compact?: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  return (
    <ModalFrame
      open={open}
      onOpenChange={setOpen}
      title={t("Connect device")}
      closeLabel={t("Close dialog")}
      trigger={
        <Button
          type="button"
          size={compact ? "sm" : undefined}
          variant={compact || onConnected ? "outline" : "default"}
        >
          {label ?? t("Connect device")}
        </Button>
      }
      footer={
        <Button variant="outline" onClick={() => setOpen(false)}>
          {t("Close")}
        </Button>
      }
    >
      {open && (
        <ConnectDeviceSteps
          onConnected={(device) => {
            onConnected?.(device);
            setOpen(false);
          }}
          inline={!!onConnected}
        />
      )}
    </ModalFrame>
  );
}

function ConnectDeviceSteps({
  onConnected,
  inline,
}: {
  onConnected: (device: Schema<"DeviceSummary">) => void;
  inline: boolean;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const [shell, setShell] = useState<"posix" | "powershell">("posix");
  const [execution, setExecution] = useState(false);
  const [desktop, setDesktop] = useState(false);
  const [browserPreference, setBrowserPreference] = useState(
    readDeviceBrowserPreference,
  );
  const { browser, channel } = browserPreference;
  function updateBrowserPreference(next: typeof browserPreference) {
    setBrowserPreference(next);
    saveDeviceBrowserPreference(next);
  }
  const [approved, setApproved] = useState<Schema<"DeviceSummary">>();
  const [copied, setCopied] = useState("");
  const pairings = useQuery({
    queryKey: ["device-pairings"],
    queryFn: ({ signal }) =>
      result(client.GET("/api/device-pairings", { signal })),
    refetchInterval: 2000,
    enabled: !approved,
  });
  const info = useDeviceInfo(approved?.id ?? "", true, true);
  const browserStatus = useDeviceBrowserStatus(approved?.id ?? "", {
    enabled: !!info.data?.available,
    poll: true,
  });
  const status = browserStatus.data;
  const issue = deviceBrowserIssue(status, t);
  const browserCapability =
    issue?.label ?? (status?.online ? t("Browser control available") : null);
  const command = connectCommand(
    globalThis.location?.origin ?? "",
    shell,
    execution,
    desktop,
    browser,
    channel,
  );
  const copy = useMutation({
    mutationFn: () => copyText(command),
    onSuccess: () => setCopied(command),
  });
  return (
    <div className={styles.steps}>
      {!approved ? (
        <>
          <section className={styles.step}>
            <h3>{t("1. Run on the device")}</h3>
            <SettingsSection>
              <ChoiceField
                label={t("Device terminal")}
                value={shell}
                onValueChange={(value) => setShell(value as typeof shell)}
                options={[
                  { value: "posix", label: t("macOS / Linux - POSIX shell") },
                  { value: "powershell", label: t("Windows - PowerShell") },
                ]}
              />
              <SettingsToggle
                label={t("Shell execution")}
                description={t("Runs as the device user without a sandbox.")}
                checked={execution}
                onCheckedChange={setExecution}
              />
              <SettingsToggle
                label={t("Browser control")}
                checked={browser}
                onCheckedChange={(checked) =>
                  updateBrowserPreference({ browser: checked, channel })
                }
              />
              {browser && (
                <ChoiceField
                  label={t("Browser channel")}
                  value={channel}
                  onValueChange={(value) => {
                    if (isBrowserChannel(value))
                      updateBrowserPreference({ browser, channel: value });
                  }}
                  options={channelOptions}
                />
              )}
              <details className={settingsLayout.groupDisclosure}>
                <summary>{t("Advanced")}</summary>
                <div>
                  <SettingsToggle
                    label={t("Desktop access")}
                    description={t(
                      "Screenshots may go to the model and chat history.",
                    )}
                    checked={desktop}
                    onCheckedChange={setDesktop}
                  />
                </div>
              </details>
            </SettingsSection>
            <div className={styles.commandBlock}>
              <div className={styles.commandHeader}>
                <span>{t("Run command")}</span>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => copy.mutate()}
                  loading={copy.isPending}
                >
                  {copied === command ? t("Copied") : t("Copy command")}
                </Button>
              </div>
              <pre className={styles.command}>
                <code>
                  {command
                    .split(/(--[a-z-]+)/g)
                    .map((part, index) =>
                      index % 2 ? <span key={index}>{part}</span> : part,
                    )}
                </code>
              </pre>
            </div>
            <ErrorNotice error={copy.error} />
            <div className={styles.links}>
              <DeviceSetupGuide />
              <details className={layout.details}>
                <summary>{t("Connect manually")}</summary>
                <NewResourceButton
                  kind="device"
                  label={t("Configure manually")}
                />
              </details>
            </div>
          </section>
          <section className={styles.step}>
            <h3>{t("2. Verify and approve")}</h3>
            <ErrorNotice error={pairings.error} />
            {pairings.data?.length ? (
              <p>
                {t(
                  "Approve only when the verification code matches your envd terminal.",
                )}
              </p>
            ) : (
              !pairings.error && (
                <p role="status">{t("Waiting for a connection request…")}</p>
              )
            )}
            {pairings.data?.map((pairing) => (
              <PendingDevice
                key={pairing.pairing_id}
                pairing={pairing}
                onApproved={setApproved}
              />
            ))}
          </section>
        </>
      ) : (
        <section className={styles.step}>
          <h3>3. {approved.name}</h3>
          <p role="status">
            {info.data?.available
              ? t("Device online")
              : t("Approved - waiting for Device connection")}
          </p>
          {info.data?.available && (
            <p>
              {info.data.directory_discovery
                ? t("Directory browsing available")
                : t("Directory browsing is off")}
              {browserCapability && ` · ${browserCapability}`}
            </p>
          )}
          {info.data?.available && issue?.guidance && <p>{issue.guidance}</p>}
          <ErrorNotice error={info.error ?? browserStatus.error} />
          <Button
            type="button"
            disabled={!info.data?.available}
            onClick={() => onConnected(approved)}
          >
            {inline ? t("Choose a directory") : t("Done")}
          </Button>
        </section>
      )}
    </div>
  );
}

export function PendingDevice({
  pairing,
  onApproved,
}: {
  pairing: Schema<"PairingChallenge">;
  onApproved?: (device: Schema<"DeviceSummary">) => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const cache = useQueryClient();
  const decision = useMutation({
    mutationFn: async (approve: boolean) => {
      const params = { path: { pairing_id: pairing.pairing_id } };
      if (approve)
        return result(
          client.POST("/api/device-pairings/{pairing_id}/approve", { params }),
        );
      await client.POST("/api/device-pairings/{pairing_id}/reject", { params });
      return undefined;
    },
    onSuccess: (device) => {
      void cache.invalidateQueries();
      if (device) onApproved?.(device);
    },
  });
  return (
    <div data-harness-group className="rounded-xl bg-muted p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <strong>{pairing.name}</strong>
          <p className="text-sm text-muted-foreground">{pairing.device_id}</p>
          <p>
            {t("Verification code:")} <code>{pairing.verification_code}</code>
          </p>
          <p className="text-xs text-muted-foreground">
            {t("Expires {{time}}", {
              time: new Date(pairing.expires_at).toLocaleTimeString(),
            })}
          </p>
        </div>
        <div className="flex gap-2">
          <Button
            type="button"
            variant="ghost"
            disabled={decision.isPending}
            onClick={() => decision.mutate(false)}
          >
            {t("Reject")}
          </Button>
          <Button
            type="button"
            variant="outline"
            disabled={decision.isPending}
            onClick={() => decision.mutate(true)}
          >
            {t("Approve Device")}
          </Button>
        </div>
      </div>
      <ErrorNotice error={decision.error} />
    </div>
  );
}
