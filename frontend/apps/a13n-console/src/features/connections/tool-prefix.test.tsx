// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, expect, it } from "vitest";
import "../../i18n";
import { ToolPrefixField, validToolPrefix } from "./tool-prefix";

const Fixture = () => {
  const [value, setValue] = useState<string | boolean>(true);
  return (
    <>
      <ToolPrefixField
        value={value}
        onChange={setValue}
        inherit
        inheritedPrefix="github"
      />
      <output>
        {validToolPrefix(value) ? JSON.stringify(value) : "invalid"}
      </output>
    </>
  );
};

afterEach(cleanup);

it("shows the inherited name and alternates between custom and raw naming", async () => {
  render(<Fixture />);
  const user = userEvent.setup();
  const choice = screen.getByRole("combobox", { name: "Tool prefix" });
  expect(choice.textContent).toContain("Connection default (github_*)");
  await user.click(choice);
  await user.click(
    await screen.findByRole("option", { name: "Custom prefix" }),
  );
  const input = screen.getByRole("textbox", { name: "Custom prefix" });
  await user.type(input, "docs--team");
  expect(screen.getByRole("status").textContent).toBe("invalid");
  await user.clear(input);
  await user.type(input, "docs-team");
  expect(screen.getByRole("status").textContent).toBe('"docs-team"');
  await user.click(choice);
  await user.click(
    await screen.findByRole("option", { name: "None (raw names)" }),
  );
  expect(screen.queryByRole("textbox", { name: "Custom prefix" })).toBeNull();
  expect(screen.getByRole("status").textContent).toBe("false");
});
