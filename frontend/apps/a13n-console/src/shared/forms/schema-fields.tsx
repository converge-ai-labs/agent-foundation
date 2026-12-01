import { Button, ChoiceField, FormField, Input, Textarea } from "a13n-ui";

import { useId, useState, type ReactNode } from "react";

import { useTranslation } from "react-i18next";
import {
  ByteSizeField,
  DurationField,
  UnitNumberField,
} from "./quantity-input";
import { SwitchField } from "./switch-field";
import styles from "./forms.module.css";
import {
  fieldSchema,
  matchingVariant,
  object,
  objectVariants,
} from "./schema-definition";
import { fieldLabel, humanize, translatedFieldLabel } from "./labels";
import { jsonValue } from "./validation";

/** An all-caps enum value (X_SMALL) reads as words too. */
function optionWords(value: string) {
  return humanize(value === value.toUpperCase() ? value.toLowerCase() : value);
}
function withoutUnit(label: string) {
  return (
    label
      .replace(
        /\s*(?:[（(](?:bytes?|mib|gb|seconds?|minutes?|milliseconds?|ms|字节|秒|分钟|毫秒|बाइट|बाइट्स|सेकंड|मिनट|मिलीसेकंड|जीबी)[）)]|\s+(?:bytes?|mib|gb|seconds?|minutes?|milliseconds?|ms))$/i,
        "",
      )
      .trim() || label
  );
}
function visible(
  field: Record<string, unknown>,
  values: Record<string, unknown>,
) {
  const condition = field["x-visible-when"];
  return (
    !object(condition) ||
    Object.entries(condition).every(
      ([name, expected]) => values[name] === expected,
    )
  );
}

/** Apply schema defaults and fixed values to the submitted object as well as the form. */
export function withSchemaValues(
  schema: Record<string, unknown>,
  value: Record<string, unknown>,
) {
  const variants = objectVariants(schema);
  if (variants.length)
    return withSchemaValues(
      variants[Math.max(0, matchingVariant(variants, value))],
      value,
    );
  const result = { ...value };
  if (object(schema.properties)) {
    for (const [key, definition] of Object.entries(schema.properties)) {
      const field = fieldSchema(definition, schema);
      if (Object.hasOwn(field, "const")) result[key] = field.const;
      else if (result[key] === undefined && Object.hasOwn(field, "default"))
        result[key] = field.default;
      if (field.type === "array" && Array.isArray(result[key])) {
        result[key] = result[key].map(
          (item) =>
            withSchemaValues(
              { properties: { item: field.items }, $defs: schema.$defs },
              { item },
            ).item,
        );
      }
      if (
        result[key] !== null &&
        field.type === "object" &&
        object(field.properties)
      ) {
        const nested = withSchemaValues(
          { ...field, $defs: schema.$defs },
          object(result[key]) ? result[key] : {},
        );
        if (Object.keys(nested).length || Object.hasOwn(result, key))
          result[key] = nested;
      }
    }
  }
  if (object(schema.properties))
    for (const [key, definition] of Object.entries(schema.properties)) {
      if (!visible(fieldSchema(definition, schema), result)) delete result[key];
    }
  return result;
}

