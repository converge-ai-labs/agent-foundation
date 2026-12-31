import { useState } from "react";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Menu, MenuItem, MenuPopup, MenuTrigger, ModalFrame } from "a13n-ui";
import { expect, it, vi } from "vitest";
import { useMountedModal } from "./use-mounted-modal";
import { Confirm } from "./confirm";
import { DuplicateAction } from "./duplicate-action";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

it("keeps a conditional editor mounted until the exit animation completes", async () => {
  let finish!: () => void;
  const finished = new Promise<Animation>((resolve) => {
    finish = () => resolve({} as Animation);
  });
  const animations = vi
    .spyOn(Element.prototype, "getAnimations")
    .mockReturnValue([{ finished, playState: "running" } as Animation]);
  const removed = vi.fn();
  function Editor({ onClosed }: { onClosed: () => void }) {
    const { modalProps } = useMountedModal(onClosed);
    return (
      <ModalFrame {...modalProps} title="Editor" closeLabel="Close">
        <p>Draft remains visible</p>
      </ModalFrame>
    );
  }
  function Owner() {
    const [editing, setEditing] = useState(true);
    return (
      editing && (
        <Editor
          onClosed={() => {
            removed();
            setEditing(false);
          }}
        />
      )
    );
  }
  try {
    render(<Owner />);
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.getByText("Draft remains visible")).toBeTruthy();
    expect(removed).not.toHaveBeenCalled();
    await act(async () => finish());
    await waitFor(() =>
      expect(screen.queryByText("Draft remains visible")).toBeNull(),
    );
    expect(removed).toHaveBeenCalledOnce();
  } finally {
    animations.mockRestore();
  }
});

it.each([
  { item: "Duplicate", title: "Duplicate item", activation: "{Enter}" },
  { item: "Delete", title: "Delete item", activation: " " },
])(
  "opens $title from the keyboard and returns focus to the menu button",
  async ({ item, title, activation }) => {
    const error = vi.spyOn(console, "error");
    const warn = vi.spyOn(console, "warn");
    const user = userEvent.setup();
    const action = vi.fn(async () => {});
    try {
      render(
        <QueryClientProvider client={new QueryClient()}>
          <Menu>
            <MenuTrigger>Item actions</MenuTrigger>
            <MenuPopup>
              <MenuItem>Inspect</MenuItem>
              {item === "Duplicate" ? (
                <DuplicateAction
                  sourceName="Example"
                  title={title}
                  action={action}
                />
              ) : (
                <Confirm
                  title={title}
                  description="Remove the selected item"
                  subject="Example"
                  triggerNativeButton={false}
                  triggerElement={
                    <MenuItem closeOnClick={false}>Delete</MenuItem>
                  }
                  action={action}
                />
              )}
            </MenuPopup>
          </Menu>
        </QueryClientProvider>,
      );

      const menuButton = screen.getByRole("button", { name: "Item actions" });
      await user.tab();
      expect(document.activeElement).toBe(menuButton);
      await user.keyboard("{ArrowDown}");
      const firstItem = await screen.findByRole("menuitem", {
        name: "Inspect",
      });
      await waitFor(() => expect(document.activeElement).toBe(firstItem));
      await user.keyboard("{ArrowDown}");
      const dialogItem = screen.getByRole("menuitem", { name: item });
      expect(document.activeElement).toBe(dialogItem);
      expect(dialogItem.getAttribute("aria-haspopup")).toBe("dialog");
      await user.keyboard(activation);
      const dialog = await screen.findByRole("dialog", { name: title });
      await waitFor(() =>
        expect(dialog.contains(document.activeElement)).toBe(true),
      );
      expect(screen.queryByRole("menu")).toBeNull();

      if (item === "Duplicate") {
        const input = within(dialog).getByRole("textbox", {
          name: "Display name",
        });
        await user.clear(input);
        await user.type(input, "Edited copy");
        expect((input as HTMLInputElement).value).toBe("Edited copy");
      }
      await user.keyboard("{Escape}");
      await waitFor(() => {
        expect(screen.queryByRole("dialog")).toBeNull();
        expect(screen.queryByRole("menu")).toBeNull();
        expect(menuButton.getAttribute("aria-expanded")).toBe("false");
        expect(document.activeElement).toBe(menuButton);
      });
      expect(action).not.toHaveBeenCalled();
      const nativeButtonDiagnostics = [...error.mock.calls, ...warn.mock.calls]
        .flat()
        .filter(
          (message) =>
            typeof message === "string" &&
            message.includes("Base UI:") &&
            message.includes("nativeButton"),
        );
      expect(nativeButtonDiagnostics).toEqual([]);
    } finally {
      error.mockRestore();
      warn.mockRestore();
    }
  },
);

it("dismisses a pending confirmation without restarting or canceling its work", async () => {
  let finish!: () => void;
  const action = vi.fn(
    () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
  );
  const done = vi.fn();
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Confirm
        title="Delete item"
        description="Remove the selected item"
        subject="Example"
        trigger="Delete"
        action={action}
        onSuccess={done}
      />
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole("button", { name: "Delete" }));
  await user.click(screen.getByRole("button", { name: "Delete item" }));
  await waitFor(() => expect(action).toHaveBeenCalledOnce());
  await user.click(document.querySelector('[data-slot="dialog-viewport"]')!);
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(done).not.toHaveBeenCalled();
  await act(async () => finish());
  await waitFor(() => expect(done).toHaveBeenCalledOnce());
  expect(action).toHaveBeenCalledOnce();
});
