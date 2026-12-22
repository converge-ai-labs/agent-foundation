import { CredentialSourceField } from "./credential-source";
import { useTranslation } from "../i18n";
import { SettingsTextField as TextField } from "../shell/settings";
import { SettingsChoice as ChoiceField } from "../shell/settings";
import { SettingsRow, SettingsSection } from "../shell/settings";

import { readDocument, updateDocument } from "./documents";

export function DeviceFields({
  source,
  onChange,
}: {
  source: string;
  onChange: (source: string) => void;
}) {
  const { t } = useTranslation();
  const document = readDocument(source)!;
  const text = (path: string[]) => String(document.getIn(path) ?? "");
  const set = (path: string[], value: unknown) =>
    onChange(updateDocument(source, path, value));
  const carrier = text(["transport", "kind"]);
  if (text(["authentication", "kind"]) === "paired") {
    return (
      <SettingsSection
        variant="grouped"
        title={t("Paired Device")}
        description={t(
          "This device is approved. Its credential is saved on the device; you don't need to enter it here.",
        )}
      >
        <SettingsRow label={t("Device ID")}>
          <span>{text(["device_id"])}</span>
        </SettingsRow>
        <SettingsRow
          label={t("Connection")}
          description={
            document.getIn(["authentication", "revoked"])
              ? t("This credential can no longer connect.")
              : t("Check or revoke this connection in Environments.")
          }
        >
          <span>
            {document.getIn(["authentication", "revoked"])
              ? t("Revoked")
              : t("Registered")}
          </span>
        </SettingsRow>
      </SettingsSection>
    );
  }
  return (
    <SettingsSection
      variant="grouped"
      title={t("Device connection")}
      description={t(
        "Save the connection here. Choose directories in each project or chat.",
      )}
    >
      <TextField
        label={t("Device ID")}
        value={text(["device_id"])}
        onChange={(value) => set(["device_id"], value)}
        description={t(
          "The device_id set in envd, separate from the configuration ID above.",
        )}
      />
      <ChoiceField
        label={t("Transport")}
        value={carrier}
        onValueChange={(kind) =>
          set(["transport"], {
            kind,
            configuration: kind === "http" ? { endpoint: "" } : {},
          })
        }
        options={[
          { value: "http", label: t("HTTP - connect to envd") },
          {
            value: "websocket",
            label: t("WebSocket - envd connects to this server"),
          },
        ]}
      />
      {carrier === "http" ? (
        <TextField
          label={t("Device endpoint")}
          value={text(["transport", "configuration", "endpoint"])}
          onChange={(value) =>
            set(["transport", "configuration", "endpoint"], value)
          }
          description={t(
            "The envd HTTP origin, for example https://device.example.com.",
          )}
        />
      ) : (
        <SettingsRow
          label={t("Server connection")}
          description={t(
            "Configure envd with this path and the referenced credential.",
          )}
        >
          <span>/api/devices/{text(["id"])}/connect</span>
        </SettingsRow>
      )}
      <CredentialSourceField
        generic
        suggestedEnv="A13N_DEVICE_TOKEN"
        value={document.toJS().authentication}
        onChange={(v) => set(["authentication"], { kind: "api_key", ...v })}
      />
    </SettingsSection>
  );
}
