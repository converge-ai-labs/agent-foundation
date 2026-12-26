import { queryOptions } from "@tanstack/react-query";
import type { Client } from "../../service-client";
import {
  allPages,
  data,
  matchingPage,
  matchesSearch,
  type Schema,
} from "../../shared/api";

export type SecretStore = Schema["SecretStore"];
export type SecretStoreType = Schema["SecretStoreType"];

const typeNames: Record<string, string> = {
  aws_secrets_manager: "AWS Secrets Manager",
  aws_ssm: "AWS Systems Manager Parameter Store",
  azure_key_vault: "Azure Key Vault",
  bitwarden_sm: "Bitwarden Secrets Manager",
  doppler: "Doppler",
  gcp_secret_manager: "Google Cloud Secret Manager",
  infisical: "Infisical",
  onepassword_connect: "1Password Connect",
  onepassword_sdk: "1Password SDK",
  vault_kv2: "HashiCorp Vault KV v2",
};

export function storeTypeName(type: string) {
  return Object.hasOwn(typeNames, type) ? typeNames[type] : type;
}

export function secretStoreQueries(client: Client, workspaceId: string) {
  const http = client.workspace(workspaceId);
  const root = ["secret-stores", workspaceId] as const;
  const read = (signal: AbortSignal, cursor?: string, limit = 30) =>
    http
      .GET("/api/v1/secret-stores", {
        signal,
        params: { query: { cursor, limit } },
      })
      .then(data);
  return {
    root,
    types: () =>
      queryOptions({
        queryKey: ["secret-store-types", workspaceId],
        queryFn: ({ signal }) =>
          http.GET("/api/v1/secret-store-types", { signal }).then(data),
      }),
    item: (id: string) =>
      queryOptions({
        queryKey: [...root, "item", id],
        queryFn: ({ signal }) =>
          http
            .GET("/api/v1/secret-stores/{store_id}", {
              signal,
              params: { path: { store_id: id } },
            })
            .then(data),
      }),
    directory: () =>
      queryOptions({
        queryKey: [...root, "directory"],
        queryFn: ({ signal }) =>
          allPages((cursor) => read(signal, cursor, 100)),
      }),
    list: (
      cursor: string | undefined,
      term: string,
      status: string,
      type: string,
    ) =>
      queryOptions({
        queryKey: [...root, "list", cursor, term, status, type],
        queryFn: ({ signal }) =>
          matchingPage(
            (next, limit) => read(signal, next, limit),
            cursor,
            term || status !== "all" || type !== "all"
              ? (store) =>
                  (type === "all" || store.type === type) &&
                  (status === "all" ||
                    store.enabled === (status === "enabled")) &&
                  matchesSearch(
                    term,
                    store.id,
                    store.name,
                    store.description,
                    store.profile,
                    store.type,
                    storeTypeName(store.type),
                  )
              : undefined,
          ),
      }),
  };
}
