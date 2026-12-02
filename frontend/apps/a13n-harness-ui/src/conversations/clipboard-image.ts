const clipboardRasterTypes = [
  "image/png",
  "image/jpeg",
  "image/webp",
  "image/gif",
];
export const maxClipboardImageBytes = 1024 * 1024;
export const maxClipboardHtmlBytes = 3 * 1024 * 1024;

export function clipboardImageType(type: string | undefined): type is string {
  return type !== undefined && clipboardRasterTypes.includes(type);
}

export function clipboardDataImage(blob: Blob, type: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as string);
    reader.onerror = () => reject(reader.error);
    // Retained downloads are served as application/octet-stream.
    reader.readAsDataURL(blob.slice(0, blob.size, type));
  });
}

type ClipboardHtmlPart = { text: string } | { label: string; dataUrl?: string };

export function clipboardHtml(
  parts: readonly ClipboardHtmlPart[],
): string | undefined {
  if (!parts.some((part) => "label" in part && part.dataUrl)) return;
  // Template content is inert: generating HTML should not decode another image.
  const dom = document.createElement("template").content.ownerDocument;
  const container = dom.createElement("div");
  const encode = new TextEncoder();
  const fragments = parts.map((part) => {
    container.replaceChildren();
    if ("text" in part) {
      part.text.split("\n").forEach((line, i) => {
        if (i) container.append(dom.createElement("br"));
        container.append(line);
      });
    } else container.append(`[${part.label}]`);
    return container.innerHTML;
  });
  let length =
    11 + fragments.reduce((sum, text) => sum + encode.encode(text).length, 0);
  let hasImage = false;
  parts.forEach((part, i) => {
    if (
      !("label" in part) ||
      !part.dataUrl ||
      !/^data:image\/(?:png|jpeg|webp|gif);base64,/.test(part.dataUrl)
    )
      return;
    const image = dom.createElement("img");
    image.alt = part.label;
    image.src = part.dataUrl;
    const fragment = image.outerHTML;
    const next =
      length +
      encode.encode(fragment).length -
      encode.encode(fragments[i]).length;
    if (next > maxClipboardHtmlBytes) return;
    fragments[i] = fragment;
    length = next;
    hasImage = true;
  });
  if (hasImage) return `<div>${fragments.join("")}</div>`;
}

const pngSignature = [137, 80, 78, 71, 13, 10, 26, 10];
const maxClipboardPixels = 16 * 1024 * 1024;
const maxClipboardPngBytes = 16 * 1024 * 1024;

export async function imageClipboardPng(
  blob: Blob,
  image: HTMLImageElement,
): Promise<Blob> {
  const { naturalWidth: width, naturalHeight: height } = image;
  if (!width || !height || width * height > maxClipboardPixels)
    throw new Error("Image dimensions exceed the clipboard budget");
  // Original PNG bytes bypass the canvas. The source identity is checked again
  // before drawing, since preparation can outlive the preview that started it.
  const asPng = () =>
    new Promise<Blob>((resolve, reject) => {
      const canvas = document.createElement("canvas");
      canvas.width = width;
      canvas.height = height;
      const context = canvas.getContext("2d");
      if (!context) throw new Error("Image encoding is unavailable");
      context.drawImage(image, 0, 0);
      canvas.toBlob((png) => {
        if (png?.type === "image/png" && png.size <= maxClipboardPngBytes)
          resolve(png);
        else reject(new Error("Image encoding exceeded the clipboard budget"));
      }, "image/png");
    });
  const source = image.src;
  const prefix = new Uint8Array(
    await blob.slice(0, pngSignature.length).arrayBuffer(),
  );
  if (pngSignature.every((byte, i) => prefix[i] === byte)) {
    if (blob.size > maxClipboardPngBytes)
      throw new Error("Image exceeds the clipboard budget");
    return blob.slice(0, blob.size, "image/png");
  }
  if (image.src !== source) throw new Error("Image changed before copying");
  return asPng();
}
