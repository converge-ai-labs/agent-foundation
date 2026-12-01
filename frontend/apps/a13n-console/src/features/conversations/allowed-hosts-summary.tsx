import { ReadOnlyField } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { allowedHostsMode } from "./run-configuration";

export function AllowedHostsSummary({
  hosts,
  label,
  description,
}: {
  hosts: string[] | null | undefined;
  label: string;
  description?: string;
}) {
  const { t } = useTranslation();
  const mode = allowedHostsMode(hosts);
  return (
    <ReadOnlyField label={label} description={description} className="gap-1">
      {mode === "unrestricted" ? (
        t("Unrestricted")
      ) : mode === "deny-all" ? (
        t("Deny all")
      ) : (
        <ul role="list" className="grid gap-1">
          {hosts?.map((host) => (
            <li key={host}>
              <code className="font-mono text-xs break-all">{host}</code>
            </li>
          ))}
        </ul>
      )}
    </ReadOnlyField>
  );
}
