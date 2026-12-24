import { queryOptions, useQueries } from "@tanstack/react-query";
import { useSources, useTransport } from "../transport/context";
import { result, type Schema } from "../transport/client";
import { readDocument } from "./documents";

export function sourceQuery(
  client: ReturnType<typeof useTransport>["client"],
  path: string,
) {
  return queryOptions({
    queryKey: ["source", path],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/configuration/sources/{relative_path}", {
          params: { path: { relative_path: path } },
          signal,
        }),
      ),
  });
}

export function useCredentialSources(includeDevices = false) {
  const { client } = useTransport();
  const sources = useSources();
  const files = (sources.data?.sources ?? []).filter(
    (item) =>
      item.resource_kind === "model" ||
      (includeDevices && item.resource_kind === "device"),
  );
  const resources = useQueries({
    queries: files.map((file) => ({
      ...sourceQuery(client, file.relative_path),
      enabled: file.content_available,
    })),
  });
  const documents = resources.flatMap((resource, index) => {
    const file = files[index];
    if (!file.content_available || !resource.data?.content) return [];
    const document = readDocument(resource.data.content);
    if (!document) return [];
    const name = document.get("name");
    return [
      {
        document,
        kind: file.resource_kind,
        path: file.relative_path,
        name: typeof name === "string" ? name : file.relative_path,
      },
    ];
  });
  const error =
    sources.error ?? resources.find((resource) => resource.error)?.error;
  const incomplete =
    !!error || !sources.data || files.length !== documents.length;
  return { sources, documents, error, incomplete };
}

export function subscriptionBinding(
  auth: Schema<"ModelRecipe">["authentication"] | undefined,
) {
  if (
    !auth ||
    typeof auth.kind !== "string" ||
    !auth.kind.endsWith("_subscription")
  )
    return;
  const provider =
    auth.kind === "plugin_subscription"
      ? auth.provider
      : auth.kind.replace(/_subscription$/, "");
  const group = "group" in auth ? auth.group : undefined;
  if (
    typeof provider !== "string" ||
    !provider ||
    (group != null && typeof group !== "string")
  )
    return;
  return { provider, group };
}

export function useGroupModels() {
  let { documents, incomplete } = useCredentialSources();
  const models = documents.flatMap(({ document, path, name }) => {
    const authentication = document.toJS().authentication;
    if (authentication?.kind === "api_key") return [];
    const auth = subscriptionBinding(authentication);
    if (!auth) {
      incomplete = true;
      return [];
    }
    return [
      {
        path,
        name,
        provider: auth.provider,
        group: auth.group ?? `${auth.provider}-default`,
      },
    ];
  });
  return { models, incomplete };
}
