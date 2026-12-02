import { expect, it } from "vitest";
import {
  idleDraft,
  idlePolicy,
  reclamationDraft,
  reclamationPolicy,
} from "./idle-policy-data";

it.each([
  [{ stop_after_seconds: null, delete_after_seconds: null }],
  [{ stop_after_seconds: 0, delete_after_seconds: 60 }],
  [{ stop_after_seconds: 1800, delete_after_seconds: null }],
])("round-trips idle policy as seconds or null: %j", (saved) => {
  expect(idlePolicy(idleDraft(saved))).toEqual(saved);
});

it("distinguishes the new instance default from a saved disabled deletion timer", () => {
  expect(reclamationPolicy(reclamationDraft())).toEqual({
    idle_delete_seconds: 1800,
    preparation_seconds: 600,
    failed_retention_seconds: 3600,
  });
  const saved = {
    idle_delete_seconds: null,
    preparation_seconds: 900,
    failed_retention_seconds: 0,
  };
  expect(reclamationPolicy(reclamationDraft(saved))).toEqual(saved);
});
