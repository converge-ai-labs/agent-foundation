import {
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type ComponentProps,
} from "react";
import {
  Select,
  SelectItem,
  SelectPopup,
  SelectTrigger,
} from "../components/select";
import { cn } from "../lib/utils";
import {
  composeNumber,
  formatCount,
  type ComposedQuantity,
  type QuantityParts,
} from "../lib/quantity";

type NumberControlProps = {
  label: string;
  value: number | undefined;
  onValueChange: (value: number | undefined) => void;
  /** Keep invalid edits local when the consumer applies changes immediately. */
  validValuesOnly?: boolean;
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
  className?: string;
  messages?: QuantityMessages;
  /** Restore a fixed-unit field on blur, or any field on Enter, after an invalid edit. */
  revertInvalidOnExit?: boolean;
  inputMode?: ComponentProps<"input">["inputMode"];
  step?: number | "any";
};

export type QuantityMessages = Partial<typeof defaults>;

const defaults = {
  number: "Enter a number.",
  exact: "Enter a number that can be stored exactly.",
  whole: "Enter an amount that converts to a whole number.",
  step: "Enter a number that matches the allowed step.",
  min: (bound: string) => `Enter at least ${bound}.`,
  max: (bound: string) => `Enter at most ${bound}.`,
  exclusiveMin: (bound: string) => `Enter more than ${bound}.`,
  exclusiveMax: (bound: string) => `Enter less than ${bound}.`,
};

