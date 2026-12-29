import type { ComponentProps } from "react";
import { Button, Tooltip, TooltipPopup, TooltipTrigger } from "a13n-ui";

/** Terminal toolbar actions retain their accessible label and shortcut. */
export function TerminalAction({
  label,
  size = "icon-sm",
  shortcut,
  description,
  children,
  ...props
}: Omit<ComponentProps<typeof Button>, "variant"> & {
  label: string;
  shortcut?: string;
  description?: string;
}) {
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Button size={size} variant="ghost" aria-label={label} {...props} />
        }
      >
        {children}
      </TooltipTrigger>
      <TooltipPopup>
        {label}
        {shortcut && ` (${shortcut})`}
        {description && ` - ${description}`}
      </TooltipPopup>
    </Tooltip>
  );
}
