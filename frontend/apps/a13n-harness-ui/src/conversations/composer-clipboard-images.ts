import type { ComposerAttachmentView } from "./composer-attachments";
import type { ThreadDraft } from "./draft";
import { attachmentSelections, isReadyAttachment } from "./inline-attachments";
import { loadRetainedAttachment } from "./attachment-cache";
import {
  clipboardDataImage,
  clipboardImageType,
  maxClipboardHtmlBytes,
  maxClipboardImageBytes,
} from "./clipboard-image";

type WarmImage = { controller: AbortController; url?: string };

/** Derived encodings belong to the mounted composer, never the draft or Blob LRU. */
export class ComposerClipboardImages {
  private entries = new Map<File | string, WarmImage>();
  private keys = new Map<string, File | string>();
  private context?: Pick<ComposerAttachmentView, "threadId" | "transport">;

  get(key: string): string | undefined {
    const id = this.keys.get(key);
    return id === undefined || this.context?.transport.signal?.aborted
      ? undefined
      : this.entries.get(id)?.url;
  }

  refresh(draft: ThreadDraft, context: ComposerAttachmentView) {
    if (
      context.transport !== this.context?.transport ||
      context.threadId !== this.context?.threadId
    ) {
      this.clear();
      this.context = context;
    }
    const keep = new Set<File | string>();
    this.keys.clear();
    let budget = maxClipboardHtmlBytes;
    for (const { key, id } of attachmentSelections(draft.doc)) {
      const file = draft.uploads.get(key)?.file;
      const metadata = isReadyAttachment(id)
        ? context.metadata.get(id)
        : undefined;
      const source = metadata?.attachment_id ?? file;
      const size = metadata?.size ?? file?.size;
      const type = metadata?.media_type ?? file?.type;
      if (
        !source ||
        !size ||
        size > maxClipboardImageBytes ||
        !clipboardImageType(type)
      )
        continue;
      if (keep.has(source)) {
        this.keys.set(key, source);
        continue;
      }
      const estimate = 4 * Math.ceil(size / 3) + 64;
      if (estimate > budget) continue;
      budget -= estimate;
      keep.add(source);
      this.keys.set(key, source);
      if (this.entries.has(source)) continue;
      const entry: WarmImage = { controller: new AbortController() };
      this.entries.set(source, entry);
      const { signal } = entry.controller;
      const bytes =
        typeof source === "string"
          ? loadRetainedAttachment(
              context.transport,
              context.threadId,
              source,
              { signal },
            ).then(({ blob }) => blob)
          : Promise.resolve(source);
      void bytes
        .then(async (blob) => {
          if (signal.aborted || blob.size !== size) return;
          const url = await clipboardDataImage(blob, type);
          if (!signal.aborted) entry.url = url;
        })
        .catch(() => {
          // HTML is optional; the original remains available for attachment paste.
        });
    }
    for (const [source, entry] of this.entries) {
      if (keep.has(source)) continue;
      entry.controller.abort();
      this.entries.delete(source);
    }
  }

  clear() {
    for (const entry of this.entries.values()) entry.controller.abort();
    this.entries.clear();
    this.keys.clear();
    this.context = undefined;
  }
}
