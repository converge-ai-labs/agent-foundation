import { readDocument, updateDocument } from "./documents";

type Document = NonNullable<ReturnType<typeof readDocument>>;
const allowedPath = ["agent_creation", "allowed_models"];
const defaultPath = ["agent_creation", "default_model"];
const legacyAllowedPath = ["subagents", "dynamic", "allowed_models"];
const legacyDefaultPath = ["subagents", "dynamic", "default_model"];

export function readCreationModels(document: Document) {
  const { agent_creation: current, subagents } = document.toJS();
  const legacy = subagents?.dynamic;
  const allowed: unknown = Array.isArray(current?.allowed_models)
    ? current.allowed_models
    : legacy?.allowed_models;
  const model: unknown = document.hasIn(defaultPath)
    ? current?.default_model
    : legacy?.default_model;
  return {
    allowedModels: Array.isArray(allowed)
      ? allowed.filter((value): value is string => typeof value === "string")
      : [],
    defaultModel: typeof model === "string" ? model : "",
  };
}

export function updateCreationModels(
  source: string,
  edit: { allowedModels: string[] | undefined } | { defaultModel: string },
) {
  const document = readDocument(source);
  if (!document) throw new Error("Fix the YAML syntax before editing fields.");
  const current = readCreationModels(document);
  const allowed =
    "allowedModels" in edit ? edit.allowedModels : current.allowedModels;
  const model =
    "defaultModel" in edit ? edit.defaultModel : current.defaultModel;
  let updated = updateDocument(source, allowedPath, allowed);
  updated = updateDocument(
    updated,
    defaultPath,
    model && allowed?.includes(model) ? model : undefined,
  );
  for (const path of [legacyAllowedPath, legacyDefaultPath]) {
    if (document.hasIn(path))
      updated = updateDocument(updated, path, undefined);
  }
  return updated;
}
