// @vitest-environment jsdom
import { useState } from "react";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { TooltipProvider } from "../src/components/tooltip";
import { SegmentedControl } from "../src/patterns/segmented-control";

afterEach(cleanup);

it("gives a disabled segment a hover target without changing grid slots or keyboard selection", async () => {
  const user = userEvent.setup();
  const onEscape = vi.fn();
  function Example() {
    const [value, setValue] = useState("first");
    return (
      <TooltipProvider delay={0}>
        <div onKeyDown={(event) => event.key === "Escape" && onEscape()}>
          <SegmentedControl
            label="Layout"
            className="grid grid-cols-3"
            value={value}
            onValueChange={setValue}
            options={[
              { value: "first", label: "First" },
              {
                value: "second",
                label: "Second",
                disabled: true,
                tooltip: "Not available",
              },
              { value: "third", label: "Third", tooltip: "Alternative layout" },
            ]}
          />
        </div>
      </TooltipProvider>
    );
  }
  render(<Example />);
  const group = screen.getByRole("group", { name: "Layout" });
  const first = screen.getByRole("button", { name: "First" });
  const second = screen.getByRole<HTMLButtonElement>("button", {
    name: "Second",
  });
  const third = screen.getByRole("button", { name: "Third" });
  const hoverTarget = second.parentElement!;
  expect(Array.from(group.children)).toEqual([first, hoverTarget, third]);
  expect(second.disabled).toBe(true);
  expect(hoverTarget.tabIndex).toBe(-1);
  await user.hover(hoverTarget);
  expect(
    (await screen.findByText("Not available")).getAttribute("data-slot"),
  ).toBe("tooltip-popup");
  await user.click(hoverTarget);
  expect(first.getAttribute("aria-pressed")).toBe("true");

  await user.tab();
  expect(document.activeElement).toBe(first);
  await user.keyboard("{ArrowRight}");
  expect(document.activeElement).toBe(third);
  expect(
    (await screen.findByText("Alternative layout")).getAttribute("data-slot"),
  ).toBe("tooltip-popup");
  await user.keyboard("{Escape}");
  expect(onEscape).toHaveBeenCalledOnce();
  await user.keyboard("{Enter}");
  expect(third.getAttribute("aria-pressed")).toBe("true");
  expect(first.getAttribute("aria-pressed")).toBe("false");
});
