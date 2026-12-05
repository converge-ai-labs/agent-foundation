import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { Button } from "../src/components/button";
import { ModalFrame } from "../src/patterns/modal-frame";
import { Menu, MenuTrigger, MenuPopup, MenuItem } from "../src/components/menu";

it("retains content when the caller clears it during exit and uses fresh content on reopen", async () => {
  const finished = new Promise<Animation>(() => {});
  const animations = vi
    .spyOn(Element.prototype, "getAnimations")
    .mockReturnValue([{ finished, playState: "running" } as Animation]);
  const view = (open: boolean, content: string) => (
    <ModalFrame
      open={open}
      title="Provider"
      closeLabel="Close"
      trigger={<Button>Open</Button>}
    >
      {open && <p>{content}</p>}
    </ModalFrame>
  );
  try {
    const { rerender } = render(view(true, "Provider configuration"));
    await screen.findByText("Provider configuration", {}, { interval: 5 });
    rerender(view(false, ""));
    expect(screen.getByText("Provider configuration")).toBeTruthy();
    rerender(view(true, "New configuration"));
    await waitFor(
      () => expect(screen.queryByText("Provider configuration")).toBeNull(),
      { interval: 5 },
    );
    expect(screen.getByText("New configuration")).toBeTruthy();
  } finally {
    animations.mockRestore();
  }
});

it("dismisses edited forms on outside press without submitting", async () => {
  const user = userEvent.setup();
  const submit = vi.fn((event: React.FormEvent) => event.preventDefault());
  render(
    <ModalFrame
      title="Edit resource"
      closeLabel="Close"
      trigger={<Button>Edit</Button>}
    >
      <form onSubmit={submit}>
        <input aria-label="Name" />
        <Button type="submit">Save</Button>
      </form>
    </ModalFrame>,
  );
  const trigger = screen.getByRole("button", { name: "Edit" });
  fireEvent.click(trigger);
  fireEvent.change(screen.getByRole("textbox", { name: "Name" }), {
    target: { value: "Draft" },
  });
  await user.click(document.querySelector('[data-slot="dialog-viewport"]')!);
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), {
    interval: 5,
  });
  expect(submit).not.toHaveBeenCalled();
});

it("escape and outside press dismiss only the topmost nested modal", async () => {
  const user = userEvent.setup();
  render(
    <ModalFrame title="Parent" closeLabel="Close" defaultOpen>
      <ModalFrame
        title="Child"
        closeLabel="Close"
        trigger={<Button>Inspect</Button>}
      >
        <p>Child content</p>
      </ModalFrame>
    </ModalFrame>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Inspect" }));
  await user.keyboard("{Escape}");
  await waitFor(
    () => expect(screen.queryByRole("dialog", { name: "Child" })).toBeNull(),
    { interval: 5 },
  );
  expect(screen.getByRole("dialog", { name: "Parent" })).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Inspect" }));
  const viewports = document.querySelectorAll('[data-slot="dialog-viewport"]');
  await user.click(viewports[viewports.length - 1]);
  await waitFor(
    () => expect(screen.queryByRole("dialog", { name: "Child" })).toBeNull(),
    { interval: 5 },
  );
  expect(screen.getByRole("dialog", { name: "Parent" })).toBeTruthy();
});

it("lets a dialog opened from a menu own typing and Escape", async () => {
  const user = userEvent.setup();
  render(
    <Menu>
      <MenuTrigger render={<Button />}>Actions</MenuTrigger>
      <MenuPopup>
        <ModalFrame
          title="Create key"
          closeLabel="Close"
          trigger={
            <MenuItem
              nativeButton
              render={<button type="button" />}
              closeOnClick={false}
            >
              Create key
            </MenuItem>
          }
        >
          <input aria-label="Name" />
        </ModalFrame>
      </MenuPopup>
    </Menu>,
  );
  screen.getByRole("button", { name: "Actions" }).focus();
  await user.keyboard("{ArrowDown}");
  fireEvent.click(
    await screen.findByRole(
      "menuitem",
      { name: "Create key" },
      { interval: 5 },
    ),
  );
  const name = screen.getByRole("textbox", { name: "Name" });
  fireEvent.change(name, { target: { value: "Release app" } });
  expect((name as HTMLInputElement).value).toBe("Release app");
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), {
    interval: 5,
  });
});
