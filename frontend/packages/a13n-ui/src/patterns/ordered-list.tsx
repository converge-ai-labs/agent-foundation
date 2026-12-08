import { ArrowDown, ArrowUp, X } from "@phosphor-icons/react";
import type { ReactNode } from "react";
import { Button } from "../components/button";

/** Flat, keyboard-accessible reordering for an explicitly ranked selection. */
export function OrderedList({
  items,
  onChange,
  labels,
  readOnly = false,
}: {
  items: readonly {
    id: string;
    label: string;
    identity?: ReactNode;
    action?: ReactNode;
    detail?: ReactNode;
    removeDisabled?: boolean;
  }[];
  onChange: (ids: string[]) => void;
  labels: {
    up: (name: string) => string;
    down: (name: string) => string;
    remove: (name: string) => string;
  };
  readOnly?: boolean;
}) {
  const ids = items.map((item) => item.id);
  const move = (index: number, direction: -1 | 1) => {
    const next = [...ids];
    [next[index], next[index + direction]] = [
      next[index + direction]!,
      next[index]!,
    ];
    onChange(next);
  };
  return (
    <ol className="m-0 list-none p-0">
      {items.map(
        ({ id, label, identity, action, detail, removeDisabled }, index) => (
          <li
            key={id}
            className={
              action || detail
                ? "flex min-h-8 min-w-0 flex-wrap items-center gap-x-2 gap-y-1 py-1"
                : "flex min-h-8 min-w-0 items-center gap-1"
            }
          >
            <span
              className={
                action
                  ? "min-w-[min(8rem,100%)] flex-1 truncate"
                  : "min-w-0 flex-1 truncate"
              }
              title={label}
            >
              {identity ?? label}
            </span>
            {!readOnly && (
              <div
                className={
                  action
                    ? "flex min-w-0 max-w-full flex-wrap items-center"
                    : "flex shrink-0 items-center"
                }
              >
                {action}
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={labels.up(label)}
                  disabled={index === 0}
                  onClick={() => move(index, -1)}
                >
                  <ArrowUp />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={labels.down(label)}
                  disabled={index === items.length - 1}
                  onClick={() => move(index, 1)}
                >
                  <ArrowDown />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={labels.remove(label)}
                  disabled={removeDisabled}
                  onClick={() => onChange(ids.filter((value) => value !== id))}
                >
                  <X />
                </Button>
              </div>
            )}
            {detail && <div className="w-full min-w-0 pb-1">{detail}</div>}
          </li>
        ),
      )}
    </ol>
  );
}
