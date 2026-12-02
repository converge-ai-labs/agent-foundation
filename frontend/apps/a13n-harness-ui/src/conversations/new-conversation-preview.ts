export function previewReadiness(preview: {
  hasConfiguration: boolean;
  isFetching: boolean;
  isError: boolean;
}) {
  if (!preview.hasConfiguration && (preview.isFetching || !preview.isError))
    return "pending";
  return preview.isError || !preview.hasConfiguration ? "failed" : "ready";
}

export function coordinatorAvailability(
  projectId: string | null | undefined,
  previewFailed: boolean,
  defaultEnabled: boolean,
) {
  const available = Boolean(projectId) && !previewFailed;
  return {
    available,
    unavailableReason: projectId ? undefined : ("no_project" as const),
    defaultEnabled: available && defaultEnabled,
  };
}
