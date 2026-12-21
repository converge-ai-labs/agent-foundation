import type React from "react";
import type { ReactNode } from "react";
import { cn } from "../lib/utils";
import { ToggleGroup, ToggleGroupItem } from "../components/toggle-group";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../components/tooltip";

export interface SegmentedControlOption {
  value: string;
  label: ReactNode;
  disabled?: boolean;
  tooltip?: ReactNode;
}

export interface SegmentedControlProps {
  /** Accessible name for the group; it is never rendered. */
  label: string;
  value: string;
  onValueChange: (value: string) => void;
  options: readonly SegmentedControlOption[];
  size?: "sm" | "default";
  className?: string;
}

/**
 * Exclusive switch for an in-place view or mode change: a track on the soft
 * surface with the active segment lifted onto the elevated surface. Quieter
 * than tabs, and it never reads as page navigation.
 */
export function SegmentedControl({
  label,
  value,
  onValueChange,
  options,
  size = "sm",
  className,
}: SegmentedControlProps): React.ReactElement {
  return (
    <ToggleGroup
      aria-label={label}
      data-slot="segmented-control"
      className={cn(
        "w-fit shrink-0 items-center gap-0.5 rounded-lg bg-muted p-0.5",
        className,
      )}
      value={[value]}
      onValueChange={(next) => {
        // Pressing the active segment must not leave the control unset.
        if (next[0]) onValueChange(next[0]);
      }}
    >
      {options.map((option) => {
        const item = (
          <ToggleGroupItem
            key={option.value}
            value={option.value}
            disabled={option.disabled}
            className={cn(
              "min-w-0 rounded-md border-transparent bg-transparent font-medium text-muted-foreground shadow-none transition-[color,background-color,box-shadow] duration-150 hover:bg-transparent hover:text-foreground data-pressed:bg-background data-pressed:text-foreground data-pressed:shadow-sm/5 dark:data-pressed:bg-input",
              // The toggle's responsive sizes must be overridden at every breakpoint.
              size === "sm"
                ? "h-6 min-w-0 px-2.5 text-xs sm:h-6 sm:min-w-0 sm:text-xs"
                : "h-7 min-w-0 px-3 text-sm sm:h-7 sm:min-w-0 sm:text-sm",
              option.disabled && option.tooltip != null && "w-full",
            )}
          >
            {option.label}
          </ToggleGroupItem>
        );
        if (option.tooltip == null) return item;
        return (
          <Tooltip
            key={option.value}
            onOpenChange={(_open, details) => {
              // Leave Escape available to the surrounding dialog or menu.
              if (details.reason === "escape-key") details.allowPropagation();
            }}
          >
            <TooltipTrigger
              render={
                option.disabled ? (
                  // Disabled toggles don't receive pointer events. Give the
                  // tooltip a hover target without adding a tab stop.
                  <span className="inline-flex min-w-0 cursor-not-allowed">
                    {item}
                  </span>
                ) : (
                  item
                )
              }
            />
            <TooltipPopup>{option.tooltip}</TooltipPopup>
          </Tooltip>
        );
      })}
    </ToggleGroup>
  );
}
