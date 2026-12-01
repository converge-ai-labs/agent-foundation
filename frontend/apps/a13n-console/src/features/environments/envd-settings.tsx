import { Button, DisclosureSection, ReadOnlyField } from "a13n-ui";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  ByteSizeField,
  DurationField,
  UnitNumberField,
} from "../../shared/forms";
import { fieldSchema, object } from "../../shared/forms/schema-definition";
import { firstInvalidInput } from "../../shared/forms/validation";
import { humanize } from "../../shared/forms/labels";
import {
  formatBytes,
  formatCount,
  formatDurationHuman,
} from "../../shared/quantity";
import { ConfigurationGroup } from "./configuration-group";
import styles from "./environments.module.css";

const groups = [
  ["capacity", "Capacity"],
  ["sizes", "File and output sizes"],
  ["retention", "Retention and transfer cleanup"],
  ["deadlines", "Operation and startup deadlines"],
  ["lifecycle", "Session lifetime defaults"],
  ["protocol", "Protocol sizing"],
  ["other", "Additional settings"],
] as const;

// Session and device pairs follow EnvdLimits.RESERVATIONS. The remaining
// definitions are drawn from the provider schema, including its defaults.
const budgets = [
  [
    "Storage and output",
    [
      ["Output spool size", "max_spool_bytes", "max_device_spool_bytes"],
      ["Output spool objects", "max_spool_objects", "max_device_spool_objects"],
      [
        "Staged files size",
        "max_staged_file_bytes",
        "max_device_staged_file_bytes",
      ],
      [
        "Staged files objects",
        "max_staged_file_objects",
        "max_device_staged_file_objects",
      ],
    ],
  ],
  [
    "Execution",
    [
      [
        "Concurrent operations",
        "max_concurrent_operations",
        "max_device_concurrent_operations",
      ],
      ["Processes", "max_processes", "max_device_processes"],
      [
        "Concurrent file transfers",
        "max_concurrent_file_transfers",
        "max_device_file_transfers",
      ],
    ],
  ],
  [
    "Retained records",
    [
      [
        "Operation records",
        "max_operation_records",
        "max_device_operation_records",
      ],
      ["Process records", "max_process_records", "max_device_process_records"],
      [
        "File transfer records",
        "max_file_transfer_records",
        "max_device_file_transfer_records",
      ],
    ],
  ],
] as const;

const paired = new Set<string>(
  budgets.flatMap(([, rows]) =>
    rows.flatMap(([, session, device]) => [session, device]),
  ),
);

const number = (value: unknown) =>
  typeof value === "number" ? value : undefined;

