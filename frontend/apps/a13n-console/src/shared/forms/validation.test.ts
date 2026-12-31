import { expect, it } from "vitest";
import { validateSettings } from "./validation";

const schema = { $ref: "service#/components/schemas/VmMount" };

function validateMount(source: string, target: string) {
  validateSettings(schema, { source, target, access: "read_only" });
}

it.each([
  "/",
  "/workspace/project with spaces/项目",
  "/C:/",
  "/d:/workspace",
  "/UNC/server/share/",
  "/UNC/server/share/folder",
])("accepts the canonical EIP path %j in a VM mount", (path) => {
  expect(() => validateMount(path, path)).not.toThrow();
});

it.each([
  "",
  "workspace/project",
  "C:/workspace",
  "C:\\workspace",
  "//server/share",
  "/work\0space",
  "/workspace//project",
  "/workspace/./project",
  "/workspace/../project",
  "/workspace/.",
  "/workspace/..",
  "/workspace/",
  "/C:/workspace/",
  "/UNC/server/",
  "/UNC/server/../",
  "/UNC/server/share/folder/",
])("rejects the noncanonical EIP path %j in a VM mount", (path) => {
  expect(() => validateMount(path, "/valid")).toThrow(
    /settings\/source.*eip-absolute-path/,
  );
  expect(() => validateMount("/valid", path)).toThrow(
    /settings\/target.*eip-absolute-path/,
  );
});
