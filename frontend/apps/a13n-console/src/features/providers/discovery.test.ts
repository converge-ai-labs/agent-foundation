import { QueryClient } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
import { createClient } from "../../service-client";
import {
  modelCatalogQuery,
  providerDiscoveryKey,
  providerTypesQuery,
} from "./discovery";

it("binds both HTTP catalogs to their workspace and invalidates only the toggled organization", async () => {
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    Response.json({
      items: [new Request(input, init).headers.get("X-Workspace-ID")],
      status: "ready",
    }),
  );
  const client = createClient({
    baseUrl: "https://service.test",
    auth: { type: "session" },
    fetch,
  });
  const cache = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity } },
  });
  const a = { organization_id: "org_a", id: "ws_a" };
  const b = { organization_id: "org_b", id: "ws_b" };
  const other = { organization_id: "org_a", id: "ws_other" };
  const options = (workspace: typeof a) =>
    [
      providerTypesQuery(client, workspace, "model"),
      modelCatalogQuery(client, workspace),
    ] as const;
  const [typesA, modelsA] = options(a);
  const [typesB, modelsB] = options(b);
  const [typesOther, modelsOther] = options(other);
  for (const workspace of [a, b, other, a]) {
    const [types, models] = options(workspace);
    expect((await cache.fetchQuery(types)).items).toEqual([workspace.id]);
    expect((await cache.fetchQuery(models)).items).toEqual([workspace.id]);
  }
  expect(
    fetch.mock.calls.map(
      ([request]) => new URL(new Request(request).url).pathname,
    ),
  ).toEqual([
    "/api/v1/provider-types/model",
    "/api/v1/model-catalog",
    "/api/v1/provider-types/model",
    "/api/v1/model-catalog",
    "/api/v1/provider-types/model",
    "/api/v1/model-catalog",
  ]);
  await cache.invalidateQueries({
    queryKey: providerDiscoveryKey(a.organization_id),
  });
  for (const { queryKey } of [typesA, modelsA, typesOther, modelsOther])
    expect(cache.getQueryState(queryKey)?.isInvalidated).toBe(true);
  for (const { queryKey } of [typesB, modelsB])
    expect(cache.getQueryState(queryKey)?.isInvalidated).toBe(false);
  cache.clear();
  client.close();
});