export type QuantityUnitOption<U> = { unit: U; short: string; label: string };
export type QuantityInputProps<U extends string> = NumberControlProps & {
  options: readonly QuantityUnitOption<U>[];
  defaultUnit?: U;
  unitLabel?: string;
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
  className,
  messages,
  unitLabel = `${label} unit`,
  step = "any",
  value,
  onValueChange,
  validValuesOnly,
  revertInvalidOnExit,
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
  const copy = { ...defaults, ...messages };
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
  function newDraft(version: number) {
    const parts = fromValue();
    return {
      ...parts,
      initialAmount: parts.amount,
      badInput: false,
      stepMismatch: false,
      wire: value,
      version,
    };
  }
  const [draft, setDraft] = useState(() => newDraft(0));
  if (!Object.is(value, draft.wire)) setDraft(newDraft(draft.version + 1));
  const unit = draft.unit;
  const option = options.find((item) => item.unit === unit);

  function bound(value: number) {
    const { unit } = decompose(value);
    const short = options.find((option) => option.unit === unit)?.short;
    const amount = format(value, unit);
    const affix = short || suffix;
    return `${typeof prefix === "string" ? prefix : ""}${amount}${typeof affix === "string" ? `${affix === "%" ? "" : " "}${affix}` : ""}`;
  }

  function localError(
    amount: string,
    result: ComposedQuantity,
    badInput: boolean,
    stepMismatch: boolean,
  ) {
    if (badInput) return copy.number;
    if (amount === "") return required ? copy.number : "";
    if (!result.valid) return copy.exact;
    if (!allowFloat && !result.integer) return copy.whole;
    if (min !== undefined && result.value < min) return copy.min(bound(min));
    if (max !== undefined && result.value > max) return copy.max(bound(max));
    if (exclusiveMin !== undefined && result.value <= exclusiveMin)
      return copy.exclusiveMin(bound(exclusiveMin));
    if (exclusiveMax !== undefined && result.value >= exclusiveMax)
      return copy.exclusiveMax(bound(exclusiveMax));
    return stepMismatch ? copy.step : "";
  }

  const problem = localError(
    draft.amount,
    compose(draft.amount, unit),
    draft.badInput,
    draft.stepMismatch,
  );
  const message = problem || validationError || "";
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
    const stepMismatch = input.current?.validity.stepMismatch ?? false;
    const problem = localError(amount, result, badInput, stepMismatch);
    const next =
      badInput || (validValuesOnly && problem)
        ? draft.wire
        : amount === ""
          ? undefined
          : result.valid
            ? result.value
            : draft.wire;
    input.current?.setCustomValidity(problem || validationError || "");
    setDraft({
      ...draft,
      unit: nextUnit,
      amount,
      badInput,
      stepMismatch,
      wire: next,
    });
    if (!Object.is(next, draft.wire)) onValueChange(next);
  }

  function revertInvalid(control: HTMLInputElement) {
    if (!revertInvalidOnExit || !problem) return;
    const next = fromValue();
    control.value = next.amount;
    setDraft({
      ...draft,
      ...next,
      badInput: false,
      stepMismatch: false,
      wire: value,
    });
  }

  return (
    <div
      data-slot="quantity-control"
      className={cn(
        "relative flex h-9 w-full min-w-0 items-center rounded-lg border border-input bg-background text-base text-foreground ring-ring/16 hover:not-has-[:focus-visible,:disabled,[aria-invalid]]:border-foreground/20 has-focus-visible:border-ring has-focus-visible:ring-1 has-aria-invalid:border-destructive/36 has-focus-visible:has-aria-invalid:border-destructive/64 has-focus-visible:has-aria-invalid:ring-destructive/16 has-disabled:opacity-64 sm:h-8 sm:text-sm dark:bg-input/32 dark:has-aria-invalid:ring-destructive/24",
        className,
      )}
      data-invalid={!!message || inputProps["aria-invalid"] || undefined}
    >
      {prefix && (
        <span className="ps-2.5 whitespace-nowrap text-muted-foreground">
          {prefix}
        </span>
      )}
      <input
        key={draft.version}
        ref={input}
        {...inputProps}
        aria-label={label}
        aria-invalid={!!message || inputProps["aria-invalid"] || undefined}
        aria-describedby={
          [inputProps["aria-describedby"], problem && messageId]
            .filter(Boolean)
            .join(" ") || undefined
        }
        className="w-0 min-w-0 flex-1 self-stretch bg-transparent px-2.5 tabular-nums outline-none placeholder:text-muted-foreground/72 [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:m-0 [&::-webkit-outer-spin-button]:m-0"
        type="number"
        min={options.length === 0 ? min : undefined}
        max={options.length === 0 ? max : undefined}
        step={step}
        disabled={disabled}
        required={required}
        defaultValue={draft.initialAmount}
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
        onBlur={
          options.length === 0
            ? (event) => revertInvalid(event.currentTarget)
            : undefined
        }
        onKeyDown={(event) => {
          if (event.key === "Enter" && revertInvalidOnExit && problem) {
            event.preventDefault();
            revertInvalid(event.currentTarget);
          }
        }}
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
            aria-label={unitLabel}
            className="h-full min-h-0 w-auto min-w-0 gap-1 rounded-none rounded-e-[7px] border-0 border-s border-border/60 bg-transparent px-2 font-medium text-muted-foreground ring-0 hover:bg-accent hover:text-foreground focus-visible:border-border/60 focus-visible:ring-0 data-disabled:opacity-100 sm:min-h-0 dark:bg-transparent dark:hover:bg-accent"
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
          <span className="pe-2.5 whitespace-nowrap text-muted-foreground">
            {option?.short || suffix}
          </span>
        )
      )}
      {problem && (
        <span id={messageId} className="sr-only">
          {problem}
        </span>
      )}
    </div>
  );
}

export type UnitInputProps = NumberControlProps & {
  prefix?: ReactNode;
  suffix?: ReactNode;
  locale?: string;
};

export function UnitInput({ locale, ...props }: UnitInputProps) {
  return (
    <QuantityInput
      {...props}
      options={[]}
      decompose={(raw) => ({ amount: String(raw), unit: "" })}
      compose={composeNumber}
      format={(raw) => formatCount(raw, locale)}
    />
  );
}
