import {
  PencilSimpleIcon,
  StarIcon,
  WarningIcon,
  XIcon,
} from "@phosphor-icons/react";
import type { ReactNode } from "react";
import { Badge } from "../components/badge";
import { Button } from "../components/button";

export interface ResourcePolicyRow {
  id: string;
  name: string;
  icon: ReactNode;
  metadata?: ReactNode;
  description?: string;
  unavailable?: boolean;
  isDefault?: boolean;
  onToggleDefault?: () => void;
  onEditDescription?: () => void;
  onRemove?: () => void;
}

export interface ResourcePolicyLabels {
  defaultBadge: string;
  missingDescription: string;
  unavailable: string;
  setDefault: (name: string) => string;
  clearDefault: (name: string) => string;
  editDescription: (name: string) => string;
  remove: (name: string) => string;
}

/** Flat policy choices. The host owns the mode, value transitions, and storage. */
export function ResourcePolicyList({
  label,
  labels,
  rows = [],
  mode,
  picker,
  empty,
  readOnly = false,
}: {
  label: string;
  labels: ResourcePolicyLabels;
  rows?: readonly ResourcePolicyRow[];
  mode?: ReactNode;
  picker?: ReactNode;
  empty?: ReactNode;
  readOnly?: boolean;
}) {
  return (
    <div className="grid min-w-0 gap-3" data-slot="resource-policy">
      {mode}
      {picker && !readOnly && <div className="min-w-0 max-w-sm">{picker}</div>}
      {rows.length ? (
        <ul
          role="list"
          aria-label={label}
          className="divide-y divide-[var(--a13n-border-soft)]"
        >
          {rows.map((row) => {
            const canEdit =
              !readOnly && row.onEditDescription && !row.unavailable;
            const hasDescription = Boolean(row.description?.trim());
            const canSetDefault =
              !readOnly &&
              row.onToggleDefault &&
              (!row.unavailable || row.isDefault);
            const canRemove = !readOnly && row.onRemove;
            return (
              <li
                key={row.id}
                className="grid min-w-0 grid-cols-[1.25rem_minmax(0,1fr)_auto] items-start gap-x-2.5 py-2.5"
              >
                <span
                  className="mt-0.5 flex size-5 items-center justify-center text-muted-foreground"
                  aria-hidden="true"
                >
                  {row.unavailable ? (
                    <WarningIcon className="size-4 text-[var(--a13n-warning)]" />
                  ) : (
                    row.icon
                  )}
                </span>
                <div className="min-w-0">
                  <div className="flex min-h-5 flex-wrap items-center gap-x-2 gap-y-0.5 [overflow-wrap:anywhere]">
                    <span className="font-medium">{row.name}</span>
                    {row.metadata && (
                      <span className="text-xs text-muted-foreground">
                        {row.metadata}
                      </span>
                    )}
                    {row.unavailable && (
                      <span className="text-xs text-[var(--a13n-warning)]">
                        {labels.unavailable}
                      </span>
                    )}
                    {row.isDefault && (
                      <Badge
                        variant="secondary"
                        size="sm"
                        className="gap-1 rounded-full"
                      >
                        <StarIcon
                          weight="fill"
                          className="text-[var(--a13n-signal)]"
                          aria-hidden="true"
                        />
                        {labels.defaultBadge}
                      </Badge>
                    )}
                  </div>
                  {hasDescription ? (
                    <p
                      className="mt-0.5 line-clamp-3 whitespace-pre-line text-xs leading-relaxed text-muted-foreground [overflow-wrap:anywhere]"
                      title={row.description}
                    >
                      {row.description}
                    </p>
                  ) : canEdit ? (
                    <button
                      type="button"
                      className="mt-0.5 inline-flex min-w-0 items-center gap-1.5 rounded-sm text-left text-xs leading-relaxed text-muted-foreground hover:text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                      aria-label={`${labels.editDescription(row.name)}: ${labels.missingDescription}`}
                      onClick={row.onEditDescription}
                    >
                      <PencilSimpleIcon
                        size={12}
                        className="shrink-0"
                        aria-hidden="true"
                      />
                      {labels.missingDescription}
                    </button>
                  ) : null}
                </div>
                {(canSetDefault ||
                  (canEdit && hasDescription) ||
                  canRemove) && (
                  <div className="-mt-0.5 flex gap-0.5 pointer-coarse:gap-1">
                    {canSetDefault && (
                      <Button
                        variant="ghost"
                        size="icon-xs"
                        className="text-muted-foreground active:scale-100 pointer-coarse:size-11"
                        aria-label={
                          row.isDefault
                            ? labels.clearDefault(row.name)
                            : labels.setDefault(row.name)
                        }
                        title={
                          row.isDefault
                            ? labels.clearDefault(row.name)
                            : labels.setDefault(row.name)
                        }
                        aria-pressed={Boolean(row.isDefault)}
                        onClick={row.onToggleDefault}
                      >
                        <StarIcon weight={row.isDefault ? "fill" : "regular"} />
                      </Button>
                    )}
                    {canEdit && hasDescription && (
                      <Button
                        variant="ghost"
                        size="icon-xs"
                        className="text-muted-foreground active:scale-100 pointer-coarse:size-11"
                        aria-label={labels.editDescription(row.name)}
                        title={labels.editDescription(row.name)}
                        onClick={row.onEditDescription}
                      >
                        <PencilSimpleIcon />
                      </Button>
                    )}
                    {canRemove && (
                      <Button
                        variant="ghost"
                        size="icon-xs"
                        className="text-muted-foreground active:scale-100 pointer-coarse:size-11"
                        aria-label={labels.remove(row.name)}
                        title={labels.remove(row.name)}
                        onClick={row.onRemove}
                      >
                        <XIcon />
                      </Button>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      ) : (
        empty && <div className="text-sm text-muted-foreground">{empty}</div>
      )}
    </div>
  );
}
