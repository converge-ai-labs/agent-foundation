import { ByteSizeField } from "../../shared/forms";
import {
  FormField,
  Input,
  SettingsRow,
  SettingsSection,
  Switch,
} from "a13n-ui";
import { useTranslation } from "react-i18next";
import sharedStyles from "../../shared/shared.module.css";
import {
  defaultImageBytes,
  imageInputErrors,
  type ImageInputDraft,
} from "./image-input";

export function ImageInputFields({
  value,
  onChange,
}: {
  value: ImageInputDraft;
  onChange: (value: ImageInputDraft) => void;
}) {
  const { t } = useTranslation();
  const errors = imageInputErrors(value);
  return (
    <SettingsSection title={t("Image input")} variant="plain">
      <SettingsRow
        stackOnNarrow={false}
        label={t("Prepare images")}
        description={t(
          "Validate and resize images before sending them to this model.",
        )}
      >
        <Switch
          aria-label={t("Prepare images")}
          checked={value.enabled}
          onCheckedChange={(enabled) => onChange({ ...value, enabled })}
        />
      </SettingsRow>
      {value.enabled && (
        <>
          <SettingsRow
            stackOnNarrow={false}
            label={t("Support GIF")}
            description={t(
              "Keep binary GIF images; when off, they are omitted from requests.",
            )}
          >
            <Switch
              aria-label={t("Support GIF")}
              checked={value.supportGif}
              onCheckedChange={(supportGif) =>
                onChange({ ...value, supportGif })
              }
            />
          </SettingsRow>
          <div className={`${sharedStyles.twoColumns} pt-3`}>
            <FormField
              label={t("Max images")}
              description={
                errors.maxImages
                  ? undefined
                  : t("Per request. Zero removes all images.")
              }
              error={errors.maxImages && t(errors.maxImages)}
            >
              <Input
                type="number"
                min={0}
                step={1}
                required
                value={value.maxImages}
                onChange={(event) =>
                  onChange({ ...value, maxImages: event.target.value })
                }
              />
            </FormField>
            <ByteSizeField
              label={t("Max image size")}
              description={t(
                "Base64-encoded size per image. Zero disables the limit.",
              )}
              validationError={errors.maxImageBytes && t(errors.maxImageBytes)}
              min={0}
              units={["B", "KiB", "MiB"]}
              defaultValue={defaultImageBytes}
              required
              value={
                value.maxImageBytes === ""
                  ? undefined
                  : Number(value.maxImageBytes)
              }
              onValueChange={(next) =>
                onChange({ ...value, maxImageBytes: next?.toString() ?? "" })
              }
            />
          </div>
        </>
      )}
    </SettingsSection>
  );
}
