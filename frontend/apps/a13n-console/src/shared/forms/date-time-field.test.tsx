// @vitest-environment jsdom
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createInstance } from "i18next";
import { I18nextProvider } from "react-i18next";
import { expect, it, vi } from "vitest";
import { DateTimeField } from "./date-time-field";

function setup(
  locale = "en",
  precision: "minute" | "second" = "minute",
  futureOnly = false,
) {
  const change = vi.fn();
  const i18n = createInstance();
  void i18n.init({
    lng: locale,
    resources: {
      en: { translation: {} },
      "zh-CN": { translation: {} },
      hi: { translation: {} },
    },
    initAsync: false,
  });
  render(
    <I18nextProvider i18n={i18n}>
      <DateTimeField
        label="Expiration date"
        value={
          precision === "second" ? "2026-09-09T14:30:15" : "2026-09-09T14:30"
        }
        precision={precision}
        futureOnly={futureOnly}
        onValueChange={change}
      />
    </I18nextProvider>,
  );
  return { change, user: userEvent.setup() };
}
it("keeps selection as a draft until Apply and preserves the chosen time", async () => {
  const { change } = setup();
  fireEvent.click(screen.getByRole("button", { name: "Expiration date" }));
  const picker = within(
    screen.getByRole("dialog", { name: "Expiration date" }),
  );
  fireEvent.click(picker.getByRole("button", { name: /September 10/ }));
  expect(change).not.toHaveBeenCalled();
  fireEvent.click(picker.getByRole("button", { name: "Apply" }));
  expect(change).toHaveBeenCalledExactlyOnceWith("2026-09-10T14:30");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), {
    interval: 5,
  });
  expect(document.activeElement).toBe(
    screen.getByRole("button", { name: "Expiration date" }),
  );
});
it("localizes the calendar's day labels to the display language", () => {
  setup("fr");
  fireEvent.click(screen.getByRole("button", { name: "Expiration date" }));
  const picker = within(
    screen.getByRole("dialog", { name: "Expiration date" }),
  );
  expect(picker.getByRole("button", { name: /10 septembre/ })).toBeTruthy();
});

it("discards an escaped draft and supports clearing an optional date", async () => {
  const { user, change } = setup();
  fireEvent.click(screen.getByRole("button", { name: "Expiration date" }));
  fireEvent.click(screen.getByRole("button", { name: /September 10/ }));
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), {
    interval: 5,
  });
  expect(change).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Expiration date" }));
  fireEvent.click(screen.getByRole("button", { name: "Apply" }));
  expect(change).toHaveBeenLastCalledWith("2026-09-09T14:30");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), {
    interval: 5,
  });
  fireEvent.click(screen.getByRole("button", { name: "Expiration date" }));
  fireEvent.click(screen.getByRole("button", { name: "Clear" }));
  expect(change).toHaveBeenLastCalledWith("");
});
it("jumps to a future year and month without changing the selected date until confirmation", async () => {
  const { change } = setup("en", "second");
  fireEvent.click(screen.getByRole("button", { name: "Expiration date" }));
  const picker = within(
    screen.getByRole("dialog", { name: "Expiration date" }),
  );
  const futureYear = String(new Date().getFullYear() + 5);
  fireEvent.change(picker.getByRole("combobox", { name: "Choose the Year" }), {
    target: { value: futureYear },
  });
  fireEvent.change(picker.getByRole("combobox", { name: "Choose the Month" }), {
    target: { value: "1" },
  });
  expect(
    picker.getByRole("grid", { name: `February ${futureYear}` }),
  ).toBeTruthy();
  expect(change).not.toHaveBeenCalled();
  fireEvent.click(picker.getByRole("button", { name: "Apply" }));
  expect(change).toHaveBeenLastCalledWith("2026-09-09T14:30:15");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), {
    interval: 5,
  });
  fireEvent.click(screen.getByRole("button", { name: "Expiration date" }));
  const reopened = within(
    screen.getByRole("dialog", { name: "Expiration date" }),
  );
  fireEvent.change(
    reopened.getByRole("combobox", { name: "Choose the Year" }),
    { target: { value: futureYear } },
  );
  fireEvent.change(
    reopened.getByRole("combobox", { name: "Choose the Month" }),
    { target: { value: "1" } },
  );
  fireEvent.click(reopened.getByRole("button", { name: /February 10/ }));
  fireEvent.click(reopened.getByRole("button", { name: "Apply" }));
  expect(change).toHaveBeenLastCalledWith(`${futureYear}-02-10T14:30:15`);
});
it("opens from the keyboard and preserves seconds while changing the date and time", async () => {
  const { user, change } = setup("en", "second");
  const trigger = screen.getByRole("button", { name: "Expiration date" });
  trigger.focus();
  await user.keyboard("{Enter}");
  const picker = within(
    screen.getByRole("dialog", { name: "Expiration date" }),
  );
  fireEvent.click(picker.getByRole("button", { name: /September 10/ }));
  for (const [label, value] of [
    ["Hour", "16"],
    ["Minute", "45"],
  ]) {
    await user.click(picker.getByRole("combobox", { name: label }));
    await user.click(
      await screen.findByRole("option", { name: value }, { interval: 5 }),
    );
  }
  expect(
    picker.getByRole("combobox", { name: "Second" }).textContent,
  ).toContain("15");
  fireEvent.click(picker.getByRole("button", { name: "Apply" }));
  expect(change).toHaveBeenCalledExactlyOnceWith("2026-09-10T16:45:15");
});
it("expires an open selection and blocks applying a time that has just passed", async () => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  const clock = vi
    .spyOn(Date, "now")
    .mockReturnValue(new Date(2026, 8, 9, 14, 30, 10).getTime());
  try {
    const { user, change } = setup("en", "second", true);
    await user.click(screen.getByRole("button", { name: "Expiration date" }));
    const apply = screen.getByRole<HTMLButtonElement>("button", {
      name: "Apply",
    });
    expect(apply.disabled).toBe(false);
    clock.mockReturnValue(new Date(2026, 8, 9, 14, 30, 15).getTime());
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(apply.disabled).toBe(true);
    await user.click(apply);
    expect(change).not.toHaveBeenCalled();
    expect(screen.getByRole("alert").textContent).toContain(
      "This time has already passed.",
    );
    clock.mockReturnValue(new Date(2026, 8, 10, 0, 0, 0).getTime());
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: /September 9/ })
        .disabled,
    ).toBe(true);
  } finally {
    cleanup();
    clock.mockRestore();
    vi.useRealTimers();
  }
});
