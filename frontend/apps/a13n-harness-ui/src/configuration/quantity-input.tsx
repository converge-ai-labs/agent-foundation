import { SettingsRow } from "../shell/settings";
import {
  UnitInput,
  availableByteUnits,
  composeBytes,
  decomposeBytes,
  parseByteInput,
  bytePlaceholder,
} from "a13n-ui";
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
      className="w-32 max-w-full"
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

export function IntegerField({
  label,
  value,
  onChange,
  min = 1,
  max,
  suffix,
  disabled = false,
}: {
  label: string;
  value: number;
  onChange: (v: number) => void;
  min?: number;
  max?: number;
  suffix?: string;
  disabled?: boolean;
}) {
  const copy = useQuantityCopy();
  return (
    <SettingsRow label={label}>
      <UnitInput
        className="w-32 max-w-full"
        label={label}
        {...copy}
        min={min}
        max={max}
        step={1}
        suffix={suffix}
        required
        disabled={disabled}
        validValuesOnly
        value={value}
        onValueChange={(n) => {
          if (n !== undefined) onChange(n);
        }}
      />
    </SettingsRow>
  );
}
export function ByteField({
  label,
  value,
  onChange,
  min = 1,
  max,
}: {
  label: string;
  value: number;
  onChange: (v: number) => void;
  min?: number;
  max?: number;
}) {
  const { t } = useTranslation();
  const { messages, locale } = useQuantityCopy();
  const allowed = availableByteUnits("bytes", { min, max });
  return (
    <SettingsRow label={label}>
      <QuantityInput
        className="w-36 max-w-full"
        label={label}
        messages={messages}
        unitLabel={t("{{label}} unit", { label })}
        options={allowed.map((unit) => ({ unit, short: unit, label: unit }))}
        decompose={(raw) => decomposeBytes(raw, "bytes", allowed)}
        compose={(amount, unit) => composeBytes(amount, unit, "bytes")}
        parse={parseByteInput}
        format={(raw, unit) => bytePlaceholder(raw, "bytes", unit, locale)}
        min={min}
        max={max}
        step={1}
        required
        validValuesOnly
        value={value}
        onValueChange={(n) => {
          if (n !== undefined) onChange(n);
        }}
      />
    </SettingsRow>
  );
}
