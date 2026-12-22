import { useState, type ReactNode } from "react";
import { Button, Input, Switch } from "a13n-ui";
import { Plus, X } from "@phosphor-icons/react";
import { useTranslation } from "../i18n";
import { SettingsChoice, SettingsRow } from "../shell/settings";
import styles from "./option-fields.module.css";

function Entries({
  label,
  children,
  add,
  disabled,
}: {
  label: string;
  children: ReactNode[];
  add: () => void;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div>
      <SettingsRow label={label}>
        <Button
          className={styles.add}
          size="sm"
          variant="ghost"
          disabled={disabled}
          onClick={add}
          aria-label={t("Add {{resource}}", { resource: label })}
        >
          <Plus />
          {t("Add")}
        </Button>
      </SettingsRow>
      {children.length > 0 && <div className={styles.entries}>{children}</div>}
    </div>
  );
}
function Entry({
  name,
  children,
  remove,
}: {
  name: string;
  children: ReactNode;
  remove: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className={styles.line}>
      {children}
      <Button
        variant="ghost"
        size="icon"
        aria-label={t("Remove {{name}}", { name })}
        onClick={remove}
      >
        <X />
      </Button>
    </div>
  );
}
export function StringList({
  label,
  values = [],
  onChange,
  allowEmpty = false,
}: {
  label: string;
  values?: string[];
  onChange: (values: string[]) => void;
  allowEmpty?: boolean;
}) {
  return (
    <Entries label={label} add={() => onChange([...values, ""])}>
      {values.map((value, i) => (
        <Entry
          key={i}
          name={`${label} ${i + 1}`}
          remove={() => onChange(values.filter((_, index) => index !== i))}
        >
          <Input
            aria-label={`${label} ${i + 1}`}
            data-option
            required={!allowEmpty}
            value={value}
            onChange={(e) => onChange(values.with(i, e.target.value))}
          />
        </Entry>
      ))}
    </Entries>
  );
}

export function MappingFields<T>({
  label,
  values = {},
  onChange,
  initial,
  render,
  locked,
}: {
  label: string;
  values?: Record<string, T>;
  onChange: (values: Record<string, T>) => void;
  initial: T;
  render: (value: T, set: (value: T) => void, key: string) => ReactNode;
  locked?: (value: T) => boolean;
}) {
  const { t } = useTranslation();
  const entries = Object.entries(values);
  return (
    <Entries
      label={label}
      disabled={Object.hasOwn(values, "")}
      add={() => onChange({ ...values, "": initial })}
    >
      {entries.map(([key, value], i) => (
        <Entry
          key={i}
          name={key || label}
          remove={() =>
            onChange(
              Object.fromEntries(entries.filter(([name]) => name !== key)),
            )
          }
        >
          <div className={styles.pair}>
            <Input
              data-option
              required
              aria-label={`${label} · ${t("Key")} ${i + 1}`}
              placeholder={t("Key")}
              value={key}
              disabled={locked?.(value)}
              onChange={(e) => {
                const name = e.target.value;
                if (name !== key && Object.hasOwn(values, name)) return;
                onChange(Object.fromEntries(entries.with(i, [name, value])));
              }}
            />
            <div className={styles.value}>
              {render(
                value,
                (next) => onChange({ ...values, [key]: next }),
                key,
              )}
            </div>
          </div>
        </Entry>
      ))}
    </Entries>
  );
}

function OptionValue({
  name,
  value,
  set,
}: {
  name: string;
  value: unknown;
  set: (value: unknown) => void;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<{
    text: string;
    source: string;
    type: "json" | "number";
  }>();
  const source = JSON.stringify(value);
  const active = draft?.source === source ? draft : undefined;
  const type =
    active?.type ?? (typeof value === "object" ? "json" : typeof value);
  return (
    <>
      <SettingsChoice
        label={t("Value type")}
        hideLabel
        options={[
          { value: "string", label: t("Text") },
          { value: "boolean", label: t("Boolean") },
          { value: "number", label: t("Number") },
          { value: "json", label: "JSON" },
        ]}
        value={type}
        onValueChange={(kind) => {
          setDraft(undefined);
          set(
            kind === "boolean"
              ? true
              : kind === "number"
                ? 0
                : kind === "json"
                  ? {}
                  : "",
          );
        }}
      />
      {type === "boolean" ? (
        <Switch
          aria-label={name || t("Value")}
          checked={value === true}
          onCheckedChange={set}
        />
      ) : (
        <Input
          key={type}
          aria-label={name || t("Value")}
          data-option
          required={type !== "string"}
          type={type === "number" ? "number" : "text"}
          step="any"
          value={active?.text ?? (type === "json" ? source : String(value))}
          onChange={(e) => {
            const text = e.target.value;
            if (type === "json") {
              try {
                const parsed = JSON.parse(text);
                setDraft({ text, source: JSON.stringify(parsed), type });
                e.target.setCustomValidity("");
                set(parsed);
              } catch {
                setDraft({ text, source, type });
                e.target.setCustomValidity(t("Invalid JSON"));
              }
            } else if (type === "number") {
              setDraft(text === "" ? { text, source, type } : undefined);
              if (text !== "") set(Number(text));
            } else set(text);
          }}
        />
      )}
    </>
  );
}
export function OptionFields({
  label,
  values,
  onChange,
  kind = "mixed",
}: {
  label: string;
  values?: Record<string, unknown>;
  onChange: (values: Record<string, unknown>) => void;
  kind?: "mixed" | "boolean" | "string";
}) {
  const { t } = useTranslation();
  return (
    <MappingFields
      label={label}
      values={values}
      initial={kind === "boolean" ? true : ""}
      onChange={onChange}
      render={(value, set, key) =>
        kind === "boolean" ? (
          <Switch
            aria-label={key || label}
            checked={value === true}
            onCheckedChange={set}
          />
        ) : kind === "string" ? (
          <Input
            aria-label={key || t("Value")}
            value={String(value)}
            onChange={(e) => set(e.target.value)}
          />
        ) : (
          <OptionValue key={key} name={key} value={value} set={set} />
        )
      }
    />
  );
}
