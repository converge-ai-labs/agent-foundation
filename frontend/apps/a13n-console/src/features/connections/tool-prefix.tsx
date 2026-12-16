import { ChoiceField, FormField, Input } from "a13n-ui";
import { useTranslation } from "react-i18next";

export function validToolPrefix(value: string | boolean) {
  return (
    typeof value === "boolean" ||
    (value.length <= 20 && /^[a-z][a-z0-9]*(?:[_-][a-z0-9]+)*$/.test(value))
  );
}

export function ToolPrefixField({
  value,
  onChange,
  disabled,
  inherit = false,
  inheritedPrefix,
}: {
  value: string | boolean;
  onChange: (value: string | boolean) => void;
  disabled?: boolean;
  inherit?: boolean;
  inheritedPrefix?: string;
}) {
  const { t } = useTranslation();
  return (
    <>
      <ChoiceField
        label={t("Tool prefix")}
        description={
          inherit
            ? undefined
            : t("Automatic uses the connection name when you save.")
        }
        value={value === true ? "auto" : value === false ? "raw" : "custom"}
        disabled={disabled}
        options={[
          {
            value: "auto",
            label: inherit
              ? inheritedPrefix
                ? t("Connection default ({{prefix}}_*)", {
                    prefix: inheritedPrefix,
                  })
                : t("Connection default")
              : t("Automatic"),
          },
          { value: "custom", label: t("Custom prefix") },
          { value: "raw", label: t("None (raw names)") },
        ]}
        onValueChange={(mode) =>
          onChange(mode === "auto" ? true : mode === "raw" ? false : "")
        }
      />
      {typeof value === "string" && (
        <FormField
          label={t("Custom prefix")}
          description={t(
            "Use 1–20 lowercase letters, digits, hyphens, or underscores. Start with a letter and separate words with single separators.",
          )}
        >
          <Input
            value={value}
            maxLength={20}
            required
            pattern="[a-z][a-z0-9]*(?:[_\-][a-z0-9]+)*"
            disabled={disabled}
            onChange={(event) => onChange(event.target.value)}
          />
        </FormField>
      )}
    </>
  );
}
