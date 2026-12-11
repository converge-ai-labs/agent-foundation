import { Button } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { ListRow } from "../../../shared/collection";
import { SkillIcon } from "../../skills/source";

/** Bound instructions share the selected Skills list without a separate toggle. */
export function BuiltinSkillRows({
  names,
  readOnly = false,
  summarize,
  onConfigure,
}: {
  names: readonly string[];
  readOnly?: boolean;
  summarize?: (name: string) => string | null;
  onConfigure?: (name: string, trigger: HTMLButtonElement) => void;
}) {
  const { t } = useTranslation();
  return names.map((name) => {
    const baseDescription =
      name === "platform-operations"
        ? t("Included automatically with enabled platform tools.")
        : undefined;
    const summary = summarize?.(name);
    const secondary = [summary, baseDescription].filter(Boolean).join(" · ");
    return (
      <ListRow
        key={name}
        icon={<SkillIcon />}
        name={name}
        secondary={secondary || undefined}
        actions={
          onConfigure &&
          (!readOnly || summary) && (
            <Button
              type="button"
              variant="outline"
              size="xs"
              onClick={(event) => onConfigure(name, event.currentTarget)}
            >
              {readOnly ? t("View") : t("Configure")}
            </Button>
          )
        }
      />
    );
  });
}
