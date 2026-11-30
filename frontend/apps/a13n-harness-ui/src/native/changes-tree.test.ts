import { expect, it } from "vitest";
import {
  ancestorDirectoryPaths,
  buildChangeTree,
  flattenChangeTree,
} from "./changes-tree";

it("compacts single-child directory chains and orders directories before files", () => {
  const entries = [
    { path: "README.md" },
    { path: "frontend/apps/a13n-harness-ui/src/native/files.tsx" },
    { path: "frontend/apps/a13n-harness-ui/src/native/changes.tsx" },
    { path: "frontend/apps/a13n-harness-ui/src/shell/ui.tsx" },
    { path: "packages/only/deep/leaf.py" },
  ];
  const tree = buildChangeTree(entries);
  expect(tree).toEqual([
    {
      kind: "directory",
      path: "frontend/apps/a13n-harness-ui/src",
      label: "frontend/apps/a13n-harness-ui/src",
      children: [
        {
          kind: "directory",
          path: "frontend/apps/a13n-harness-ui/src/native",
          label: "native",
          children: [
            {
              kind: "file",
              path: "frontend/apps/a13n-harness-ui/src/native/changes.tsx",
              name: "changes.tsx",
              sameDirectoryFrom: null,
              movedFrom: null,
              entry: entries[2],
            },
            {
              kind: "file",
              path: "frontend/apps/a13n-harness-ui/src/native/files.tsx",
              name: "files.tsx",
              sameDirectoryFrom: null,
              movedFrom: null,
              entry: entries[1],
            },
          ],
        },
        {
          kind: "directory",
          path: "frontend/apps/a13n-harness-ui/src/shell",
          label: "shell",
          children: [
            {
              kind: "file",
              path: "frontend/apps/a13n-harness-ui/src/shell/ui.tsx",
              name: "ui.tsx",
              sameDirectoryFrom: null,
              movedFrom: null,
              entry: entries[3],
            },
          ],
        },
      ],
    },
    {
      kind: "directory",
      path: "packages/only/deep",
      label: "packages/only/deep",
      children: [
        {
          kind: "file",
          path: "packages/only/deep/leaf.py",
          name: "leaf.py",
          sameDirectoryFrom: null,
          movedFrom: null,
          entry: entries[4],
        },
      ],
    },
    {
      kind: "file",
      path: "README.md",
      name: "README.md",
      sameDirectoryFrom: null,
      movedFrom: null,
      entry: entries[0],
    },
  ]);

  expect(flattenChangeTree(tree).map((entry) => entry.path)).toEqual([
    "frontend/apps/a13n-harness-ui/src/native/changes.tsx",
    "frontend/apps/a13n-harness-ui/src/native/files.tsx",
    "frontend/apps/a13n-harness-ui/src/shell/ui.tsx",
    "packages/only/deep/leaf.py",
    "README.md",
  ]);
});

it("keeps a directory uncompacted when it contains both a file and a single subdirectory", () => {
  const tree = buildChangeTree([
    { path: "src/index.ts" },
    { path: "src/native/changes.tsx" },
  ]);
  expect(tree).toMatchObject([
    {
      kind: "directory",
      path: "src",
      label: "src",
      children: [
        {
          kind: "directory",
          path: "src/native",
          label: "native",
          children: [{ kind: "file", name: "changes.tsx" }],
        },
        { kind: "file", name: "index.ts" },
      ],
    },
  ]);
});

it("distinguishes same-directory renames, cross-directory moves, and summarized directories", () => {
  const tree = buildChangeTree([
    { path: "src/new.ts", original_path: "src/old.ts" },
    { path: "src/moved.ts", original_path: "legacy/dir/moved.ts" },
    { path: "build/dist/" },
  ]);
  expect(tree).toMatchObject([
    {
      kind: "directory",
      path: "build",
      label: "build",
      children: [
        {
          kind: "file",
          path: "build/dist/",
          name: "dist/",
          sameDirectoryFrom: null,
          movedFrom: null,
        },
      ],
    },
    {
      kind: "directory",
      path: "src",
      label: "src",
      children: [
        {
          kind: "file",
          path: "src/moved.ts",
          name: "moved.ts",
          sameDirectoryFrom: null,
          movedFrom: "legacy/dir/moved.ts",
        },
        {
          kind: "file",
          path: "src/new.ts",
          name: "new.ts",
          sameDirectoryFrom: "old.ts",
          movedFrom: null,
        },
      ],
    },
  ]);
});

it("computes ancestor directory paths for files and summarized directories", () => {
  expect(ancestorDirectoryPaths("README.md")).toEqual([]);
  expect(ancestorDirectoryPaths("a/b/c/file.ts")).toEqual([
    "a",
    "a/b",
    "a/b/c",
  ]);
  expect(ancestorDirectoryPaths("a/b/dist/")).toEqual(["a", "a/b"]);
});
