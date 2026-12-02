import type { Schema } from "../../shared/api";

type Environment = Schema["EnvironmentView"];
export type EnvironmentStateInput = Pick<
  Environment,
  "status" | "client_connection"
> & {
  failure?: Pick<
    NonNullable<Environment["failure"]>,
    "code" | "permanent"
  > | null;
};

/** Lifecycle readiness alone does not make a permanently failed target usable. */
export function environmentState(
  environment: EnvironmentStateInput,
  t: (key: string) => string,
) {
  if (environment.failure?.code === "environment_lost")
    return { state: "failed", label: t("Environment lost") };
  if (environment.status === "creating" && environment.failure?.permanent)
    return { state: "failed", label: t("Creation failed") };
  if (environment.status === "ready" && environment.failure?.permanent)
    return { state: "failed", label: t("Environment unavailable") };
  if (environment.status === "ready" && environment.client_connection)
    return { state: environment.client_connection.state };
  return { state: environment.status };
}
