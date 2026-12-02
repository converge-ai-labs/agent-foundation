// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  clipboardDataImage,
  clipboardHtml,
  imageClipboardPng,
  maxClipboardHtmlBytes,
} from "./clipboard-image";

afterEach(() => vi.restoreAllMocks());

it("embeds eligible data URLs with escaped text and falls back for SVG and oversized images", async () => {
  const noop = await clipboardDataImage(
    new Blob(["abc"], { type: "application/octet-stream" }),
    "image/png",
  );
  const html = clipboardHtml([
    { text: "before <script>x</script>\n" },
    { label: 'x" onload="bad', dataUrl: noop },
    { label: "svg", dataUrl: "data:image/svg+xml;base64,abc" },
    {
      label: "large",
      dataUrl: `data:image/png;base64,${"A".repeat(maxClipboardHtmlBytes)}`,
    },
    { text: "after" },
  ])!;
  const root = new DOMParser().parseFromString(html, "text/html");
  expect(root.querySelector("script")).toBeNull();
  expect(root.querySelector("[onload]")).toBeNull();
  expect(root.querySelector("br")).toBeTruthy();
  expect(root.querySelectorAll("img")).toHaveLength(1);
  expect(root.querySelector("img")?.alt).toBe('x" onload="bad');
  expect(root.querySelector("img")?.src).toBe("data:image/png;base64,YWJj");
  expect(root.body.textContent).toBe(
    "before <script>x</script>[svg][large]after",
  );
  expect(clipboardHtml([{ label: "not prepared" }])).toBeUndefined();
});

function decodedImage(width: number, height: number) {
  const image = document.createElement("img");
  Object.defineProperties(image, {
    naturalWidth: { value: width },
    naturalHeight: { value: height },
  });
  return image;
}

it("uses original PNG bytes without a canvas and transcodes other decoded rasters", async () => {
  const drawImage = vi.fn();
  const canvas = vi
    .spyOn(HTMLCanvasElement.prototype, "getContext")
    .mockReturnValue({ drawImage } as unknown as CanvasRenderingContext2D);
  const converted = new Blob(["encoded"], { type: "image/png" });
  vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation((done) =>
    done(converted),
  );
  const original = new Blob(
    [new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10, 42])],
    { type: "application/octet-stream" },
  );
  const image = decodedImage(3, 2);
  const output = await imageClipboardPng(original, image);
  expect(output.type).toBe("image/png");
  expect(await output.arrayBuffer()).toEqual(await original.arrayBuffer());
  expect(canvas).not.toHaveBeenCalled();
  await expect(imageClipboardPng(new Blob(["jpeg"]), image)).resolves.toBe(
    converted,
  );
  expect(drawImage).toHaveBeenCalledWith(image, 0, 0);
  await expect(
    imageClipboardPng(original, decodedImage(5000, 5000)),
  ).rejects.toThrow(/dimensions/);
});
