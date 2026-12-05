import type { Schema } from "../../shared/api";

export function cloudflareEligible(
  connectedProviders: number,
  admin: boolean,
  deployments?: { available: boolean; items: readonly unknown[] },
) {
  return (
    connectedProviders > 0 ||
    Boolean(
      admin &&
      deployments &&
      (deployments.available || deployments.items.length > 0),
    )
  );
}

/** Choose the next provisioning step if Cloudflare is available but no provider is enabled. */
export function cloudflareProvisioningStep(
  deployments: readonly { status: string }[],
  hasProviders: boolean,
) {
  for (const status of ["deploying", "needs_attention", "retiring"] as const) {
    if (deployments.some((item) => item.status === status)) return status;
  }
  return hasProviders ? "review_providers" : "deploy";
}

export function providerForRuntime(
  providers: readonly Pick<Schema["Provider"], "enabled" | "id" | "type">[],
  runtime: string,
  previous?: string,
) {
  const enabled = providers.filter(
    (provider) => provider.enabled && provider.type === runtime,
  );
  return (
    enabled.find(({ id }) => id === previous)?.id ??
    (enabled.length === 1 ? enabled[0].id : "")
  );
}

export function recipeDraftKey(
  standalone: boolean,
  runtime: string,
  providerId: string,
) {
  return standalone ? runtime : providerId;
}
