import {
  QuantityInput,
  availableDurationUnits,
  composeDuration,
  decomposeDuration,
  durationPlaceholder,
  parseDurationInput,
  type DurationUnit,
  type QuantityMessages,
  type UnitInputProps,
} from "a13n-ui";
import { useTranslation } from "../i18n";

export function useQuantityCopy() {
  const { t, i18n } = useTranslation();
  const messages: QuantityMessages = {
    number: t("Enter a number."),
    exact: t("Enter a number that can be stored exactly."),
    whole: t("Enter an amount that converts to a whole number."),
    min: (bound) => t("Enter at least {{bound}}.", { bound }),
    max: (bound) => t("Enter at most {{bound}}.", { bound }),
  };
  return { messages, locale: i18n.resolvedLanguage };
}

type DurationInputProps = Omit<
  UnitInputProps,
  "prefix" | "suffix" | "locale" | "messages"
> & {
  units: readonly DurationUnit[];
  defaultUnit?: DurationUnit;
};

/** Harness configuration stores both of these durations in seconds. */
export function DurationInput({ units, ...props }: DurationInputProps) {
  const { t } = useTranslation();
  const { messages, locale } = useQuantityCopy();
  const allowed = availableDurationUnits("seconds", props, units);
  const labels: Record<DurationUnit, { short: string; label: string }> = {
    ms: { short: t("ms"), label: t("Milliseconds") },
    s: { short: t("s"), label: t("Seconds") },
    min: { short: t("min"), label: t("Minutes") },
    hr: { short: t("hr"), label: t("Hours") },
    d: { short: t("d"), label: t("Days") },
  };
  return (
    <QuantityInput
      {...props}
      messages={messages}
      unitLabel={t("{{label}} unit", { label: props.label })}
      options={allowed.map((unit) => ({ unit, ...labels[unit] }))}
      decompose={(raw) => decomposeDuration(raw, "seconds", allowed)}
      compose={(amount, unit) => composeDuration(amount, unit, "seconds")}
      parse={parseDurationInput}
      format={(raw, unit) => durationPlaceholder(raw, "seconds", unit, locale)}
    />
  );
}

/** The YAML draft holds only accepted values; report an invalid amount before saving. */
export function reportQuantityValidity(container: HTMLElement | null) {
  const invalid = container?.querySelector<HTMLInputElement>(
    '[data-slot="quantity-control"] input:invalid',
  );
  return invalid?.reportValidity() ?? true;
}
