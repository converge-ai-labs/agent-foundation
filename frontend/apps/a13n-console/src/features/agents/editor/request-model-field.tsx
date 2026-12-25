import { ChoiceField } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { ErrorNotice } from "../../../shared/feedback";
import formStyles from "../../../shared/forms/forms.module.css";
import type { useAgentChoices } from "../choices";
import { ModelIcon, providerBrand } from "../../models/model-icon";
import { useRequestModelChoices } from "../../models/provider-definitions";

export function RequestModelField({
  label,
  description,
  choices,
  value,
  onValueChange,
  readOnly,
  disabled,
}: {
  label: string;
  description?: string;
  choices: ReturnType<typeof useAgentChoices>;
  value: string;
  onValueChange: (key: string) => void;
  readOnly: boolean;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  const { definitions, accepts } = useRequestModelChoices();
  return (
    <>
      <ErrorNotice
        error={definitions.error}
        retry={() => void definitions.refetch()}
      />
      <ChoiceField
        popupClassName={formStyles.compactChoicePopup}
        label={label}
        description={description}
        readOnly={readOnly}
        disabled={disabled || !definitions.data}
        value={value}
        options={[
          { value: "", label: t("Not configured") },
          ...(choices.data?.models ?? [])
            .filter((model) => accepts(model) || model.key === value)
            .map((model) => ({
              disabled: !accepts(model),
              value: model.key,
              label: model.name,
              icon: (
                <ModelIcon
                  upstream={model.config.model_name}
                  catalogRef={model.catalog_ref}
                  provider={providerBrand(
                    choices.data?.providers?.find(
                      (provider) => provider.id === model.provider_id,
                    ),
                  )}
                  size={20}
                />
              ),
            })),
        ]}
        onValueChange={onValueChange}
      />
    </>
  );
}
