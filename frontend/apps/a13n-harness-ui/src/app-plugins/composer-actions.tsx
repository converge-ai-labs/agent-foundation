import { useState, type ComponentType } from "react";
import { Button, Popover, PopoverTrigger, PopoverPopup } from "a13n-ui";
import { useTranslation } from "../i18n";
import {
  appText,
  type AppComposerAction,
  type AppComposerContext,
} from "./contract";
import { AppSlot, useAppRegistry } from "./registry";

export function AppComposerActions({
  composer,
  disabled,
}: {
  composer: AppComposerContext;
  disabled: boolean;
}) {
  const registry = useAppRegistry();
  return registry.apps.flatMap((app) =>
    (app.contribution.composerActions ?? []).map((action) => (
      <AppSlot
        key={`${app.entry.app_id}/${action.id}`}
        app={app}
        slot={`composer:${action.id}`}
      >
        <Action
          action={action}
          disabled={disabled}
          composer={composer}
          failed={() =>
            registry.report(app.entry.app_id, `composer:${action.id}`)
          }
        />
      </AppSlot>
    )),
  );
}
function Action({
  action,
  disabled,
  composer,
  failed,
}: {
  composer: AppComposerContext;
  action: AppComposerAction;
  disabled: boolean;
  failed(): void;
}) {
  const { i18n } = useTranslation();
  const label = appText(action.label, i18n.resolvedLanguage ?? "en");
  const Icon: ComponentType | undefined = action.icon;
  const [pressed, setPressed] = useState(false);
  const [pending, setPending] = useState(false);
  const [broken, setBroken] = useState(false);
  if (broken) return null;
  const content = Icon ? (
    <span aria-hidden="true">
      <Icon />
    </span>
  ) : (
    label
  );
  if (action.kind === "popover")
    return (
      <Popover>
        <PopoverTrigger
          render={
            <Button
              variant="ghost"
              size="sm"
              aria-label={label}
              title={label}
              disabled={disabled}
            >
              {content}
            </Button>
          }
        />
        <PopoverPopup>
          <action.component {...composer} />
        </PopoverPopup>
      </Popover>
    );
  return (
    <Button
      variant="ghost"
      size="sm"
      aria-label={label}
      title={label}
      aria-pressed={action.kind === "toggle" ? pressed : undefined}
      disabled={disabled || pending}
      onClick={async () => {
        setPending(true);
        try {
          await action.run(
            composer,
            action.kind === "toggle" ? !pressed : false,
          );
          if (action.kind === "toggle") setPressed(!pressed);
        } catch {
          setBroken(true);
          failed();
        } finally {
          setPending(false);
        }
      }}
    >
      {content}
    </Button>
  );
}
