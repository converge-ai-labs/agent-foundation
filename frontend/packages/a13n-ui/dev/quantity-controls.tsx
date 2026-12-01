import { useState } from "react";
import {
  FormField,
  QuantityInput,
  UnitInput,
  availableByteUnits,
  bytePlaceholder,
  composeBytes,
  composeDuration,
  decomposeBytes,
  decomposeDuration,
  durationPlaceholder,
  formatBytes,
  parseByteInput,
  parseDurationInput,
  type QuantityUnitOption,
  type DurationUnit,
} from "../src";
import type { Translate } from "./showcase";

export function QuantityControls({ t }: { t: Translate }) {
  const [capacity, setCapacity] = useState<number>();
  const [timeout, setTimeout] = useState<number>();
  const [threshold, setThreshold] = useState<number | undefined>(90);
  const [budget, setBudget] = useState<number | undefined>(12.5);
  const initialCapacity = 4 * 1024 ** 3;
  const allowed = availableByteUnits("bytes", {
    defaultValue: initialCapacity,
  });
  const durations: QuantityUnitOption<DurationUnit>[] = [
    { unit: "s", label: t("Seconds", "秒"), short: t("s", "秒") },
    { unit: "min", label: t("Minutes", "分钟"), short: t("min", "分钟") },
  ];
  const capacityLabel = t("Storage limit", "存储上限");
  const delayLabel = t("Retry delay", "重试延迟");
  const thresholdLabel = t("Completion threshold", "完成阈值");
  const budgetLabel = t("Priority budget", "优先处理预算");
  const timeoutError =
    timeout !== undefined && timeout > 300
      ? t("Use 5 minutes or less.", "请输入不超过 5 分钟的时长。")
      : undefined;
  return (
    <section id="measured-values" className="flex flex-col gap-4 scroll-mt-4">
      <div>
        <h2 className="font-medium">{t("Measured values", "带单位的数值")}</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          {t(
            "Try pasting 512 MiB or 10m. Switch units to reinterpret the amount.",
            "试着粘贴 512 MiB 或 10m。切换单位以重新解释当前数值。",
          )}
        </p>
      </div>
      <div className="grid gap-x-5 gap-y-4 rounded-xl border border-border p-4 sm:grid-cols-2">
        <FormField
          label={capacityLabel}
          description={t(
            `Effective: ${formatBytes(capacity ?? initialCapacity)}`,
            `实际值：${formatBytes(capacity ?? initialCapacity)}`,
          )}
        >
          <QuantityInput
            label={capacityLabel}
            options={allowed.map((unit) => ({
              unit,
              short: unit,
              label: unit,
            }))}
            decompose={(wire) => decomposeBytes(wire, "bytes", allowed)}
            compose={(amount, unit) => composeBytes(amount, unit, "bytes")}
            format={(wire, unit) => bytePlaceholder(wire, "bytes", unit)}
            parse={parseByteInput}
            defaultValue={initialCapacity}
            value={capacity}
            onValueChange={setCapacity}
          />
        </FormField>
        <FormField
          label={delayLabel}
          description={t("Between attempts", "两次尝试之间")}
          error={timeoutError}
        >
          <QuantityInput
            label={delayLabel}
            unitLabel={t("Retry delay unit", "重试延迟的单位")}
            options={durations}
            decompose={(wire) =>
              decomposeDuration(wire, "seconds", ["s", "min"])
            }
            compose={(amount, unit) => composeDuration(amount, unit, "seconds")}
            format={(wire, unit) => durationPlaceholder(wire, "seconds", unit)}
            parse={parseDurationInput}
            messages={{
              max: (bound) =>
                t(`Use ${bound} or less.`, `请输入不超过 ${bound} 的时长。`),
            }}
            min={0}
            max={300}
            defaultUnit="min"
            value={timeout}
            onValueChange={setTimeout}
            validationError={timeoutError}
            placeholder="2"
          />
        </FormField>
        <FormField label={thresholdLabel}>
          <UnitInput
            label={thresholdLabel}
            value={threshold}
            onValueChange={setThreshold}
            min={0}
            max={100}
            suffix="%"
            className="w-24 max-w-full"
          />
        </FormField>
        <FormField label={budgetLabel}>
          <UnitInput
            label={budgetLabel}
            value={budget}
            onValueChange={setBudget}
            min={0}
            allowFloat
            prefix="$"
          />
        </FormField>
        <FormField label={t("Fixed text size", "固定字号")}>
          <UnitInput
            label={t("Fixed text size", "固定字号")}
            value={14}
            onValueChange={() => {}}
            suffix="px"
            disabled
            className="w-20 max-w-full"
          />
        </FormField>
      </div>
    </section>
  );
}
