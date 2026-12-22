import { FormField, Textarea } from "a13n-ui";
import { useTranslation } from "../i18n";
import {
  SettingsSection,
  SettingsDisclosure,
  SettingsTextField,
  SettingsToggle,
} from "../shell/settings";
import { StringList } from "./option-fields";
import { readDocument, updateDocument } from "./documents";

export function splitSubagent(source: string) {
  const match = /^---\r?\n([\s\S]*?\r?\n)---(?:\r?\n|$)/.exec(source);
  if (!match || !readDocument(match[1])) return null;
  return {
    header: match[1],
    prefix: match[0],
    body: source.slice(match[0].length),
  };
}
export function MarkdownFields({
  parts,
  onChange,
}: {
  parts: NonNullable<ReturnType<typeof splitSubagent>>;
  onChange: (content: string) => void;
}) {
  const { t } = useTranslation();
  const { header, body, prefix } = parts;
  const raw = readDocument(header)!.toJS();
  const set = (key: string, value: unknown) =>
    onChange(`---\n${updateDocument(header, [key], value)}---\n${body}`);
  const tools =
    typeof raw.tools === "string"
      ? raw.tools
          .split(",")
          .map((item: string) => item.trim())
          .filter(Boolean)
      : raw.tools;
  return (
    <>
      <SettingsSection title={t("Markdown subagent")}>
        <SettingsTextField
          label={t("Name")}
          value={raw.name ?? ""}
          onChange={(name) => set("name", name)}
        />
        <SettingsTextField
          label={t("Description")}
          value={raw.description ?? ""}
          onChange={(description) => set("description", description)}
        />
        <SettingsDisclosure
          label={t("Advanced")}
          customized={tools != null || !!raw.instruction}
        >
          <SettingsTextField
            label={t("Routing instructions")}
            value={raw.instruction ?? ""}
            onChange={(v) => set("instruction", v || undefined)}
          />
          <SettingsToggle
            label={t("Restrict tool names")}
            checked={tools != null}
            onCheckedChange={(checked) =>
              set("tools", checked ? [] : undefined)
            }
          />
          {Array.isArray(tools) && (
            <StringList
              label={t("Allowed tool names")}
              values={tools}
              onChange={(value) => set("tools", value)}
            />
          )}
        </SettingsDisclosure>
      </SettingsSection>
      <FormField label={t("Instructions")}>
        <Textarea
          rows={12}
          value={body}
          onChange={(e) => onChange(prefix + e.target.value)}
        />
      </FormField>
    </>
  );
}
