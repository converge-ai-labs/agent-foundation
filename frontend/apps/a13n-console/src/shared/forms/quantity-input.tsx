import {
  FormField,
  ReadOnlyField,
  QuantityInput,
  UnitInput as SharedUnitInput,
  availableByteUnits,
  availableDurationUnits,
  bytePlaceholder,
  composeBytes,
  composeDuration,
  decomposeBytes,
  decomposeDuration,
  durationPlaceholder,
  formatBytes,
  formatCount,
  parseByteInput,
  parseDurationInput,
  type ByteBase,
  type ByteUnit,
  type DurationBase,
  type DurationUnit,
  type QuantityMessages,
  type UnitInputProps,
} from "a13n-ui";
import { type ComponentProps, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { formatDurationHuman } from "../quantity";

function quantityMessages(t: TFunction): QuantityMessages {
  return {
    number: t("Enter a number."),
    exact: t("Enter a number that can be stored exactly."),
    whole: t("Enter an amount that converts to a whole number."),
    min: (minimum) => t("Enter at least {{minimum}}.", { minimum }),
    max: (maximum) => t("Enter at most {{maximum}}.", { maximum }),
    exclusiveMin: (minimum) => t("Enter more than {{minimum}}.", { minimum }),
    exclusiveMax: (maximum) => t("Enter less than {{maximum}}.", { maximum }),
  };
}

type LocalizedQuantityProps = Omit<
  UnitInputProps,
  "prefix" | "suffix" | "locale" | "messages"
>;

export type ByteSizeInputProps = LocalizedQuantityProps & {
  baseUnit?: ByteBase;
  defaultUnit?: ByteUnit;
  units?: readonly ByteUnit[];
};

export function ByteSizeInput({
  baseUnit = "bytes",
  units,
  ...props
}: ByteSizeInputProps) {
  const { t, i18n } = useTranslation();
  const allowed = availableByteUnits(baseUnit, props, units);
  return (
    <QuantityInput
      {...props}
      unitLabel={t("{{label}} unit", { label: props.label })}
      messages={quantityMessages(t)}
      options={allowed.map((unit) => ({ unit, short: unit, label: unit }))}
      decompose={(raw) => decomposeBytes(raw, baseUnit, allowed)}
      compose={(amount, unit) => composeBytes(amount, unit, baseUnit)}
      parse={parseByteInput}
      format={(raw, unit) =>
        bytePlaceholder(raw, baseUnit, unit, i18n?.resolvedLanguage)
      }
    />
  );
}

export type DurationInputProps = LocalizedQuantityProps & {
  baseUnit?: DurationBase;
  defaultUnit?: DurationUnit;
  units?: readonly DurationUnit[];
};

export function DurationInput({
  baseUnit = "seconds",
  defaultUnit,
  units,
  ...props
}: DurationInputProps) {
  const { t, i18n } = useTranslation();
  const allowed = availableDurationUnits(baseUnit, props, units);
  const initialUnit =
    defaultUnit !== undefined && allowed.includes(defaultUnit)
      ? defaultUnit
      : baseUnit === "milliseconds" && (props.min ?? 0) <= 0
        ? "s"
        : undefined;
  const labels = {
    ms: { short: t("ms"), label: t("Milliseconds") },
    s: { short: t("s"), label: t("Seconds") },
    min: { short: t("min"), label: t("Minutes") },
    hr: { short: t("hr"), label: t("Hours") },
    d: { short: t("d"), label: t("Days") },
  };
  return (
    <QuantityInput
      {...props}
      unitLabel={t("{{label}} unit", { label: props.label })}
      messages={quantityMessages(t)}
      defaultUnit={initialUnit}
      options={allowed.map((unit) => ({ unit, ...labels[unit] }))}
      decompose={(raw) => decomposeDuration(raw, baseUnit, allowed)}
      compose={(amount, unit) => composeDuration(amount, unit, baseUnit)}
      parse={parseDurationInput}
      format={(raw, unit) =>
        durationPlaceholder(raw, baseUnit, unit, i18n?.resolvedLanguage)
      }
    />
  );
}

type LocalizedUnitInputProps = Omit<UnitInputProps, "locale" | "messages">;

export function UnitInput(props: LocalizedUnitInputProps) {
  const { t, i18n } = useTranslation();
  return (
    <SharedUnitInput
      {...props}
      locale={i18n?.resolvedLanguage}
      messages={quantityMessages(t)}
    />
  );
}

type QuantityFieldProps = {
  readOnly?: boolean;
  description?: ReactNode;
  labelAction?: ReactNode;
  emptyLabel?: ReactNode;
  zeroLabel?: ReactNode;
  className?: string;
  hideLabel?: boolean;
  "data-field-layout"?: "setting" | "stacked";
};

function MeasuredField({
  readOnly,
  emptyLabel,
  zeroLabel,
  value,
  validationError,
  formatted,
  children,
  ...field
}: QuantityFieldProps & {
  label: string;
  value: number | undefined;
  validationError?: string;
  formatted: ReactNode;
  children: ComponentProps<typeof FormField>["children"];
}) {
  if (readOnly) {
    return (
      <ReadOnlyField {...field}>
        <span className="tabular-nums">
          {value === undefined
            ? (emptyLabel ?? "—")
            : value === 0 && zeroLabel != null
              ? zeroLabel
              : formatted}
        </span>
      </ReadOnlyField>
    );
  }
  return (
    <FormField {...field} error={validationError}>
      {children}
    </FormField>
  );
}

export type ByteSizeFieldProps = ByteSizeInputProps & QuantityFieldProps;
export type DurationFieldProps = DurationInputProps & QuantityFieldProps;
export type UnitNumberFieldProps = LocalizedUnitInputProps & QuantityFieldProps;

export function ByteSizeField({
  readOnly,
  description,
  labelAction,
  emptyLabel,
  zeroLabel,
  className,
  hideLabel,
  "data-field-layout": layout,
  ...props
}: ByteSizeFieldProps) {
  const { i18n } = useTranslation();
  return (
    <MeasuredField
      {...{
        readOnly,
        description,
        labelAction,
        emptyLabel,
        zeroLabel,
        className,
        hideLabel,
      }}
      data-field-layout={layout}
      label={props.label}
      value={props.value}
      validationError={props.validationError}
      formatted={
        props.value === undefined
          ? null
          : formatBytes(
              props.value * (props.baseUnit === "mib" ? 1024 ** 2 : 1),
              i18n?.resolvedLanguage,
            )
      }
    >
      <ByteSizeInput {...props} />
    </MeasuredField>
  );
}

export function DurationField({
  readOnly,
  description,
  labelAction,
  emptyLabel,
  zeroLabel,
  className,
  hideLabel,
  "data-field-layout": layout,
  ...props
}: DurationFieldProps) {
  const { t, i18n } = useTranslation();
  return (
    <MeasuredField
      {...{
        readOnly,
        description,
        labelAction,
        emptyLabel,
        zeroLabel,
        className,
        hideLabel,
      }}
      data-field-layout={layout}
      label={props.label}
      value={props.value}
      validationError={props.validationError}
      formatted={
        props.value === undefined
          ? null
          : formatDurationHuman(
              props.value,
              props.baseUnit ?? "seconds",
              t,
              i18n?.resolvedLanguage,
            )
      }
    >
      <DurationInput {...props} />
    </MeasuredField>
  );
}

export function UnitNumberField({
  readOnly,
  description,
  labelAction,
  emptyLabel,
  zeroLabel,
  className,
  hideLabel,
  "data-field-layout": layout,
  ...props
}: UnitNumberFieldProps) {
  const { i18n } = useTranslation();
  return (
    <MeasuredField
      {...{
        readOnly,
        description,
        labelAction,
        emptyLabel,
        zeroLabel,
        className,
        hideLabel,
      }}
      data-field-layout={layout}
      label={props.label}
      value={props.value}
      validationError={props.validationError}
      formatted={
        props.value === undefined ? null : (
          <>
            {props.prefix}
            {formatCount(props.value, i18n?.resolvedLanguage)}
            {props.suffix && props.suffix !== "%" && " "}
            {props.suffix}
          </>
        )
      }
    >
      <UnitInput {...props} />
    </MeasuredField>
  );
}
