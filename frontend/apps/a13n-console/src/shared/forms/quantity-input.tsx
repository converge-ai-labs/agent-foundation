import {
  FormField,
  ReadOnlyField,
  Select,
  SelectItem,
  SelectPopup,
  SelectTrigger,
} from "a13n-ui";
import {
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ComponentProps,
  type ReactNode,
} from "react";
import { useTranslation } from "react-i18next";
import {
  availableByteUnits,
  availableDurationUnits,
  bytePlaceholder,
  composeBytes,
  composeDuration,
  composeNumber,
  decomposeBytes,
  decomposeDuration,
  durationPlaceholder,
  formatBytes,
  formatCount,
  formatDurationHuman,
  parseByteInput,
  parseDurationInput,
  type ByteBase,
  type ByteUnit,
  type ComposedQuantity,
  type DurationBase,
  type DurationUnit,
  type QuantityParts,
} from "../quantity";
import styles from "./quantity-input.module.css";

type NumberControlProps = {
  label: string;
  value: number | undefined;
  onValueChange: (value: number | undefined) => void;
  defaultValue?: number;
  placeholder?: string;
  min?: number;
  max?: number;
  exclusiveMin?: number;
  exclusiveMax?: number;
  allowFloat?: boolean;
  required?: boolean;
  autoFocus?: boolean;
  disabled?: boolean;
  validationError?: string;
  id?: string;
  name?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean;
};

type UnitOption<U> = { unit: U; short: string; label: string };
type QuantityInputProps<U extends string> = NumberControlProps & {
  options: readonly UnitOption<U>[];
  defaultUnit?: U;
  decompose: (value: number) => QuantityParts<U>;
  compose: (amount: string, unit: U) => ComposedQuantity;
  format: (value: number, unit: U) => string;
  parse?: (text: string) => QuantityParts<U> | undefined;
  prefix?: ReactNode;
  suffix?: ReactNode;
};

