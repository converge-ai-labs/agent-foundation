import { mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import ts from "typescript";
import { expect, it } from "vitest";

it("type-checks the generated SDK from an App consumer", async () => {
  const { buildAppSdk } = (await import(
    new URL("../../build-app-sdk.mjs", import.meta.url).href
  )) as { buildAppSdk(outFile: string): Promise<void> };
  const temp = mkdtempSync(
    join(process.cwd(), "node_modules/.console-sdk-test-"),
  );
  const declarations = join(temp, "index.d.ts");
  const consumer = join(temp, "consumer.ts");
  try {
    // Let TypeScript resolve the SDK's shared UI dependencies through their exports.
    symlinkSync(
      resolve("../../packages/a13n-ui/node_modules"),
      join(temp, "node_modules"),
      "junction",
    );
    await buildAppSdk(declarations);
    writeFileSync(
      consumer,
      `import {
        StatusPill, ModalFrame, PageActions, useTabParam, ResourceIdentity,
        ListRowsEmpty, ArchivedFilter, useCursor, ResourcePicker, StatePill,
        NotFoundPage, IconTile, CopyButton, CopyableId, CopyableResourceKey,
        Identifier, ResourceKeyChip, ResourceReference, avatarTint, nameInitials,
        ConflictNotice, ResourceModalTitle, useMountedModal, CodeBlock, JsonView,
        DateTimeField, SwitchField, EnabledField, TimeRangePicker, RefreshButton,
        formatDuration, bridgeVersion, type StatusPillProps,
        type StatusPillVariant, type PickerItem, type ConflictAction,
        type RangeSelection,
      } from "@a13n/console";
      const version: 1 = bridgeVersion;
      export type Props = [StatusPillProps, StatusPillVariant, PickerItem,
        ConflictAction, RangeSelection];
      export const controls = [version, StatusPill, ModalFrame, PageActions,
        useTabParam, ResourceIdentity, ListRowsEmpty, ArchivedFilter, useCursor,
        ResourcePicker, StatePill, NotFoundPage, IconTile, CopyButton, CopyableId,
        CopyableResourceKey, Identifier, ResourceKeyChip, ResourceReference,
        avatarTint, nameInitials, ConflictNotice, ResourceModalTitle,
        useMountedModal, CodeBlock, JsonView, DateTimeField, SwitchField,
        EnabledField, TimeRangePicker, RefreshButton, formatDuration];`,
    );
    const program = ts.createProgram([consumer], {
      target: ts.ScriptTarget.ES2023,
      module: ts.ModuleKind.ESNext,
      moduleResolution: ts.ModuleResolutionKind.Bundler,
      strict: true,
      skipLibCheck: true,
      noEmit: true,
      paths: { "@a13n/console": [declarations] },
    });
    expect(
      ts.formatDiagnosticsWithColorAndContext(
        ts.getPreEmitDiagnostics(program),
        {
          getCanonicalFileName: (fileName) => fileName,
          getCurrentDirectory: () => process.cwd(),
          getNewLine: () => "\n",
        },
      ),
    ).toBe("");
  } finally {
    rmSync(temp, { recursive: true, force: true });
  }
}, 90_000);
