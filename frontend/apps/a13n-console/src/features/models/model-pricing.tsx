import { Button, ChoiceField, Input } from "a13n-ui";
import { useTranslation } from "react-i18next";
import type { Schema } from "../../shared/api";
import { FormSection } from "../../shared/forms";
import type { ModelDraft } from "./model-form";
import styles from "./models.module.css";
import {
  priceTable,
  rateFields,
  type PriceTable,
  type RateKey,
} from "./price-table";

const modes = [
  "catalog",
  "custom",
  "none",
] as const satisfies readonly Schema["PricingMode"][];

export function ModelPricingSection({ model }: { model: ModelDraft }) {
  const { t } = useTranslation();
  const { pricingMode, preview, selectedEntry, customEndpoint } = model;
  const rate = preview.data?.effective_pricing;
  const base = rate && priceTable(rate)?.tiers[0]?.rates;
  const copy = rate ?? selectedEntry?.pricing;
  return (
    <FormSection title={t("Pricing")}>
      <div className={styles.pricingPolicy}>
        <ChoiceField
          label={t("Pricing mode")}
          value={pricingMode ?? ""}
          placeholder={t("Provider default")}
          options={[
            { value: "catalog", label: t("Catalog") },
            { value: "custom", label: t("Custom") },
            { value: "none", label: t("None") },
          ]}
          onValueChange={(value) => {
            const mode = modes.find((mode) => mode === value);
            if (mode) model.change("pricing_mode", mode);
          }}
        />
        {pricingMode === "custom" ? (
          <p>{t("Use the rates you set below for future runs.")}</p>
        ) : pricingMode === "none" ? (
          <p aria-live="polite">{t("Track usage without estimating cost.")}</p>
        ) : (
          <div className={styles.pricingPreview}>
            <div aria-live="polite">
              {rate ? (
                <>
                  <p>
                    {t("Catalog rate for {{provider}} / {{model}}", {
                      provider: rate.provider,
                      model: rate.model,
                    })}
                  </p>
                  {(base?.input_mtok != null || base?.output_mtok != null) && (
                    <div className={styles.previewRates}>
                      <dl>
                        {base.input_mtok != null && (
                          <div>
                            <dt>{t("Input")}</dt>
                            <dd>${base.input_mtok}</dd>
                          </div>
                        )}
                        {base.output_mtok != null && (
                          <div>
                            <dt>{t("Output")}</dt>
                            <dd>${base.output_mtok}</dd>
                          </div>
                        )}
                      </dl>
                      <span>{t("USD per million tokens")}</span>
                    </div>
                  )}
                </>
              ) : preview.isFetching ? (
                <p>{t("Checking catalog pricing…")}</p>
              ) : preview.isError ? (
                <p>
                  {t(
                    "Catalog preview unavailable. You can still save this model.",
                  )}
                </p>
              ) : preview.data ? (
                <p>{t("No catalog rate for this provider and model.")}</p>
              ) : (
                <p>{t("Enter a model ID to preview the catalog rate.")}</p>
              )}
              {customEndpoint && (
                <p>
                  {t(
                    "Catalog prices are references from the model provider. Your gateway may charge differently.",
                  )}
                </p>
              )}
              {!rate && selectedEntry?.pricing_warning && (
                <p>{t(selectedEntry.pricing_warning)}</p>
              )}
              {copy && !rate && (
                <p>
                  {t("The selected model has a reference rate in models.dev.")}
                </p>
              )}
            </div>
            {copy && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => model.copyPricing(copy)}
              >
                {t("Copy to Custom")}
              </Button>
            )}
          </div>
        )}
        {pricingMode === "custom" && (
          <ModelPricing
            value={model.draft.pricing}
            onChange={(value) => model.change("pricing", value)}
          />
        )}
      </div>
    </FormSection>
  );
}

export function ModelPricing({
  value,
  onChange,
}: {
  value: PriceTable | null;
  onChange: (value: PriceTable | null) => void;
}) {
  const { t } = useTranslation();
  const tiers = value?.tiers ?? [{ above: null, rates: {} }];
  function rates(index: number, key: RateKey, price: string) {
    onChange({
      ...value,
      tiers: tiers.map((tier, i) =>
        i === index
          ? {
              ...tier,
              rates: { ...tier.rates, [key]: price === "" ? null : price },
            }
          : tier,
      ),
    });
  }
  return (
    <div className={styles.pricingEditor}>
      <p>
        {t(
          "USD per million tokens. Input length selects one price tier for the entire request. Blank prices are unknown.",
        )}
      </p>
      <div className={styles.pricingScroll}>
        <table className={styles.pricingTable}>
          <thead>
            <tr>
              <th>{t("Input length")}</th>
              {rateFields.map(([key, label]) => (
                <th key={key}>{t(label)}</th>
              ))}
              <th>
                <span className="sr-only">{t("Actions")}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {tiers.map((tier, index) => (
              <tr key={index}>
                <td data-label={index > 0 ? t("Input length") : undefined}>
                  {index === 0 ? (
                    <span>{t("Base price")}</span>
                  ) : (
                    <Input
                      type="number"
                      min={0}
                      step={1}
                      required
                      aria-label={t("Tier {{number}}: above input tokens", {
                        number: index + 1,
                      })}
                      value={tier.above ?? ""}
                      onChange={(event) =>
                        onChange({
                          ...value,
                          tiers: tiers.map((item, i) =>
                            i === index
                              ? {
                                  ...item,
                                  above:
                                    event.target.value === ""
                                      ? null
                                      : Number(event.target.value),
                                }
                              : item,
                          ),
                        })
                      }
                    />
                  )}
                </td>
                {rateFields.map(([key, label]) => (
                  <td key={key} data-label={t(label)}>
                    <Input
                      type="number"
                      min={0}
                      step="any"
                      aria-label={t("Tier {{number}}: {{label}}", {
                        number: index + 1,
                        label: t(label),
                      })}
                      placeholder="—"
                      value={tier.rates[key] ?? ""}
                      onChange={(event) =>
                        rates(index, key, event.target.value)
                      }
                    />
                  </td>
                ))}
                <td>
                  {index > 0 && (
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label={t("Remove tier {{number}}", {
                        number: index + 1,
                      })}
                      onClick={() =>
                        onChange({
                          ...value,
                          tiers: tiers.filter((_, i) => i !== index),
                        })
                      }
                    >
                      ×
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className={styles.pricingActions}>
        <Button
          size="sm"
          variant="ghost"
          disabled={tiers.length >= 32}
          onClick={() =>
            onChange({
              ...value,
              tiers: [
                ...tiers,
                { above: (tiers.at(-1)?.above ?? 0) + 100000, rates: {} },
              ],
            })
          }
        >
          {t("Add price tier")}
        </Button>
        {value && (
          <Button size="sm" variant="ghost" onClick={() => onChange(null)}>
            {t("Clear prices")}
          </Button>
        )}
      </div>
    </div>
  );
}
