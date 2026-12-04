import {
  DisclosureSection,
  FormField,
  Select,
  SelectItem,
  SelectPopup,
  SelectTrigger,
  SelectValue,
} from "a13n-ui";
import type { ComponentProps } from "react";
import { useTranslation } from "react-i18next";
import { SchemaFields } from "../../shared/forms";
import { object } from "../../shared/forms/schema-definition";

export function AuthorizationFields(
  props: Pick<
    ComponentProps<typeof SchemaFields>,
    "schema" | "value" | "onChange"
  >,
) {
  const { schema, value, onChange } = props;
  const { t } = useTranslation();
  const { auth_config_id: field, ...properties } = object(schema.properties)
    ? schema.properties
    : {};
  if (!object(field) || !Array.isArray(field.oneOf))
    return <SchemaFields {...props} />;
  const choices = field.oneOf.flatMap((entry) => {
    if (
      !object(entry) ||
      typeof entry.const !== "string" ||
      typeof entry.title !== "string"
    )
      return [];
    const scopes = entry["x-permission-scopes"];
    return [
      {
        value: entry.const,
        label: t(entry.title),
        name:
          typeof entry["x-config-name"] === "string"
            ? entry["x-config-name"]
            : "",
        management:
          typeof entry.description === "string" ? t(entry.description) : "",
        scopes: Array.isArray(scopes)
          ? scopes.filter((s): s is string => typeof s === "string")
          : [],
      },
    ];
  });
  if (!choices.length) return <SchemaFields {...props} />;
  const selected = choices.find(
    (choice) => choice.value === (value.auth_config_id ?? field.default),
  );
  function optionText(choice: (typeof choices)[number]) {
    const peers = choices.filter((item) => item.label === choice.label);
    const name = peers.length > 1 ? choice.name : "";
    const duplicate = peers.some(
      (item) =>
        item.value !== choice.value &&
        item.name === choice.name &&
        item.management === choice.management,
    );
    const detail = [choice.management, name, duplicate && choice.value]
      .filter(Boolean)
      .join(" · ");
    return (
      <span className="grid min-w-0 gap-0.5 text-left">
        <span>{choice.label}</span>
        {detail && (
          <span
            className="truncate text-xs text-muted-foreground"
            title={detail}
          >
            {detail}
          </span>
        )}
      </span>
    );
  }
  return (
    <div className="grid min-w-0 gap-3">
      <Select
        items={choices}
        value={selected?.value ?? null}
        required={
          Array.isArray(schema.required) &&
          schema.required.includes("auth_config_id")
        }
        onValueChange={(next) => {
          if (next !== null) onChange({ ...value, auth_config_id: next });
        }}
      >
        <FormField label={t("Authorization method")}>
          <SelectTrigger className="min-w-0 py-1.5">
            <SelectValue placeholder={t("Select…")}>
              {selected ? optionText(selected) : undefined}
            </SelectValue>
          </SelectTrigger>
        </FormField>
        <SelectPopup className="w-(--anchor-width)">
          {choices.map((choice) => (
            <SelectItem key={choice.value} value={choice.value}>
              {optionText(choice)}
            </SelectItem>
          ))}
        </SelectPopup>
      </Select>
      {!!selected?.scopes.length && (
        <PermissionScopes key={selected.value} scopes={selected.scopes} />
      )}
      <SchemaFields {...props} schema={{ ...schema, properties }} />
    </div>
  );
}

function PermissionScopes({ scopes }: { scopes: string[] }) {
  const { t } = useTranslation();
  const groups: Record<"write" | "read" | "other", string[]> = {
    write: [],
    read: [],
    other: [],
  };
  for (const scope of scopes) {
    if (scope.endsWith(":write") || scope.startsWith("write:"))
      groups.write.push(scope);
    else if (scope.endsWith(":read") || scope.startsWith("read:"))
      groups.read.push(scope);
    else groups.other.push(scope);
  }
  function list(items: string[]) {
    return (
      <ul className="grid gap-1">
        {items.map((scope) => (
          <li key={scope}>
            <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-xs wrap-anywhere">
              {scope}
            </code>
          </li>
        ))}
      </ul>
    );
  }
  return (
    <DisclosureSection
      className="min-w-0 rounded-lg border border-border px-3 py-1"
      title={t("Permission scopes ({{total}})", { total: scopes.length })}
    >
      {groups.write.length > 0 && (
        <div className="grid gap-1.5">
          <span className="text-xs text-muted-foreground">
            {t("Write access ({{total}})", { total: groups.write.length })}
          </span>
          {list(groups.write)}
        </div>
      )}
      {groups.read.length > 0 && (
        <DisclosureSection
          title={t("Read access ({{total}})", { total: groups.read.length })}
        >
          {list(groups.read)}
        </DisclosureSection>
      )}
      {groups.other.length > 0 && (
        <DisclosureSection
          title={t("Other permissions ({{total}})", {
            total: groups.other.length,
          })}
        >
          {list(groups.other)}
        </DisclosureSection>
      )}
    </DisclosureSection>
  );
}
