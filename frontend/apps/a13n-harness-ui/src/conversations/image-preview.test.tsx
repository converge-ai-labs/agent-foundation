// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { AttachmentImagePreview } from "./image-preview";

beforeEach(() => {
  let next = 0;
  vi.stubGlobal(
    "URL",
    class extends URL {
      static createObjectURL = () => `blob:source-${++next}`;
      static revokeObjectURL = vi.fn();
    },
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function stubClipboard(write: () => Promise<void>) {
  const items = vi.fn(function () {});
  vi.stubGlobal("ClipboardItem", items);
  vi.stubGlobal(
    "navigator",
    Object.create(navigator, { clipboard: { value: { write } } }),
  );
  return items;
}

function pngFile(name: string) {
  return new File([new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10])], name, {
    type: "image/png",
  });
}

function preview(file: File) {
  return (
    <AttachmentImagePreview
      blob={file}
      mediaType={file.type}
      name={file.name}
      close={() => {}}
    />
  );
}

async function loadImage(name: string) {
  const image = await screen.findByRole("img", { name });
  Object.defineProperties(image, {
    naturalWidth: { value: 1 },
    naturalHeight: { value: 1 },
  });
  fireEvent.load(image);
}

it.each([true, false])(
  "copies a single PNG in the click gesture or offers Download (write succeeds: %s)",
  async (success) => {
    const write = vi.fn(() =>
      success ? Promise.resolve() : Promise.reject(new Error("denied")),
    );
    const items = stubClipboard(write);
    const file = pngFile("original.png");
    render(preview(file));
    await loadImage(file.name);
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

function deferredWrite() {
  let resolve!: () => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<void>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
}

it.each([true, false])(
  "ignores the previous image's clipboard result after switching images (write succeeds: %s)",
  async (success) => {
    const previousWrite = deferredWrite();
    const nextWrite = deferredWrite();
    const write = vi
      .fn()
      .mockReturnValueOnce(previousWrite.promise)
      .mockReturnValueOnce(nextWrite.promise);
    stubClipboard(write);
    const first = pngFile("first.png");
    const second = pngFile("second.png");
    const { rerender } = render(preview(first));
    await loadImage(first.name);
    fireEvent.click(screen.getByRole("button", { name: "Copy image" }));
    expect(write).toHaveBeenCalledOnce();

    rerender(preview(second));
    await loadImage(second.name);
    const copy = screen.getByRole<HTMLButtonElement>("button", {
      name: "Copy image",
    });
    expect(copy.disabled).toBe(false);

    await act(async () => {
      if (success) previousWrite.resolve();
      else previousWrite.reject(new Error("denied"));
    });
    expect(copy.disabled).toBe(false);
    expect(screen.queryByRole("button", { name: "Copied" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();

    fireEvent.click(copy);
    expect(write).toHaveBeenCalledTimes(2);
    await act(async () => nextWrite.resolve());
    expect(screen.getByRole("button", { name: "Copied" })).toBeTruthy();
  },
);

it.each([
  ["image/bmp", true],
  ["image/svg+xml", false],
] as const)(
  "offers Copy image only for raster previews (%s)",
  async (type, raster) => {
    const file = new File(["image bytes"], "attachment", { type });
    render(preview(file));
    await loadImage(file.name);
    const copy = screen.queryByRole<HTMLButtonElement>("button", {
      name: "Copy image",
    });
    if (raster) expect(copy?.disabled).toBe(false);
    else expect(copy).toBeNull();
  },
);
