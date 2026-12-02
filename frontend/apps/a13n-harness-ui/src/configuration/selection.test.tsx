// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MemoryRouter } from "react-router";
import { ResourceMultiSelect, type InheritedSelection } from "./selection";

afterEach(cleanup);

function mount(
  inherited?: InheritedSelection,
  allowInherit = true,
  initial?: string[],
) {
  const change = vi.fn();
  function Picker() {
    const [value, setValue] = useState(initial);
    return (
      <ResourceMultiSelect
        label="Plugins"
        value={value}
        options={[
          { value: "git", label: "Git" },
          { value: "files", label: "Files" },
        ]}
        onChange={(value) => {
          change(value);
          setValue(value);
        }}
        inherited={inherited}
        allowInherit={allowInherit}
        configureTo="/settings/connections"
      />
    );
  }
  render(
    <MemoryRouter>
      <Picker />
    </MemoryRouter>,
  );
  return { change, user: userEvent.setup() };
}

it("toggles one item from the inherited list without changing its remaining order", async () => {
  const { change, user } = mount({
    state: "resolved",
    ids: ["files", "old"],
    agent: "Helper",
  });
  await user.click(
    screen.getByRole("button", {
      name: /Plugins: Inherited from Helper: Files, old/,
    }),
  );
  expect(
    screen
      .getByRole("checkbox", { name: /Files/ })
      .getAttribute("data-checked"),
  ).not.toBeNull();
  await user.click(screen.getByRole("checkbox", { name: "Git" }));
  expect(change).toHaveBeenLastCalledWith(["files", "old", "git"]);
  await user.click(
    screen.getByRole("checkbox", { name: /old \(unavailable\)/ }),
  );
  expect(change).toHaveBeenLastCalledWith(["files", "git"]);
  await user.click(screen.getByRole("button", { name: "Default" }));
  expect(change).toHaveBeenLastCalledWith(undefined);
});

it("starts Custom without silently enabling resources and represents empty Custom as None on close", async () => {
  const { change, user } = mount({ state: "resolved", ids: ["files"] });
  await user.click(
    screen.getByRole("button", { name: /Plugins: Global default/ }),
  );
  await user.click(screen.getByRole("button", { name: "Custom" }));
  expect(change).not.toHaveBeenCalled();
  await user.click(screen.getByRole("checkbox", { name: "Git" }));
  expect(change).toHaveBeenLastCalledWith(["git"]);
  await user.click(screen.getByRole("checkbox", { name: "Git" }));
  expect(change).toHaveBeenLastCalledWith([]);
  await user.keyboard("{Escape}");
  expect(screen.getByRole("button", { name: "Plugins: None" })).toBeTruthy();
});

it("does not invent a default tier in instance settings", async () => {
  const { user } = mount(undefined, false);
  await user.click(screen.getByRole("button", { name: "Plugins: None" }));
  expect(screen.queryByRole("button", { name: "Default" })).toBeNull();
});
