import type { Schema } from "../../shared/api";

type Policy = Schema["ImageInputPolicy"];
export const defaultImageBytes = 5 * 1024 ** 2;

export type ImageInputDraft = {
  enabled: boolean;
  supportGif: boolean;
  maxImages: string;
  maxImageBytes: string;
  /** Retain policy fields not exposed by the simple editor. */
  policy: Policy | null | undefined;
};

export function imageInputDraft(policy?: Policy | null): ImageInputDraft {
  return {
    enabled: policy !== null,
    supportGif: policy?.support_gif ?? true,
    maxImages: String(policy?.max_images ?? 20),
    maxImageBytes: String(policy?.max_image_bytes ?? defaultImageBytes),
    policy,
  };
}

export function imageInputErrors(draft: ImageInputDraft) {
  if (!draft.enabled) return {};
  const count = Number(draft.maxImages);
  const bytes = Number(draft.maxImageBytes);
  return {
    maxImages:
      !draft.maxImages.trim() || !Number.isSafeInteger(count) || count < 0
        ? "Enter a whole number of images, zero or greater."
        : undefined,
    maxImageBytes:
      !draft.maxImageBytes.trim() || !Number.isSafeInteger(bytes) || bytes < 0
        ? "Enter a non-negative image size that converts to whole bytes."
        : undefined,
  };
}

export function imageInputPolicy(
  draft: ImageInputDraft,
): Policy | null | undefined {
  if (!draft.enabled) return null;
  const errors = imageInputErrors(draft);
  const error = errors.maxImages ?? errors.maxImageBytes;
  if (error) throw new Error(error);
  const original = imageInputDraft(draft.policy);
  if (
    draft.policy !== null &&
    draft.supportGif === original.supportGif &&
    draft.maxImages === original.maxImages &&
    draft.maxImageBytes === original.maxImageBytes
  )
    return draft.policy;
  return {
    ...draft.policy,
    support_gif: draft.supportGif,
    max_images: Number(draft.maxImages),
    max_image_bytes: Number(draft.maxImageBytes),
  };
}
