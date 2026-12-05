// @vitest-environment node

import { expect, it } from "vitest";
import {
  classifyAttachmentPreview,
  decodeUtf8Text,
  formatAttachmentSize,
  isInlineImageAttachment,
  TEXT_PREVIEW_LIMIT,
} from "./attachment-preview-policy";
import { documentLimit } from "../native/document-kind";
import { MAX_MEDIA_BYTES } from "../native/media-kind";

it("inlines browser-renderable raster images, not file-only images or SVG", () => {
  expect(isInlineImageAttachment("image/png")).toBe(true);
  expect(isInlineImageAttachment("image/jpeg")).toBe(true);
  expect(isInlineImageAttachment("image/webp")).toBe(true);
  expect(isInlineImageAttachment("image/avif")).toBe(true);
  expect(isInlineImageAttachment("image/bmp")).toBe(true);
  expect(isInlineImageAttachment("image/svg+xml")).toBe(false);
  expect(isInlineImageAttachment("text/plain")).toBe(false);
  expect(isInlineImageAttachment(undefined)).toBe(false);
});

it("uses original-file previews for conversion-only raster MIME types", () => {
  for (const extension of ["heic", "heif", "tiff"]) {
    const mediaType = `image/${extension}`;
    expect(isInlineImageAttachment(mediaType), mediaType).toBe(false);
    expect(
      classifyAttachmentPreview({
        name: `image.${extension}`,
        mediaType,
        size: 1024,
      }),
      mediaType,
    ).toEqual({ kind: "unsupported" });
  }
});

it("classifies unsupported archives before size or MIME checks", () => {
  expect(
    classifyAttachmentPreview({
      name: "bundle.zip",
      mediaType: "application/zip",
      size: 1024,
    }),
  ).toEqual({ kind: "unsupported" });
  expect(
    classifyAttachmentPreview({
      name: "archive.tar.gz",
      mediaType: "application/gzip",
      size: 99 * 1024 * 1024,
    }),
  ).toEqual({ kind: "unsupported" });
});

it("classifies documents within and above the 16 MiB preview limit", () => {
  expect(
    classifyAttachmentPreview({
      name: "spec.pdf",
      mediaType: "application/pdf",
      size: 2 * 1024 * 1024,
    }),
  ).toEqual({ kind: "document", documentKind: "pdf" });
  expect(
    classifyAttachmentPreview({
      name: "budget.xlsx",
      mediaType:
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      size: 500_000,
    }),
  ).toEqual({ kind: "document", documentKind: "sheet" });
  expect(
    classifyAttachmentPreview({
      name: "deck.pptx",
      mediaType:
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
      size: documentLimit + 1,
    }),
  ).toEqual({
    kind: "too-large",
    category: "document",
    limitBytes: documentLimit,
  });
});

it("classifies audio and video within and above the 10 MiB limit", () => {
  expect(
    classifyAttachmentPreview({
      name: "clip.mp3",
      mediaType: "audio/mpeg",
      size: 512_000,
    }),
  ).toEqual({ kind: "media", mediaKind: "audio" });
  expect(
    classifyAttachmentPreview({
      name: "demo.mp4",
      mediaType: "video/mp4",
      size: MAX_MEDIA_BYTES + 1,
    }),
  ).toEqual({
    kind: "too-large",
    category: "video",
    limitBytes: MAX_MEDIA_BYTES,
  });
});

it.each(["video/mp2t", "video/vnd.dlna.mpeg-tts"])(
  "classifies TypeScript attachments with the %s hint as text",
  (mediaType) => {
    expect(
      classifyAttachmentPreview({ name: "index.ts", mediaType, size: 2048 }),
    ).toEqual({ kind: "text", markdown: false, svg: false });
  },
);

it("classifies text, Markdown, SVG, and oversized text attachments", () => {
  expect(
    classifyAttachmentPreview({
      name: "notes.txt",
      mediaType: "text/plain",
      size: TEXT_PREVIEW_LIMIT,
    }),
  ).toEqual({ kind: "text", markdown: false, svg: false });
  expect(
    classifyAttachmentPreview({
      name: "README.md",
      mediaType: "text/markdown",
      size: 1024,
    }),
  ).toEqual({ kind: "text", markdown: true, svg: false });
  expect(
    classifyAttachmentPreview({
      name: "diagram.svg",
      mediaType: "image/svg+xml",
      size: 4096,
    }),
  ).toEqual({ kind: "text", markdown: false, svg: true });
  expect(
    classifyAttachmentPreview({
      name: "huge.log",
      mediaType: "text/plain",
      size: TEXT_PREVIEW_LIMIT + 1,
    }),
  ).toEqual({
    kind: "too-large",
    category: "text",
    limitBytes: TEXT_PREVIEW_LIMIT,
  });
});

it("decodes valid UTF-8 and rejects invalid sequences or NUL bytes", () => {
  const valid = new TextEncoder().encode("Hello, 世界!\n").buffer;
  expect(decodeUtf8Text(valid)).toBe("Hello, 世界!\n");

  const withNul = new Uint8Array([0x41, 0x00, 0x42]).buffer;
  expect(decodeUtf8Text(withNul)).toBeNull();

  const invalidUtf8 = new Uint8Array([0xff, 0xfe, 0xfd]).buffer;
  expect(decodeUtf8Text(invalidUtf8)).toBeNull();
});

it("formats byte sizes into compact human-readable strings", () => {
  expect(formatAttachmentSize(512, "en-US")).toBe("512 B");
  expect(formatAttachmentSize(9784, "en-US")).toBe("9.6 KiB");
  expect(formatAttachmentSize(2 * 1024 * 1024, "en-US")).toBe("2 MiB");
});
