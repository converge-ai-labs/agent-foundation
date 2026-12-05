import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { expect, test, vi } from "vitest";
import {
  QuantityInput,
  UnitInput,
  type QuantityInputProps,
} from "../src/patterns/quantity-input";
import {
  composeDuration,
  decomposeDuration,
  durationPlaceholder,
  parseDurationInput,
  type DurationUnit,
} from "../src/lib/quantity";

function Duration({
  initial,
  ...props
}: Partial<QuantityInputProps<DurationUnit>> & { initial?: number }) {
  const [value, setValue] = useState(initial);
  return (
    <>
      <QuantityInput<"s" | "min" | "ms" | "hr" | "d">
        label="Delay"
        options={[
          { unit: "s", short: "s", label: "Seconds" },
          { unit: "min", short: "min", label: "Minutes" },
        ]}
        decompose={(wire) => decomposeDuration(wire, "seconds", ["s", "min"])}
        compose={(amount, unit) => composeDuration(amount, unit, "seconds")}
        format={(wire, unit) =>
          durationPlaceholder(wire, "seconds", unit, "en")
        }
        parse={parseDurationInput}
        value={value}
        onValueChange={setValue}
        {...props}
      />
      <output data-testid="wire">{value ?? "unset"}</output>
    </>
  );
}

const amount = () =>
  screen.getByRole<HTMLInputElement>("spinbutton", { name: "Delay" });
const wire = () => screen.getByTestId("wire").textContent;

function paste(text: string) {
  fireEvent.paste(amount(), { clipboardData: { getData: () => text } });
}

test("starts with a requested unit and uses the keyboard to reinterpret a filled amount", async () => {
  const user = userEvent.setup();
  render(<Duration defaultUnit="min" unitLabel="Delay measure" />);
  const picker = screen.getByRole("combobox", { name: "Delay measure" });
  expect(picker.textContent).toBe("min");
  expect(wire()).toBe("unset");
  fireEvent.input(amount(), { target: { value: "2" } });
  expect(wire()).toBe("120");
  picker.focus();
  await user.keyboard("{ArrowDown}");
  const seconds = await screen.findByRole(
    "option",
    { name: "Seconds" },
    { interval: 5 },
  );
  await user.keyboard("{Home}");
  await waitFor(() => expect(document.activeElement).toBe(seconds), {
    interval: 5,
  });
  await user.keyboard("{Enter}");
  expect(amount().value).toBe("2");
  expect(wire()).toBe("2");
});

test("changes an inherited placeholder's unit without committing a wire value", async () => {
  const user = userEvent.setup();
  render(<Duration defaultValue={120} />);
  expect(amount().placeholder).toBe("2");
  await user.click(screen.getByRole("combobox", { name: "Delay unit" }));
  await user.click(
    await screen.findByRole("option", { name: "Seconds" }, { interval: 5 }),
  );
  expect(amount().placeholder).toBe("120");
  expect(amount().value).toBe("");
  expect(wire()).toBe("unset");
});

test("pastes a supported unit and checks inclusive bounds and exact wire precision", () => {
  render(
    <Duration
      min={60}
      max={120}
      validValuesOnly
      messages={{ max: (bound) => `Up to ${bound}` }}
    />,
  );
  paste("59s");
  expect(amount().validationMessage).toBe("Enter at least 1 min.");
  expect(wire()).toBe("unset");
  paste("1m");
  expect(amount().checkValidity()).toBe(true);
  expect(wire()).toBe("60");
  paste("1.01m");
  expect(amount().validationMessage).toContain("whole number");
  expect(wire()).toBe("60");
  paste("3m");
  expect(amount().validationMessage).toBe("Up to 2 min");
  expect(wire()).toBe("60");
  paste("2m");
  expect(amount().value).toBe("2");
  expect(amount().checkValidity()).toBe(true);
  expect(wire()).toBe("120");
  paste("500ms");
  expect(wire()).toBe("120");
});

test("validates exclusive endpoints in canonical units", () => {
  render(<Duration exclusiveMin={60} exclusiveMax={120} allowFloat />);
  paste("1m");
  expect(amount().validationMessage).toBe("Enter more than 1 min.");
  paste("120s");
  expect(amount().validationMessage).toBe("Enter less than 2 min.");
  paste("1.25m");
  expect(amount().checkValidity()).toBe(true);
  expect(wire()).toBe("75");
});

test("distinguishes incomplete number editing from a deliberate clear", () => {
  render(<Duration initial={45} />);
  const input = amount();
  const badInput = vi.spyOn(input.validity, "badInput", "get");
  badInput.mockReturnValue(true);
  fireEvent.input(input, { target: { value: "" } });
  expect(input.validationMessage).toBe("Enter a number.");
  expect(wire()).toBe("45");
  badInput.mockReturnValue(false);
  fireEvent.input(input, { target: { value: "" } });
  expect(input.checkValidity()).toBe(true);
  expect(wire()).toBe("unset");
  badInput.mockRestore();
});

test("puts UnitInput affixes in the same frame and emits only its numeric value", () => {
  function Example() {
    const [value, setValue] = useState(12);
    return (
      <UnitInput
        label="Price"
        prefix="$"
        suffix="USD"
        value={value}
        onValueChange={(value) => setValue(value ?? 0)}
      />
    );
  }
  render(<Example />);
  const input = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Price",
  });
  const frame = input.closest('[data-slot="quantity-control"]');
  expect(frame?.textContent).toBe("$USD");
  expect(screen.queryByRole("combobox")).toBeNull();
  fireEvent.input(input, { target: { value: "14" } });
  expect(input.valueAsNumber).toBe(14);
});

test("emits local corrections despite an external error and rejects native step mismatches", () => {
  const change = vi.fn();
  render(
    <UnitInput
      label="Size"
      value={2}
      onValueChange={change}
      min={0}
      step={2}
      validValuesOnly
      validationError="Try a different size."
    />,
  );
  const input = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Size",
  });
  fireEvent.input(input, { target: { value: "3" } });
  expect(input.validity.stepMismatch).toBe(true);
  expect(input.validationMessage).toBe(
    "Enter a number that matches the allowed step.",
  );
  expect(change).not.toHaveBeenCalled();
  fireEvent.input(input, { target: { value: "4" } });
  expect(change).toHaveBeenCalledExactlyOnceWith(4);
});