/** Provider-owned JSON Schema drives ordinary fields; complex values retain a validated JSON input. */
export function SchemaFields({
  schema,
  value,
  onChange,
  secret = false,
  descriptions = true,
  readOnly = false,
  requireFields = true,
  autoFocus = false,
  labelAction,
}: {
  schema: Record<string, unknown>;
  value: Record<string, unknown>;
  onChange: (value: Record<string, unknown>) => void;
  secret?: boolean;
  descriptions?: boolean;
  readOnly?: boolean;
  /** A replacement draft requires its fields; a kept secret does not. */
  requireFields?: boolean;
  /** The first field is where a catalog step lands. */
  autoFocus?: boolean;
  /** Sits beside the first field's label, such as a link to the key page. */
  labelAction?: ReactNode;
}) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState(0);
  const translated = (title: string) => translatedFieldLabel(t, title);
  const variants = objectVariants(schema);
  if (variants.length) {
    const matching = matchingVariant(variants, value);
    const index =
      matching >= 0 ? matching : Math.min(selected, variants.length - 1);
    return (
      <div data-slot="schema-fields" className={styles.schemaFields}>
        <ChoiceField
          label={t("Authentication method")}
          value={String(index)}
          options={variants.map((variant, i) => ({
            value: String(i),
            label: t(String(variant.title ?? `Option ${i + 1}`)),
          }))}
          onValueChange={(next) => {
            setSelected(Number(next));
            onChange(withSchemaValues(variants[Number(next)], {}));
          }}
        />
        <SchemaFields
          key={index}
          schema={variants[index]}
          value={value}
          onChange={onChange}
          secret={secret}
          descriptions={descriptions}
          readOnly={readOnly}
          requireFields={requireFields}
          autoFocus={autoFocus}
          labelAction={labelAction}
        />
      </div>
    );
  }
  const properties = object(schema.properties) ? schema.properties : {};
  function change(key: string, next: unknown) {
    const draft = { ...value };
    if (next === undefined) delete draft[key];
    else draft[key] = next;
    onChange(draft);
  }
  return (
    <div data-slot="schema-fields" className={styles.schemaFields}>
      {Object.entries(properties).map(([key, definition], index) => {
        const field = fieldSchema(definition, schema),
          // A title is prose the console writes in sentence case; a bare key is
          // the schema's own name and stays as it is.
          label =
            typeof field.title === "string"
              ? translated(field.title)
              : translated(humanize(key)),
          first = index === 0,
          required =
            requireFields &&
            Array.isArray(schema.required) &&
            schema.required.includes(key);
        const current = Object.hasOwn(value, key) ? value[key] : field.default;
        const description =
          descriptions && typeof field.description === "string"
            ? t(field.description)
            : undefined;
        if (
          Object.hasOwn(field, "const") ||
          !visible(field, withSchemaValues(schema, value))
        )
          return null;
        const options = Array.isArray(field.oneOf)
          ? field.oneOf.flatMap((choice) =>
              object(choice) && typeof choice.const === "string"
                ? [
                    {
                      value: choice.const,
                      label:
                        typeof choice.title === "string"
                          ? t(choice.title)
                          : choice.const,
                    },
                  ]
                : [],
            )
          : Array.isArray(field.enum)
            ? field.enum.flatMap((item) =>
                typeof item === "string"
                  ? [{ value: item, label: translated(optionWords(item)) }]
                  : [],
              )
            : [];
        if (options.length)
          return (
            <ChoiceField
              key={key}
              placeholder={t("Select…")}
              value={typeof current === "string" ? current : undefined}
              className="min-w-0"
              required={required}
              onValueChange={(next) => change(key, next)}
              label={label}
              options={options}
              description={description}
            />
          );
        if (field.type === "array" && editableArrayItem(field.items, schema))
          return (
            <SchemaArrayField
              key={key}
              label={label}
              description={description}
              field={field}
              definitions={schema.$defs}
              value={Array.isArray(current) ? current : []}
              onChange={(next) => change(key, next)}
              secret={secret}
              descriptions={descriptions}
              requireFields={requireFields}
            />
          );
        if (field.type === "object" && object(field.properties)) {
          if (!Object.keys(field.properties).length) return null;
          return (
            <fieldset key={key} className={styles.schemaGroup}>
              {/* A nested object is a group named by its property; one field names itself. */}
              {Object.keys(field.properties).length > 1 && (
                <legend>{label}</legend>
              )}
              <SchemaFields
                schema={{ ...field, $defs: schema.$defs }}
                value={object(current) ? current : {}}
                onChange={(next) => change(key, next)}
                secret={secret}
                descriptions={descriptions}
                readOnly={readOnly}
                requireFields={requireFields}
                autoFocus={first && autoFocus}
                {...(first ? { labelAction } : {})}
              />
            </fieldset>
          );
        }
        if (field.type === "boolean")
          return (
            <SwitchField
              key={key}
              label={label}
              description={description}
              checked={current === true}
              onCheckedChange={(next) => change(key, next)}
            />
          );
        if (
          field.contentMediaType === "application/x-pem-file" ||
          field.format === "multiline"
        )
          return (
            <FormField key={key} label={label} description={description}>
              <Textarea
                autoComplete="off"
                spellCheck={false}
                rows={6}
                value={typeof current === "string" ? current : ""}
                onChange={(event) =>
                  change(key, event.target.value || undefined)
                }
                required={required}
              />
            </FormField>
          );
        if (field.type === "integer" || field.type === "number") {
          const hint = `${field.title ?? ""} ${field.description ?? ""}`;
          const bytes =
            field["x-envd-unit"] === "bytes" || key.endsWith("_bytes");
          const memoryMiB = key === "memory" && /\bMiB\b/i.test(hint);
          const baseUnit =
            field["x-envd-unit"] === "milliseconds" || key.endsWith("_ms")
              ? "milliseconds"
              : key.endsWith("_seconds") ||
                  key === "tolerationSeconds" ||
                  (key === "timeout" && /\bseconds?\b/i.test(hint))
                ? "seconds"
                : key.endsWith("_minutes")
                  ? "minutes"
                  : undefined;
          if (bytes || memoryMiB || key === "memory_gb" || baseUnit) {
            const title =
              typeof field.title === "string" ? field.title : humanize(key);
            const cleanTitle = withoutUnit(title);
            const cleanLabel = translated(cleanTitle);
            const minimum =
              typeof field.minimum === "number" ? field.minimum : undefined;
            const maximum =
              typeof field.maximum === "number" ? field.maximum : undefined;
            const exclusiveMin =
              typeof field.exclusiveMinimum === "number"
                ? field.exclusiveMinimum
                : undefined;
            const exclusiveMax =
              typeof field.exclusiveMaximum === "number"
                ? field.exclusiveMaximum
                : undefined;
            const integer = field.type === "integer";
            const props = {
              label:
                cleanLabel === fieldLabel(cleanTitle)
                  ? withoutUnit(label)
                  : cleanLabel,
              description,
              readOnly,
              labelAction: first ? labelAction : undefined,
              value: typeof current === "number" ? current : undefined,
              min:
                integer && exclusiveMin !== undefined
                  ? Math.max(minimum ?? -Infinity, Math.floor(exclusiveMin) + 1)
                  : minimum,
              max:
                integer && exclusiveMax !== undefined
                  ? Math.min(maximum ?? Infinity, Math.ceil(exclusiveMax) - 1)
                  : maximum,
              exclusiveMin: integer ? undefined : exclusiveMin,
              exclusiveMax: integer ? undefined : exclusiveMax,
              required,
              autoFocus: first && autoFocus,
              name: key,
              allowFloat: field.type === "number",
              onValueChange: (next: number | undefined) =>
                change(key, next ?? (field.default == null ? undefined : "")),
            };
            if (bytes || memoryMiB)
              return (
                <ByteSizeField
                  key={key}
                  {...props}
                  baseUnit={memoryMiB ? "mib" : "bytes"}
                  units={memoryMiB ? ["MiB", "GiB"] : undefined}
                />
              );
            if (baseUnit)
              return <DurationField key={key} {...props} baseUnit={baseUnit} />;
            return <UnitNumberField key={key} {...props} suffix="GB" />;
          }
        }
        if (["string", "number", "integer"].includes(String(field.type)))
          return (
            <FormField
              className={`min-w-0 w-full ${field.type === "string" ? "" : styles.short}`}
              label={label}
              description={description}
              labelAction={first ? labelAction : undefined}
              key={key}
            >
              <Input
                autoFocus={first && autoFocus}
                required={required}
                placeholder={
                  typeof field["x-placeholder"] === "string"
                    ? field["x-placeholder"]
                    : undefined
                }
                type={
                  field.type === "string" &&
                  (secret || field.format === "password")
                    ? "password"
                    : field.type === "string"
                      ? "text"
                      : "number"
                }
                name={key}
                autoComplete={
                  secret || field.format === "password" ? "new-password" : "off"
                }
                value={
                  typeof current === "string" || typeof current === "number"
                    ? current
                    : ""
                }
                onChange={(event) =>
                  change(
                    key,
                    event.target.value === ""
                      ? field.default == null
                        ? undefined
                        : ""
                      : field.type === "string"
                        ? event.target.value
                        : Number(event.target.value),
                  )
                }
                min={
                  typeof field.minimum === "number" ? field.minimum : undefined
                }
                max={
                  typeof field.maximum === "number" ? field.maximum : undefined
                }
                step={field.type === "integer" ? 1 : "any"}
              />
            </FormField>
          );
        return (
          <JsonField
            key={key}
            label={label}
            description={description}
            value={current}
            onChange={(next) => change(key, next)}
          />
        );
      })}
    </div>
  );
}
function editableArrayItem(
  item: unknown,
  root: Record<string, unknown>,
): boolean {
  const field = fieldSchema(item, root);
  // Alternative item types need an explicit selector, including a null choice.
  if (Array.isArray(field.anyOf) || Array.isArray(field.oneOf)) return false;
  return (
    ["string", "number", "integer", "boolean"].includes(String(field.type)) ||
    (field.type === "object" &&
      object(field.properties) &&
      Object.keys(field.properties).length > 0) ||
    (field.type === "array" && editableArrayItem(field.items, root))
  );
}

