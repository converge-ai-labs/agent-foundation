import type { TFunction } from "i18next";
import { isRecord } from "../../service-client";
import type { Schema } from "../../shared/api";

export interface ComposerReference {
  label: string;
  value: Record<string, unknown>;
}

/** The selected resource or usage window a Composer conversation starts from. */
export type ComposerTarget =
  | {
      agent: Pick<Schema["Agent"], "id" | "name">;
      revision: Pick<Schema["AgentRevision"], "id" | "number">;
      context?: string;
    }
  | {
      kind: "usage";
      start: string;
      end: string;
      timezone: string;
      principal_id?: string;
      agent_id?: string;
      group_by: string;
      metric: string;
    }
  | {
      kind: "webhooks" | "credentials";
      resource_id?: string;
    };

export function composerReference(
  target: ComposerTarget,
  page: string,
  workspace_id: string,
  t: TFunction,
): ComposerReference {
  if ("agent" in target)
    return {
      label: target.agent.name,
      value: {
        page,
        workspace_id,
        agent_id: target.agent.id,
        base_revision_id: target.revision.id,
        ...(target.context ? { details: target.context } : {}),
      },
    };
  const label =
    target.kind === "usage"
      ? t("Usage")
      : target.kind === "webhooks"
        ? t("Webhooks")
        : t("Credentials");
  return {
    label:
      target.kind === "usage"
        ? `${label} · ${target.start.slice(0, 10)} – ${target.end.slice(0, 10)}`
        : [label, target.resource_id].filter(Boolean).join(" · "),
    value: { page, workspace_id, ...target },
  };
}

const separator = "\n\nConsole reference: ";

/** Keep the question and its reference in one user message in the model transcript. */
export function withComposerReference(
  input: Schema["MessagePayload"],
  reference?: ComposerReference,
) {
  if (!reference) return input;
  const content = [...input.content];
  const index = content.findIndex((part) => part.type === "text");
  const text = index < 0 ? "" : (content[index] as Schema["TextPart"]).text;
  const part = {
    type: "text" as const,
    text: text + separator + JSON.stringify(reference),
  };
  if (index < 0) content.push(part);
  else content[index] = part;
  return { content };
}

/** Imported or manually written text stays readable, including an incomplete reference. */
export function readComposerReference(text: string): {
  text: string;
  reference?: ComposerReference;
} {
  const at = text.lastIndexOf(separator);
  if (at !== -1) {
    try {
      const ref: unknown = JSON.parse(text.slice(at + separator.length));
      if (
        isRecord(ref) &&
        typeof ref.label === "string" &&
        isRecord(ref.value) &&
        typeof ref.value.page === "string" &&
        typeof ref.value.workspace_id === "string"
      ) {
        return {
          text: text.slice(0, at),
          reference: { label: ref.label, value: ref.value },
        };
      }
    } catch {
      /* Preserve the original text. */
    }
  }
  return { text };
}
