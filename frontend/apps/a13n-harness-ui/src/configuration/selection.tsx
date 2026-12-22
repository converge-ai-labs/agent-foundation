import { type ReactNode, useId, useState } from "react";
import { Link } from "react-router";
import { CaretDown } from "@phosphor-icons/react";
import {
  Button,
  Checkbox,
  FormField,
  Input,
  Popover,
  PopoverPopup,
  PopoverTrigger,
  ScrollArea,
  SegmentedControl,
} from "a13n-ui";
import { useTranslation } from "../i18n";
import { SettingsRow } from "../shell/settings";
import styles from "./selection.module.css";

export type InheritedSelection =
  | { state: "loading" | "unavailable" }
  | {
      state: "resolved";
      ids: readonly string[];
      agent?: string;
      summary?: "default";
    };

type ResourceOption = { value: string; label: string; detail?: ReactNode };

export function ResourceMultiSelect({
  label,
  value,
  options,
  onChange,
  inherited,
  allowInherit = true,
  configureTo,
  loading = false,
  disabled = false,
}: {
  label: string;
  value: string[] | null | undefined;
  options: readonly ResourceOption[];
  onChange: (value: string[] | undefined) => void;
  inherited?: InheritedSelection;
  allowInherit?: boolean;
  configureTo: string;
  loading?: boolean;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  const id = useId();
  const [open, setOpen] = useState(false);
  const [editingEmpty, setEditingEmpty] = useState(false);
  const [search, setSearch] = useState("");
  const savedMode =
    value == null && allowInherit
      ? "default"
      : value?.length
        ? "custom"
        : "none";
  const mode = open && editingEmpty && !value?.length ? "custom" : savedMode;
  const inheritedIds = inherited?.state === "resolved" ? inherited.ids : [];
  const selected = mode === "default" ? inheritedIds : (value ?? []);
  const choices: ResourceOption[] = [
    ...options,
    ...selected
      .filter((item) => !options.some(({ value }) => value === item))
      .map((item) => ({
        value: item,
        label: t("{{id}} (unavailable)", { id: item }),
      })),
  ];
  const visible = choices.filter((option) =>
    `${option.label} ${option.value}`
      .toLocaleLowerCase()
      .includes(search.toLocaleLowerCase()),
  );
  const summaryIds = savedMode === "default" ? inheritedIds : (value ?? []);
  const items =
    summaryIds
      .map(
        (item) =>
          options.find(({ value }) => value === item)?.label ??
          t("{{id}} (unavailable)", { id: item }),
      )
      .join(", ") || t("None");
  const summary =
    savedMode === "default"
      ? inherited?.state === "resolved"
        ? inherited.summary === "default"
          ? t("Default ({{name}})", { name: items })
          : inherited.agent
            ? t("Inherited from {{agent}}: {{items}}", {
                agent: inherited.agent,
                items,
              })
            : t("Global default: {{items}}", { items })
        : inherited?.state === "loading"
          ? t("Loading defaults…")
          : t("Defaults unavailable")
      : savedMode === "custom"
        ? t("Custom ({{count}}): {{items}}", { count: selected.length, items })
        : t("None");
  return (
    <SettingsRow label={label} controlId={id}>
      <Popover
        open={open}
        onOpenChange={(open) => {
          setOpen(open);
          if (!open) {
            setEditingEmpty(false);
            setSearch("");
          }
        }}
      >
        <PopoverTrigger
          id={id}
          disabled={disabled}
          render={
            <Button
              variant="ghost"
              className={styles.trigger}
              data-mode={savedMode}
              aria-label={`${label}: ${summary}`}
            />
          }
        >
          <span>{summary}</span>
          <CaretDown aria-hidden />
        </PopoverTrigger>
        <PopoverPopup
          align="end"
          className={styles.popup}
          aria-label={t("{{label}} resources", { label })}
        >
          <fieldset disabled={disabled} className={styles.picker}>
            <SegmentedControl
              className={styles.modes}
              label={t("Selection mode")}
              value={mode}
              onValueChange={(next) => {
                if (next === mode) return;
                setEditingEmpty(next === "custom");
                if (next === "default") onChange(undefined);
                if (next === "none") onChange([]);
              }}
              options={[
                ...(allowInherit
                  ? [{ value: "default", label: t("Default") }]
                  : []),
                { value: "custom", label: t("Custom") },
                { value: "none", label: t("None") },
              ]}
            />
            {choices.length > 6 && (
              <FormField label={t("Find resources…")} hideLabel>
                <Input
                  type="search"
                  placeholder={t("Find resources…")}
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                />
              </FormField>
            )}
            {loading && !choices.length ? (
              <p role="status">{t("Loading resources…")}</p>
            ) : !choices.length ? (
              <p className={styles.empty}>
                {t("No configured resources.")}{" "}
                <Link to={configureTo}>{t("Configure resources")}</Link>
              </p>
            ) : !visible.length ? (
              <p>{t("No matching resources.")}</p>
            ) : (
              <ScrollArea autoHeight className={styles.list}>
                {visible.map((option) => (
                  <div key={option.value} className={styles.option}>
                    <label>
                      <Checkbox
                        disabled={disabled}
                        checked={selected.includes(option.value)}
                        onCheckedChange={(checked) => {
                          const next = checked
                            ? [...selected, option.value]
                            : selected.filter((item) => item !== option.value);
                          setEditingEmpty(next.length === 0);
                          onChange(next);
                        }}
                      />
                      <span>{option.label}</span>
                      {mode === "default" &&
                        selected.includes(option.value) && (
                          <small>{t("Inherited")}</small>
                        )}
                    </label>
                    {option.detail && <small>{option.detail}</small>}
                  </div>
                ))}
              </ScrollArea>
            )}
          </fieldset>
        </PopoverPopup>
      </Popover>
    </SettingsRow>
  );
}
