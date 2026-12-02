import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { ResourcePolicyList } from "../src";

const labels = {
  defaultBadge: "Default",
  missingDescription: "No task guidance yet",
  unavailable: "Unavailable",
  setDefault: (name: string) => `Set ${name} as default`,
  clearDefault: (name: string) => `Clear default for ${name}`,
  editDescription: (name: string) => `Edit task guidance for ${name}`,
  remove: (name: string) => `Remove ${name}`,
};

it("opens editing from the empty subtitle and keeps one edit action after adding guidance", async () => {
  const edit = vi.fn();
  const row = {
    id: "one",
    name: "Explorer",
    icon: null,
    onEditDescription: edit,
  };
  const { rerender } = render(
    <ResourcePolicyList
      label="Allowed resources"
      labels={labels}
      rows={[{ ...row, description: "  " }]}
    />,
  );
  const user = userEvent.setup();
  const editName = /Edit task guidance for Explorer/;
  const empty = screen.getByRole("button", { name: editName });
  expect(empty.textContent).toContain(labels.missingDescription);
  await user.click(empty);
  expect(edit).toHaveBeenCalledOnce();

  rerender(
    <ResourcePolicyList
      label="Allowed resources"
      labels={labels}
      rows={[{ ...row, description: "Trace call paths." }]}
    />,
  );
  expect(screen.queryByText(labels.missingDescription)).toBeNull();
  await user.click(screen.getByRole("button", { name: editName }));
  expect(edit).toHaveBeenCalledTimes(2);
});
