import { createRef } from "react";
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Button } from "../src/components/button";
import { ModalFrame } from "../src/patterns/modal-frame";
import { FormField } from "../src/patterns/form-field";
import { Input } from "../src/components/input";
import { ScrollArea } from "../src/components/scroll-area";
describe("component interaction contracts", () => {
  it("keeps button content mounted and prevents submission while loading", async () => {
    const click = vi.fn();
    const ref = createRef<HTMLButtonElement>();
    const { rerender } = render(
      <Button ref={ref} loading={false} onClick={click}>
        Save
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Save" });
    expect(ref.current).toBe(button);

    expect(button.getAttribute("type")).toBe("button");
    const content = button.textContent;
    rerender(
      <Button ref={ref} loading onClick={click}>
        Save
      </Button>,
    );
    expect(button.textContent).toBe(content);
    expect(button.hasAttribute("disabled")).toBe(true);
    fireEvent.click(button);
    expect(click).not.toHaveBeenCalled();
  });
  it("associates labels, hints, external descriptions and validation errors", () => {
    render(
      <>
        <p id="external">External help</p>
        <FormField label="Name" description="Short name" error="Required">
          <Input aria-describedby="external" />
        </FormField>
      </>,
    );
    const input = screen.getByRole("textbox", { name: "Name" });
    expect(input.getAttribute("aria-invalid")).toBe("true");
    const ids = input.getAttribute("aria-describedby")!.split(" ");
    expect(ids.map((id) => document.getElementById(id)?.textContent)).toEqual([
      "External help",
      "Short name",
      "Required",
    ]);
  });
  it("opens a named dialog and restores focus after Escape", async () => {
    const user = userEvent.setup();
    render(
      <ModalFrame
        trigger={<Button>Open</Button>}
        title="Preferences"
        description="Change preferences"
        closeLabel="Close"
      >
        <FormField label="Name">
          <Input />
        </FormField>
      </ModalFrame>,
    );
    const trigger = screen.getByRole("button", { name: "Open" });
    trigger.focus();
    fireEvent.click(trigger);
    expect(screen.getByRole("dialog", { name: "Preferences" })).toBeTruthy();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), {
      interval: 5,
    });
    expect(document.activeElement).toBe(trigger);
  });
  it("attaches viewportRef to the ScrollArea viewport element", () => {
    const viewportRef = createRef<HTMLDivElement>();
    render(
      <ScrollArea
        autoHeight
        viewportRef={viewportRef}
        viewportProps={{ role: "region", "aria-label": "Thought content" }}
      >
        <p>Streaming thoughts</p>
      </ScrollArea>,
    );
    const viewport = screen.getByRole("region", { name: "Thought content" });
    expect(viewportRef.current).toBe(viewport);
    expect(viewport.dataset.slot).toBe("scroll-area-viewport");
  });
});
