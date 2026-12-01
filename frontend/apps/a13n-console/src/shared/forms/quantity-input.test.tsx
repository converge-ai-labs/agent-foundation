import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { expect, test, vi } from "vitest";
import "../../i18n";
import {
  ByteSizeField,
  ByteSizeInput,
  DurationField,
  DurationInput,
  UnitNumberField,
} from "./quantity-input";

test("switching an empty default changes only its placeholder; switching a draft keeps the amount", async () => {
  function Form() {
    const [value, setValue] = useState<number>();
    return (
      <>
        <ByteSizeInput
          label="Spool"
          defaultValue={1024 ** 3}
          value={value}
          onValueChange={setValue}
        />
        <output>{value ?? "inherited"}</output>
        <button onClick={() => setValue(256 * 1024)}>Load</button>
      </>
    );
  }
  const user = userEvent.setup();
  render(<Form />);
  const amount = () =>
    screen.getByRole<HTMLInputElement>("spinbutton", { name: "Spool" });
  const picker = () => screen.getByRole("combobox", { name: "Spool unit" });
  expect(amount().placeholder).toBe("1");
  expect(picker().textContent).toBe("GiB");
  await user.click(picker());
  await user.click(await screen.findByRole("option", { name: "MiB" }));
  expect(amount().value).toBe("");
  expect(amount().placeholder).toBe("1,024");
  expect(screen.getByText("inherited")).toBeTruthy();
  await user.type(amount(), "512");
  expect(screen.getByText("536870912")).toBeTruthy();
  await user.click(picker());
  await user.click(await screen.findByRole("option", { name: "KiB" }));
  expect(amount().value).toBe("512");
  expect(screen.getByText("524288")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Load" }));
  expect(amount().value).toBe("256");
  expect(picker().textContent).toBe("KiB");
});

test("smart paste validates wire bounds and whole precision before native submit", async () => {
  function Form() {
    const [value, setValue] = useState<number>();
    return (
      <DurationInput
        label="Limit"
        value={value}
        onValueChange={setValue}
        min={1}
        max={300}
        required
      />
    );
  }
  render(<Form />);
  const input = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Limit",
  });
  const paste = (text: string) =>
    fireEvent.paste(input, { clipboardData: { getData: () => text } });
  paste("1.01m");
  expect(input.validationMessage).toContain("whole number");
  paste("10m");
  expect(input.validationMessage).toContain("5");
  paste("2m");
  expect(input.checkValidity()).toBe(true);
  expect(input.value).toBe("2");
  expect(screen.getByRole("combobox", { name: "Limit unit" }).textContent).toBe(
    "min",
  );
});

test("read-only quantity fields render semantic display without editable controls", () => {
  const onValueChange = () => {};
  render(
    <>
      <DurationField
        readOnly
        label="Idle"
        value={1800}
        onValueChange={onValueChange}
      />
      <ByteSizeField
        readOnly
        label="Spool"
        value={4 * 1024 ** 3}
        onValueChange={onValueChange}
      />
      <UnitNumberField
        readOnly
        label="Threshold"
        suffix="%"
        value={95}
        onValueChange={onValueChange}
      />
      <UnitNumberField
        readOnly
        label="Allowance"
        prefix="$"
        value={5}
        onValueChange={onValueChange}
      />
    </>,
  );
  for (const output of ["30 minutes", "4 GiB", "95%", "$5"])
    expect(screen.getByText(output)).toBeTruthy();
  expect(screen.queryByRole("spinbutton")).toBeNull();
});

test("gives the amount and unit picker distinct accessible names inside a form field", () => {
  render(<DurationField label="Idle" value={30} onValueChange={() => {}} />);
  expect(screen.getByRole("spinbutton", { name: "Idle" })).toBeTruthy();
  expect(screen.getByRole("combobox", { name: "Idle unit" })).toBeTruthy();
});

test("clearing an incomplete number updates the wire even when its DOM value stays empty", () => {
  function Editor() {
    const [value, setValue] = useState<number | undefined>(30);
    return (
      <>
        <DurationInput label="Idle" value={value} onValueChange={setValue} />
        <output>{value ?? "inherited"}</output>
      </>
    );
  }
  render(<Editor />);
  const input = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Idle",
  });
  const badInput = vi.spyOn(input.validity, "badInput", "get");
  badInput.mockReturnValue(true);
  fireEvent.input(input, { target: { value: "" } });
  expect(input.validationMessage).toBe("Enter a number.");
  expect(screen.getByText("30")).toBeTruthy();
  badInput.mockReturnValue(false);
  fireEvent.input(input, { target: { value: "" } });
  expect(input.checkValidity()).toBe(true);
  expect(screen.getByText("inherited")).toBeTruthy();
  badInput.mockRestore();
});

test("uses seconds for an empty millisecond duration unless its allowed units require otherwise", () => {
  render(
    <>
      <DurationInput
        label="Delay"
        baseUnit="milliseconds"
        max={3000}
        value={undefined}
        onValueChange={() => {}}
      />
      <DurationInput
        label="Fast delay"
        baseUnit="milliseconds"
        max={500}
        defaultUnit="s"
        value={undefined}
        onValueChange={() => {}}
      />
      <DurationInput
        label="Bounded delay"
        baseUnit="milliseconds"
        min={60000}
        max={300000}
        value={undefined}
        onValueChange={() => {}}
      />
    </>,
  );
  expect(screen.getByRole("combobox", { name: "Delay unit" }).textContent).toBe(
    "s",
  );
  expect(
    screen.getByRole("combobox", { name: "Bounded delay unit" }).textContent,
  ).toBe("min");
  expect(
    screen.queryByRole("combobox", { name: "Fast delay unit" }),
  ).toBeNull();
  expect(screen.getByText("ms")).toBeTruthy();
});

test("shows actionable, unit-aware messages for exclusive decimal bounds", () => {
  function Editor() {
    const [value, setValue] = useState<number>();
    return (
      <DurationInput
        label="Window"
        value={value}
        onValueChange={setValue}
        allowFloat
        exclusiveMin={0.5}
        exclusiveMax={2.5}
        units={["s"]}
      />
    );
  }
  render(<Editor />);
  const input = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Window",
  });
  fireEvent.input(input, { target: { value: "0.5" } });
  expect(input.validationMessage).toBe("Enter more than 0.5 s.");
  fireEvent.input(input, { target: { value: "2.5" } });
  expect(input.validationMessage).toBe("Enter less than 2.5 s.");
  fireEvent.input(input, { target: { value: "1.5" } });
  expect(input.checkValidity()).toBe(true);
});
