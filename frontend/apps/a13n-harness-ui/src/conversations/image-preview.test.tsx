// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { AttachmentImagePreview } from "./image-preview";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it.each([true, false])(
  "copies a single PNG in the click gesture or offers Download (write succeeds: %s)",
  async (success) => {
    vi.stubGlobal(
      "URL",
      class extends URL {
        static createObjectURL = () => "blob:source";
        static revokeObjectURL = vi.fn();
      },
    );
    const write = vi
      .fn()
      .mockImplementation(() =>
        success ? Promise.resolve() : Promise.reject(new Error("denied")),
      );
    const items = vi.fn(function () {});
    vi.stubGlobal("ClipboardItem", items);
    vi.stubGlobal(
      "navigator",
      Object.create(navigator, { clipboard: { value: { write } } }),
    );
    const file = new File(
      [new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10])],
      "original.png",
      { type: "image/png" },
    );
    render(
      <AttachmentImagePreview
        blob={file}
        mediaType={file.type}
        name={file.name}
        close={() => {}}
      />,
    );
    const image = await screen.findByRole("img", { name: file.name });
    Object.defineProperties(image, {
      naturalWidth: { value: 1 },
      naturalHeight: { value: 1 },
    });
    fireEvent.load(image);
    fireEvent.click(screen.getByRole("button", { name: "Copy image" }));
    expect(write).toHaveBeenCalledOnce();
    expect(items).toHaveBeenCalledWith({ "image/png": expect.any(Promise) });
    if (success)
      expect(
        await screen.findByRole("button", { name: "Copied" }),
      ).toBeTruthy();
    else
      expect((await screen.findByRole("alert")).textContent).toContain(
        "Download it instead",
      );
    expect(screen.getByRole("link", { name: "Download image" })).toBeTruthy();
  },
);
