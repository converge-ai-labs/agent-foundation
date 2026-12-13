import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import type { Client } from "../../service-client";
import { data, type Schema } from "../../shared/api";

export const providerDiscoveryKey = (organizationId: string) =>
  ["provider-discovery", organizationId] as const;

export function providerTypesQuery(
  client: Client,
  workspace: Pick<Schema["Workspace"], "id" | "organization_id">,
  kind: Schema["ProviderKind"],
) {
  return {
    queryKey: [
      ...providerDiscoveryKey(workspace.organization_id),
      workspace.id,
      "types",
      kind,
    ],
    queryFn: ({ signal }: { signal: AbortSignal }) =>
      client
        .workspace(workspace.id)
        .GET("/api/v1/provider-types/{kind}", {
          params: { path: { kind } },
          signal,
        })
        .then(data),
  };
}

export function modelCatalogQuery(
  client: Client,
  workspace: Pick<Schema["Workspace"], "id" | "organization_id">,
) {
  return {
    queryKey: [
      ...providerDiscoveryKey(workspace.organization_id),
      workspace.id,
      "model-catalog",
    ],
    queryFn: ({ signal }: { signal: AbortSignal }) =>
      client
        .workspace(workspace.id)
        .GET("/api/v1/model-catalog", { signal })
        .then(data),
  };
}

export function useProviderTypesQuery(kind: Schema["ProviderKind"]) {
  const client = useClient();
  const { workspace } = useWorkspace();
  return providerTypesQuery(client, workspace, kind);
}
