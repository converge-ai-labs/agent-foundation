import { expect, it } from "vitest";
import { environmentState, type EnvironmentStateInput } from "./instance-state";

it.each([
  ["ready", "environment_lost", true, "failed", "Environment lost"],
  ["ready", "provider_invalid", true, "failed", "Environment unavailable"],
  ["creating", "provider_invalid", true, "failed", "Creation failed"],
  ["ready", "provider_credential_changed", false, "ready", undefined],
  ["ready", null, false, "ready", undefined],
] as const)(
  "projects %s with provider failure %s (%s)",
  (status, code, permanent, state, label) => {
    const input: EnvironmentStateInput = {
      status,
      failure: code ? { code, permanent } : null,
    };
    expect(environmentState(input, (key) => key)).toEqual(
      label ? { state, label } : { state },
    );
  },
);