type ArrayRow = { id: number; value: unknown };

/** Stable row identities keep nested drafts attached to their item after removal. */
function SchemaArrayField({
  label,
  description,
  field,
  definitions,
  value,
  onChange,
  secret,
  descriptions,
  requireFields,
}: {
  label: string;
  description?: string;
  field: Record<string, unknown>;
  definitions: unknown;
  value: unknown[];
  onChange: (value: unknown[]) => void;
  secret: boolean;
  descriptions: boolean;
  requireFields: boolean;
}) {
  const { t } = useTranslation();
  const id = useId();
  const serialized = JSON.stringify(value);
  const [source, setSource] = useState(serialized);
  const [rows, setRows] = useState<ArrayRow[]>(() =>
    value.map((value, id) => ({ id, value })),
  );
  const [nextId, setNextId] = useState(rows.length);
  if (source !== serialized) {
    setSource(serialized);
    setRows(value.map((value, id) => ({ id, value })));
    setNextId(value.length);
  }
  const item = fieldSchema(field.items, { $defs: definitions });
  const itemSchema = {
    properties: { value: item },
    $defs: definitions,
    required:
      item.type === "string" && !(Number(item.minLength) > 0) ? [] : ["value"],
  };
  function update(next: ArrayRow[]) {
    setRows(next);
    const values = next.map((row) => row.value);
    setSource(JSON.stringify(values));
    onChange(values);
  }
  return (
    <fieldset
      className={styles.schemaArray}
      aria-describedby={description ? `${id}-help` : undefined}
    >
      <legend>{label}</legend>
      {description && (
        <p id={`${id}-help`} className={styles.arrayDescription}>
          {description}
        </p>
      )}
      {rows.map((row, index) => (
        <fieldset key={row.id} className={styles.arrayItem}>
          <legend>{t("Item {{number}}", { number: index + 1 })}</legend>
          <SchemaFields
            schema={
              item.type === "object"
                ? { ...item, $defs: definitions }
                : itemSchema
            }
            value={
              item.type === "object" && object(row.value)
                ? row.value
                : { value: row.value }
            }
            onChange={(next) =>
              update(
                rows.map((entry) =>
                  entry.id === row.id
                    ? {
                        ...entry,
                        value:
                          item.type === "object"
                            ? next
                            : item.type === "string"
                              ? (next.value ?? "")
                              : next.value,
                      }
                    : entry,
                ),
              )
            }
            secret={secret}
            descriptions={descriptions}
            requireFields={requireFields}
          />
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className={styles.arrayRemove}
            aria-label={t("Remove item {{number}}", { number: index + 1 })}
            disabled={
              typeof field.minItems === "number" &&
              rows.length <= field.minItems
            }
            onClick={() => update(rows.filter((entry) => entry.id !== row.id))}
          >
            {t("Remove")}
          </Button>
        </fieldset>
      ))}
      <Button
        type="button"
        variant="outline"
        size="sm"
        className={styles.arrayAdd}
        disabled={
          typeof field.maxItems === "number" && rows.length >= field.maxItems
        }
        onClick={() => {
          const initial = Object.hasOwn(item, "default")
            ? item.default
            : item.type === "object"
              ? {}
              : item.type === "array"
                ? []
                : item.type === "boolean"
                  ? false
                  : "";
          update([
            ...rows,
            {
              id: nextId,
              value: withSchemaValues(itemSchema, { value: initial }).value,
            },
          ]);
          setNextId(nextId + 1);
        }}
      >
        {t("Add item")}
      </Button>
    </fieldset>
  );
}

function JsonField({
  label,
  description,
  value,
  onChange,
}: {
  label: string;
  description?: string;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  const [text, setText] = useState(
      value === undefined ? "" : JSON.stringify(value, null, 2),
    ),
    [error, setError] = useState("");
  return (
    <FormField label={label} description={description} error={error}>
      <Textarea
        className={styles.code}
        rows={4}
        value={text}
        onChange={(event) => {
          setText(event.target.value);
          try {
            const value = event.target.value.trim()
              ? jsonValue(event.target.value)
              : undefined;
            event.target.setCustomValidity("");
            setError("");
            onChange(value);
          } catch (error) {
            const message =
              error instanceof Error ? error.message : "Invalid JSON";
            event.target.setCustomValidity(message);
            setError(message);
          }
        }}
      />
    </FormField>
  );
}
