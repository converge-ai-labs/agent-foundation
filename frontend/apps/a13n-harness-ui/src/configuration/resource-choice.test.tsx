// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ResourceChoice } from "./resource-choice";

afterEach(cleanup);

it("keeps an unavailable reference visible and only changes it after an explicit choice", async () => {
  const onChange = vi.fn();
  render(
    <ResourceChoice
      row
      label="Default agent"
      value="agent-missing"
      options={[
        { value: "", label: "Use default" },
        { value: "agent-one", label: "Assistant" },
      ]}
      onValueChange={onChange}
      description="Used for new chats."
    />,
  );
  const trigger = screen.getByRole("combobox", { name: "Default agent" });
  expect(trigger.textContent).toContain("agent-missing (unavailable)");
  expect(trigger.getAttribute("aria-describedby")).toBeTruthy();
  expect(onChange).not.toHaveBeenCalled();
  const user = userEvent.setup();
  await user.click(screen.getByText("Default agent", { selector: "label" }));
  expect(
    await screen.findByRole("option", { name: /agent-missing/ }),
  ).toHaveProperty("ariaDisabled", "true");
  await user.click(screen.getByRole("option", { name: "Use default" }));
  expect(onChange).toHaveBeenCalledExactlyOnceWith("");
});
