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
      {items.map(({ id, label, identity, removeDisabled }, index) => (
        <li key={id} className="flex min-h-8 min-w-0 items-center gap-1">
          <span className="min-w-0 flex-1 truncate" title={label}>
            {identity ?? label}
          </span>
          {!readOnly && (
            <div className="flex shrink-0 items-center">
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
        </li>
      ))}
    </ol>
  );
}
