import { expect, it } from "vitest";
import { defaultGroupName, groupNameError } from "./group-name";

it("normalizes punctuation in suggested group names", () => {
  const group = defaultGroupName(" My...GitHub__2 ", "github", []);
  expect(group).toBe("my-github-2");
  expect(groupNameError(group, [])).toBeUndefined();
});

it("resolves normalized and truncated collisions with readable numeric suffixes", () => {
  expect(defaultGroupName("GitHub", "github", ["github", "github-2"])).toBe(
    "github-3",
  );
  const base = "a".repeat(32);
  expect(defaultGroupName(base, "github", [base])).toBe("a".repeat(30) + "-2");
});

it.each(["a".repeat(33)])("rejects noncanonical group %s", (value) =>
  expect(groupNameError(value, [])).toBeTruthy(),
);

it("validates explicit aliases and existing reservations", () => {
  expect(groupNameError("work-github-2", [])).toBeUndefined();
  expect(groupNameError("github", ["github"])).toBe(
    "Group name is already used by another connection.",
  );
});
