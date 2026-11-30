import {
  useMutation,
  useInfiniteQuery,
  type InfiniteData,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { credentialMode } from "../../shared/provider-authentication";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { allPages, data, type Schema } from "../../shared/api";
import { connectorApi } from "../connectors/api";
import { useMCPServers } from "../mcp/catalog";

export function useConnectionDirectory(search: string) {
  const client = useClient(),
    { workspace, can } = useWorkspace();
  const providers = useQuery({
    queryKey: ["connector-providers", "workspace", workspace.id, "picker"],
    enabled: can("write"),
    queryFn: ({ signal }) =>
      allPages((cursor) =>
        connectorApi(client, workspace.id).providers(signal, cursor),
      ),
  });
  const definitions = useQuery({
    queryKey: ["provider-types", "connector"],
    enabled: can("write"),
    queryFn: ({ signal }) =>
      client.http
        .GET("/api/v1/provider-types/{kind}", {
          params: { path: { kind: "connector" } },
          signal,
        })
        .then(data),
  });
  const mcpServers = useMCPServers(search, can("write"));
  const active =
    providers.data?.filter((provider) => {
      const definition = definitions.data?.items.find(
        (item) => item.type === provider.type,
      );
      return (
        provider.enabled &&
        !!definition &&
        (credentialMode(definition, provider.config) !== "required" ||
          provider.credential_configured)
      );
    }) ?? [];
  return {
    providers: active,
    mcpServers: mcpServers.data ?? [],
    pending:
      providers.isLoading || definitions.isLoading || mcpServers.isLoading,
    error: providers.error ?? definitions.error ?? mcpServers.error,
    retry: () => {
      void providers.refetch();
      void definitions.refetch();
      void mcpServers.refetch();
    },
  };
}

export function useProviderApplications(
  provider: Schema["Provider"],
  search: string,
) {
  const client = useClient(),
    cache = useQueryClient(),
    { workspace } = useWorkspace();
  const key = [
    "connector-directory",
    workspace.id,
    provider.id,
    provider.version,
    search,
  ];
  const read = (cursor?: string, refresh = false, signal?: AbortSignal) =>
    client
      .workspace(workspace.id)
      .GET("/api/v1/connector-providers/{provider_id}/apps", {
        params: {
          path: { provider_id: provider.id },
          query: { query: search, limit: 50, cursor, refresh },
        },
        signal,
      })
      .then(data);
  const query = useInfiniteQuery({
    queryKey: key,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) => read(pageParam, false, signal),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    staleTime: 30_000,
    retry: false,
  });
  const refresh = useMutation({
    mutationFn: async () => {
      await cache.cancelQueries({ queryKey: key });
      return read(undefined, true);
    },
    onSuccess: (page) =>
      cache.setQueryData<
        InfiniteData<Schema["ConnectorAppPage"], string | undefined>
      >(key, { pages: [page], pageParams: [undefined] }),
  });
  return { query, refresh };
}
