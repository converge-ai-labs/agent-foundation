import { z } from "zod";
import type { Transport } from "../transport/client";

export const composerClipboardType = "application/x-a13n-composer";
export const maxComposerAttachments = 8;
export const maxComposerFileBytes = 10 * 1024 * 1024;
export const maxComposerAttachmentBytes = 20 * 1024 * 1024;
const maxManifestLength = 4 * 1024 * 1024;
const localClipboardLifetime = 5 * 60 * 1000;
const identity = z.string().regex(/^[\w-]{1,128}$/);
const clipboardPart = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("text"), text: z.string() }),
  z.object({
    kind: z.literal("attachment"),
    key: z.string().regex(/^inline-[0-9a-f-]{36}$/),
    source: z.discriminatedUnion("kind", [
      z.object({ kind: z.literal("ready"), id: identity }),
      z.object({ kind: z.literal("local") }),
      z.object({ kind: z.literal("unavailable") }),
    ]),
  }),
]);
const clipboardManifest = z
  .object({
    version: z.literal(2),
    thread: identity,
    draft: identity,
    ticket: identity.optional(),
    parts: z
      .array(clipboardPart)
      .min(1)
      .max(2 * maxComposerAttachments + 1),
  })
  .refine(
    ({ parts }) =>
      parts.filter((part) => part.kind === "attachment").length <=
      maxComposerAttachments,
  );

export type ComposerClipboard = z.infer<typeof clipboardManifest>;
export type ComposerClipboardPart = z.infer<typeof clipboardPart>;

export function readComposerClipboard(
  data: string,
): ComposerClipboard | undefined {
  if (!data || data.length > maxManifestLength) return;
  try {
    const checked = clipboardManifest.safeParse(JSON.parse(data));
    if (checked.success) return checked.data;
  } catch {
    // Another clipboard producer may use the same MIME type.
  }
}

// One snapshot per authenticated Transport. Refer to immutable Files instead of
// copying bytes. A clipboard ticket never falls back to files from another grant.
const snapshots = new WeakMap<
  Transport,
  {
    ticket: string;
    files: ReadonlyMap<string, File>;
    release: () => void;
  }
>();

export function retainClipboardFiles(
  transport: Transport,
  files: ReadonlyMap<string, File>,
): string | undefined {
  snapshots.get(transport)?.release();
  if (
    !files.size ||
    transport.signal?.aborted ||
    files.size > maxComposerAttachments ||
    [...files.values()].some((file) => file.size > maxComposerFileBytes) ||
    [...files.values()].reduce((total, file) => total + file.size, 0) >
      maxComposerAttachmentBytes
  )
    return;
  const ticket = crypto.randomUUID();
  const release = () => {
    clearTimeout(timer);
    transport.signal?.removeEventListener("abort", release);
    snapshots.delete(transport);
  };
  const timer = setTimeout(release, localClipboardLifetime);
  transport.signal?.addEventListener("abort", release, { once: true });
  snapshots.set(transport, { ticket, files, release });
  return ticket;
}

export function getClipboardFile(
  transport: Transport,
  ticket: string | undefined,
  key: string,
): File | undefined {
  const snapshot = snapshots.get(transport);
  if (snapshot && snapshot.ticket === ticket && !transport.signal?.aborted)
    return snapshot.files.get(key);
}