/** Shared daemon configuration; provider resources and Session policy live elsewhere. */
export function EnvdSettings({
  schema,
  recipe,
  onChange,
  readOnly = false,
  checkInheritedLimits = true,
}: {
  schema: Record<string, unknown>;
  recipe: Record<string, unknown>;
  onChange: (recipe: Record<string, unknown>) => void;
  readOnly?: boolean;
  checkInheritedLimits?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const [openGroups, setOpenGroups] = useState<string[]>([]);
  const [resetVersions, setResetVersions] = useState<Record<string, number>>(
    {},
  );
  const rootProperties = object(schema.properties) ? schema.properties : {};
  if (!rootProperties.envd) return null;
  const settingsSchema = fieldSchema(rootProperties.envd, schema);
  const properties = object(settingsSchema.properties)
    ? settingsSchema.properties
    : {};
  const limitsSchema = fieldSchema(properties.limits, schema);
  const limitProperties = object(limitsSchema.properties)
    ? limitsSchema.properties
    : {};
  const settings = object(recipe.envd) ? recipe.envd : {};
  const limits = object(settings.limits) ? settings.limits : {};

  // Docker's established template fields remain fallbacks for omitted Envd overrides.
  const legacy: Record<string, unknown> = {};
  if (rootProperties.max_output_bytes_per_stream) {
    for (const key of [
      "max_file_bytes",
      "max_output_preview_bytes",
      "max_output_bytes_per_stream",
      "max_spool_bytes",
    ]) {
      legacy[key] =
        recipe[key] ?? fieldSchema(rootProperties[key], schema).default;
    }
    legacy.max_processes =
      recipe.max_concurrent_processes ??
      fieldSchema(rootProperties.max_concurrent_processes, schema).default;
  }

  const definitions = [
    ...Object.entries(limitProperties).map(([key, definition]) => ({
      key,
      definition,
      nested: true,
    })),
    ...Object.entries(properties)
      .filter(([key]) => key !== "limits")
      .map(([key, definition]) => ({ key, definition, nested: false })),
  ].map(({ key, definition, nested }) => {
    const field = fieldSchema(definition, schema);
    const unit = field["x-envd-unit"];
    const group =
      groups.find(([name]) => name === field["x-envd-group"])?.[0] ?? "other";
    const overrides = nested ? limits : settings;
    return {
      key,
      field,
      unit,
      group,
      nested,
      selected: number(overrides[key]),
      customized: Object.hasOwn(overrides, key),
      fallback: number((nested ? legacy[key] : undefined) ?? field.default),
    };
  });
  type Definition = (typeof definitions)[number];
  const byKey = new Map(
    definitions.filter(({ nested }) => nested).map((item) => [item.key, item]),
  );
  const errors = new Map<string, string[]>();

  function atMost(lower: string, upper: string, message: string, factor = 1) {
    const left = byKey.get(lower);
    const right = byKey.get(upper);
    const leftValue = left?.selected ?? left?.fallback;
    const rightValue = right?.selected ?? right?.fallback;
    if (
      leftValue === undefined ||
      rightValue === undefined ||
      leftValue * factor <= rightValue
    )
      return;
    const field = left?.customized || !right?.customized ? lower : upper;
    errors.set(field, [...(errors.get(field) ?? []), message]);
  }
  // Native Docker skips Envd limit validation unless a limits object is present.
  if (checkInheritedLimits || Object.hasOwn(settings, "limits")) {
    for (const [, rows] of budgets) {
      for (const [, session, device] of rows) {
        atMost(
          session,
          device,
          t("The per-session budget cannot exceed the device total."),
        );
      }
    }
    atMost(
      "max_processes",
      "max_process_records",
      t("Process records must cover all concurrent processes."),
    );
    atMost(
      "max_concurrent_file_transfers",
      "max_file_transfer_records",
      t("File transfer records must cover all concurrent transfers."),
    );
    atMost(
      "max_output_preview_bytes",
      "max_output_bytes_per_stream",
      t("The preview size cannot exceed the size per output stream."),
    );
    atMost(
      "max_output_bytes_per_stream",
      "max_spool_bytes",
      t("The spool must hold at least twice the size per output stream."),
      2,
    );
  }

  function update(changes: Definition[], value?: number) {
    const next = { ...settings };
    const nextLimits = { ...limits };
    for (const { nested, key } of changes) {
      const target = nested ? nextLimits : next;
      if (value === undefined) delete target[key];
      else target[key] = value;
    }
    if (Object.keys(nextLimits).length) next.limits = nextLimits;
    else delete next.limits;
    const draft = { ...recipe };
    if (Object.keys(next).length) draft.envd = next;
    else delete draft.envd;
    onChange(draft);
  }

  function fieldName({ nested, key }: Definition) {
    return `envd.${nested ? "limits." : ""}${key}`;
  }

  function reset(fields: Definition[]) {
    setResetVersions((current) => {
      const next = { ...current };
      for (const field of fields) {
        const name = fieldName(field);
        next[name] = (next[name] ?? 0) + 1;
      }
      return next;
    });
    update(fields);
  }

  function copy(key: string): [string, string | undefined] {
    switch (key) {
      case "max_sessions":
        return [t("Max sessions"), t("Total sessions the device can host.")];
      case "max_file_bytes":
        return [
          t("Maximum file size"),
          t("Largest file a session can transfer."),
        ];
      case "max_output_preview_bytes":
        return [
          t("Output preview size"),
          t("Output retained for an inline preview."),
        ];
      case "max_output_bytes_per_stream":
        return [
          t("Output size per stream"),
          t("Maximum retained output for each stdout or stderr stream."),
        ];
      case "operation_record_ttl_ms":
        return [
          t("Operation record retention"),
          t("How long completed operation records remain available."),
        ];
      case "file_transfer_record_ttl_ms":
        return [
          t("File transfer record retention"),
          t("How long completed file transfer records remain available."),
        ];
      case "file_transfer_idle_ttl_ms":
        return [
          t("Idle file transfer cleanup"),
          t("How long an inactive transfer can remain open."),
        ];
      case "max_file_transfer_duration_ms":
        return [
          t("File transfer deadline"),
          t("Maximum total time for a file transfer."),
        ];
      case "max_operation_duration_ms":
        return [
          t("Operation deadline"),
          t("Maximum time for an operation to complete."),
        ];
      case "vm_startup_timeout_ms":
        return [
          t("VM startup deadline"),
          t("Time allowed for the virtual machine to become ready."),
        ];
      case "computer_use_permission_timeout_ms":
        return [
          t("Computer use permission deadline"),
          t("Time allowed to grant computer use permission."),
        ];
      case "idle_timeout_ms":
        return [
          t("Idle session timeout"),
          t("How long an inactive session can remain open."),
        ];
      case "max_lifetime_ms":
        return [
          t("Maximum session lifetime"),
          t("Time a session can remain open, including while active."),
        ];
      case "max_request_bytes":
        return [
          t("Maximum request size"),
          t("Largest accepted protocol request."),
        ];
      case "max_response_bytes":
        return [
          t("Maximum response size"),
          t("Largest protocol response the device can send."),
        ];
      case "max_transfer_frame_bytes":
        return [
          t("Transfer frame size"),
          t("Largest frame used to transfer file data."),
        ];
      default:
        return [t(humanize(key.replace(/_(ms|bytes)$/, ""))), undefined];
    }
  }

  function setting(item: Definition, cellLabel?: string) {
    const { selected, customized, fallback, unit, field, key, nested } = item;
    const [label, description] = cellLabel ? [cellLabel, undefined] : copy(key);
    const layout = cellLabel ? "stacked" : "setting";
    if (readOnly) {
      const value = customized ? selected : fallback;
      const locale = i18n?.resolvedLanguage;
      const text =
        value === undefined
          ? t("No limit")
          : unit === "bytes"
            ? formatBytes(value, locale)
            : unit === "milliseconds"
              ? formatDurationHuman(value, "milliseconds", t, locale)
              : formatCount(value, locale);
      return (
        <ReadOnlyField
          data-field-layout={layout}
          hideLabel={!!cellLabel}
          label={label}
          description={description}
        >
          <span
            className={customized ? styles.customValue : styles.inheritedValue}
          >
            {text}
          </span>
          {customized && (
            <span className={styles.customMarker}>{t("Custom")}</span>
          )}
        </ReadOnlyField>
      );
    }
    const name = fieldName(item);
    const props = {
      key: `${name}:${resetVersions[name] ?? 0}`,
      name,
      label,
      description,
      hideLabel: !!cellLabel,
      "data-field-layout": layout as "stacked" | "setting",
      value: selected,
      defaultValue: customized && selected === undefined ? undefined : fallback,
      placeholder: fallback === undefined ? t("No limit") : undefined,
      min: number(field.minimum) ?? (number(field.exclusiveMinimum) ?? 0) + 1,
      max: Math.min(
        number(field.maximum) ?? Number.MAX_SAFE_INTEGER,
        Number.MAX_SAFE_INTEGER,
      ),
      validationError: nested ? errors.get(key)?.join(" ") : undefined,
      labelAction: !cellLabel && customized && (
        <Button
          variant="ghost"
          size="xs"
          type="button"
          onClick={() => reset([item])}
          aria-label={t("Reset {{label}}", { label })}
        >
          {t("Reset")}
        </Button>
      ),
      onValueChange: (value: number | undefined) => update([item], value),
    };
    const { key: controlKey, ...control } = props;
    if (unit === "bytes")
      return <ByteSizeField key={controlKey} {...control} />;
    if (unit === "milliseconds")
      return (
        <DurationField
          key={controlKey}
          baseUnit="milliseconds"
          defaultUnit={key === "max_lifetime_ms" ? "hr" : undefined}
          {...control}
        />
      );
    return <UnitNumberField key={controlKey} {...control} />;
  }

  function capacity() {
    const categoryRows = budgets
      .map(
        ([title, rows]) =>
          [
            title,
            rows.filter(
              ([, session, device]) => byKey.has(session) || byKey.has(device),
            ),
          ] as const,
      )
      .filter(([, rows]) => rows.length);
    if (!categoryRows.length) return null;
    const perSession = t("Per session");
    const deviceTotal = t("Device total");
    return (
      <table className={styles.envdBudget} role="table">
        <thead role="rowgroup">
          <tr role="row">
            <th role="columnheader" scope="col">
              {t("Budget")}
            </th>
            <th role="columnheader" scope="col">
              {perSession}
            </th>
            <th role="columnheader" scope="col">
              {deviceTotal}
            </th>
          </tr>
        </thead>
        {categoryRows.map(([category, rows]) => (
          <tbody key={category} role="rowgroup">
            <tr role="row" className={styles.envdCategory}>
              <th role="rowheader" colSpan={3} scope="rowgroup">
                {t(category)}
              </th>
            </tr>
            {rows.map(([name, session, device]) => (
              <tr key={session} role="row">
                <th role="rowheader" scope="row">
                  {t(name)}
                </th>
                {(
                  [
                    [session, perSession],
                    [device, deviceTotal],
                  ] as const
                ).map(([key, column]) => {
                  const item = byKey.get(key);
                  return (
                    <td key={key} role="cell">
                      <span
                        aria-hidden="true"
                        className={styles.envdColumnLabel}
                      >
                        {column}
                      </span>
                      {item
                        ? setting(
                            item,
                            t("{{budget}} — {{scope}}", {
                              budget: t(name),
                              scope: column,
                            }),
                          )
                        : "—"}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        ))}
      </table>
    );
  }

  return (
    <ConfigurationGroup
      title={t("Envd settings")}
      description={t(
        "Blank fields inherit runtime defaults. Only overrides are saved.",
      )}
    >
      <div className={styles.envdSettings}>
        {groups.map(([group, title]) => {
          const items = definitions.filter((item) => item.group === group);
          if (!items.length) return null;
          const customized = items.filter((item) => item.customized).length;
          const open = openGroups.includes(group);
          return (
            <DisclosureSection
              key={group}
              title={t(title)}
              summary={
                customized
                  ? t("{{count}} customized", { count: customized })
                  : t("Defaults")
              }
              actions={
                customized > 0 &&
                !readOnly && (
                  <Button
                    variant="ghost"
                    size="xs"
                    type="button"
                    aria-label={t("Reset {{label}}", { label: t(title) })}
                    onClick={() => reset(items)}
                  >
                    {t("Reset")}
                  </Button>
                )
              }
              keepMounted
              open={open}
              onOpenChange={(next) =>
                setOpenGroups((current) =>
                  next
                    ? [...current, group]
                    : current.filter((item) => item !== group),
                )
              }
              onInvalidCapture={(event) => {
                if (open) return;
                const input = event.target;
                setOpenGroups((current) =>
                  current.includes(group) ? current : [...current, group],
                );
                if (
                  input instanceof HTMLInputElement &&
                  firstInvalidInput(input.form) === input
                ) {
                  requestAnimationFrame(() => input.focus());
                }
              }}
            >
              <div className={styles.envdFields}>
                {group === "capacity" && (
                  <>
                    {items
                      .filter((item) => item.key === "max_sessions")
                      .map((item) => (
                        <div className={styles.envdRow} key={fieldName(item)}>
                          {setting(item)}
                        </div>
                      ))}
                    {capacity()}
                  </>
                )}
                {items
                  .filter(
                    ({ key, nested }) =>
                      group !== "capacity" ||
                      (key !== "max_sessions" && !(nested && paired.has(key))),
                  )
                  .map((item) => (
                    <div className={styles.envdRow} key={fieldName(item)}>
                      {setting(item)}
                    </div>
                  ))}
              </div>
            </DisclosureSection>
          );
        })}
      </div>
    </ConfigurationGroup>
  );
}
