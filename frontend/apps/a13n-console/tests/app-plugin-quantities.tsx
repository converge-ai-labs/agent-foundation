import {
  ByteSizeField,
  ByteSizeInput,
  DurationField,
  DurationInput,
  QuantityInput,
  UnitInput,
  UnitNumberField,
  formatBytes,
  formatCount,
  useState,
  type AppContribution,
} from "../src/app-plugins/bridge";

function Quantities() {
  const [bytes, setBytes] = useState<number>();
  const [seconds, setSeconds] = useState<number>();
  const [percent, setPercent] = useState<number>();
  const [pixels, setPixels] = useState<number>();
  const [items, setItems] = useState<number>();
  return (
    <>
      <ByteSizeInput
        label="Report capacity"
        value={bytes}
        onValueChange={setBytes}
      />
      <DurationInput
        label="Report delay"
        value={seconds}
        onValueChange={setSeconds}
        units={["s", "min"]}
      />
      <UnitNumberField
        label="Completion threshold"
        value={percent}
        onValueChange={setPercent}
        suffix="%"
      />
      <UnitInput
        label="Preview width"
        value={pixels}
        onValueChange={setPixels}
        suffix="px"
      />
      <QuantityInput<"items" | "dozens">
        label="Report items"
        options={[
          { unit: "items", label: "Items", short: "items" },
          { unit: "dozens", label: "Dozens", short: "doz" },
        ]}
        value={items}
        onValueChange={setItems}
        decompose={(value) => ({ unit: "items", amount: String(value) })}
        compose={(amount, unit) => {
          const value = Number(amount) * (unit === "dozens" ? 12 : 1);
          return Number.isSafeInteger(value)
            ? { valid: true, value, integer: true }
            : { valid: false, value: undefined, integer: false };
        }}
        format={(value, unit) =>
          formatCount(unit === "dozens" ? value / 12 : value, "en")
        }
      />
      <ByteSizeField
        readOnly
        label="Saved capacity"
        value={bytes}
        onValueChange={setBytes}
      />
      <DurationField
        readOnly
        label="Saved delay"
        value={seconds}
        onValueChange={setSeconds}
      />
      <output data-testid="quantities">
        {[
          formatBytes(bytes ?? 0, "en"),
          seconds ?? 0,
          percent ?? 0,
          pixels ?? 0,
          formatCount(items ?? 0, "en"),
        ].join(" / ")}
      </output>
    </>
  );
}

export const quantitiesPage = {
  id: "quantities",
  label: "Quantities",
  component: Quantities,
} satisfies NonNullable<AppContribution["pages"]>[number];