/** One number and its unit; only wire values leave this control. */
export function QuantityInput<U extends string>({
  label,
  value,
  onValueChange,
  defaultValue,
  defaultUnit,
  placeholder,
  min,
  max,
  exclusiveMin,
  exclusiveMax,
  required,
  disabled,
  allowFloat,
  validationError,
  options,
  decompose,
  compose,
  format,
  parse,
  prefix,
  suffix,
  ...inputProps
}: QuantityInputProps<U>) {
  const { t } = useTranslation();
  const input = useRef<HTMLInputElement>(null);
  function fromValue() {
    const initial = value ?? defaultValue;
    if (initial === undefined)
      return {
        unit:
          defaultUnit !== undefined &&
          options.some(({ unit }) => unit === defaultUnit)
            ? defaultUnit
            : decompose(min !== undefined && min > 0 ? min : 0).unit,
        amount: "",
      };
    const parts = decompose(initial);
    return {
      unit: parts.unit,
      amount: value === undefined ? "" : parts.amount,
    };
  }
  const [draft, setDraft] = useState(() => ({
    ...fromValue(),
    badInput: false,
    wire: value,
    version: 0,
  }));
  if (!Object.is(value, draft.wire)) {
    setDraft({
      ...fromValue(),
      badInput: false,
      wire: value,
      version: draft.version + 1,
    });
  }
  const unit = draft.unit;
  const option = options.find((item) => item.unit === unit);

  function bound(value: number) {
    const { unit } = decompose(value);
    const short = options.find((option) => option.unit === unit)?.short;
    const amount = format(value, unit);
    const affix = short || suffix;
    return `${typeof prefix === "string" ? prefix : ""}${amount}${typeof affix === "string" ? `${affix === "%" ? "" : " "}${affix}` : ""}`;
  }

  function error(amount: string, activeUnit: U, badInput: boolean) {
    if (badInput) return t("Enter a number.");
    if (amount === "")
      return validationError ?? (required ? t("Enter a number.") : "");
    const result = compose(amount, activeUnit);
    if (!result.valid) return t("Enter a number that can be stored exactly.");
    if (!allowFloat && !result.integer)
      return t("Enter an amount that converts to a whole number.");
    if (min !== undefined && result.value < min)
      return t("Enter at least {{minimum}}.", { minimum: bound(min) });
    if (max !== undefined && result.value > max)
      return t("Enter at most {{maximum}}.", { maximum: bound(max) });
    if (exclusiveMin !== undefined && result.value <= exclusiveMin)
      return t("Enter more than {{minimum}}.", {
        minimum: bound(exclusiveMin),
      });
    if (exclusiveMax !== undefined && result.value >= exclusiveMax)
      return t("Enter less than {{maximum}}.", {
        maximum: bound(exclusiveMax),
      });
    return validationError ?? "";
  }

  const message = error(draft.amount, unit, draft.badInput);
  const messageId = useId();
  useLayoutEffect(() => {
    input.current?.setCustomValidity(message);
  }, [message, draft.version]);
  // A passive wheel listener may blur the focused number control, but must
  // not block the dialog's normal scroll.
  useLayoutEffect(() => {
    const control = input.current;
    const guard = () => {
      if (document.activeElement === control) control?.blur();
    };
    control?.addEventListener("wheel", guard, { passive: true });
    return () => control?.removeEventListener("wheel", guard);
  }, [draft.version]);

  function update(amount: string, nextUnit: U, badInput = false) {
    const result = compose(amount, nextUnit);
    const next =
      !badInput && amount === ""
        ? undefined
        : result.valid
          ? result.value
          : draft.wire;
    input.current?.setCustomValidity(error(amount, nextUnit, badInput));
    setDraft({ ...draft, unit: nextUnit, amount, badInput, wire: next });
    if (!Object.is(next, draft.wire)) onValueChange(next);
  }

  return (
    <div
      data-slot="quantity-control"
      className={styles.control}
      data-invalid={!!message || inputProps["aria-invalid"] || undefined}
    >
      {prefix && <span className={styles.prefix}>{prefix}</span>}
      <input
        key={draft.version}
        ref={input}
        {...inputProps}
        aria-label={label}
        aria-invalid={!!message || inputProps["aria-invalid"] || undefined}
        aria-describedby={
          [
            inputProps["aria-describedby"],
            message && !validationError && messageId,
          ]
            .filter(Boolean)
            .join(" ") || undefined
        }
        className={styles.amount}
        type="number"
        step="any"
        disabled={disabled}
        required={required}
        defaultValue={draft.amount}
        placeholder={
          defaultValue === undefined ? placeholder : format(defaultValue, unit)
        }
        // React onChange deduplicates by value, but badInput can change while
        // the browser exposes the same empty value for incomplete drafts.
        onInput={(event) =>
          update(
            event.currentTarget.value,
            unit,
            event.currentTarget.validity.badInput,
          )
        }
        onPaste={(event) => {
          const parts = parse?.(event.clipboardData.getData("text"));
          if (!parts || !options.some((item) => item.unit === parts.unit))
            return;
          event.preventDefault();
          event.currentTarget.value = parts.amount
            .replace(/^\+/, "")
            .replace(/\.$/, "");
          update(event.currentTarget.value, parts.unit);
        }}
      />
      {options.length > 1 ? (
        <Select
          value={unit}
          disabled={disabled}
          onValueChange={(next) => {
            if (next !== null) update(draft.amount, next, draft.badInput);
          }}
        >
          <SelectTrigger
            aria-labelledby={undefined}
            aria-label={t("{{label}} unit", { label })}
            className={styles.picker}
          >
            <span>{option?.short}</span>
          </SelectTrigger>
          <SelectPopup alignItemWithTrigger={false}>
            {options.map((item) => (
              <SelectItem key={item.unit} value={item.unit}>
                {item.label}
              </SelectItem>
            ))}
          </SelectPopup>
        </Select>
      ) : (
        (option?.short || suffix) && (
          <span className={styles.suffix}>{option?.short || suffix}</span>
        )
      )}
      {message && !validationError && (
        <span id={messageId} className="sr-only">
          {message}
        </span>
      )}
    </div>
  );
}

export type ByteSizeInputProps = NumberControlProps & {
  baseUnit?: ByteBase;
  defaultUnit?: ByteUnit;
  units?: readonly ByteUnit[];
};

export function ByteSizeInput({
  baseUnit = "bytes",
  units,
  ...props
}: ByteSizeInputProps) {
  const { i18n } = useTranslation();
  const allowed = availableByteUnits(baseUnit, props, units);
  return (
    <QuantityInput
      {...props}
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

export type DurationInputProps = NumberControlProps & {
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

export type UnitInputProps = NumberControlProps & {
  prefix?: ReactNode;
  suffix?: ReactNode;
};

export function UnitInput(props: UnitInputProps) {
  const { i18n } = useTranslation();
  return (
    <QuantityInput
      {...props}
      options={[]}
      decompose={(raw) => ({ amount: String(raw), unit: "" })}
      compose={composeNumber}
      format={(raw) => formatCount(raw, i18n?.resolvedLanguage)}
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
}: ByteSizeInputProps & QuantityFieldProps) {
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
}: DurationInputProps & QuantityFieldProps) {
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
}: UnitInputProps & QuantityFieldProps) {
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
