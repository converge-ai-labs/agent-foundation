import { expect, it } from "vitest";
import * as bridge from "./bridge";

it("exposes the shared page, resource, editor and time controls on bridge v1", () => {
  expect(bridge.bridgeVersion).toBe(1);
  const controls = [
    bridge.StatusPill,
    bridge.ModalFrame,
    bridge.PageActions,
    bridge.useTabParam,
    bridge.ResourceIdentity,
    bridge.ListRowsEmpty,
    bridge.ArchivedFilter,
    bridge.useCursor,
    bridge.ResourcePicker,
    bridge.StatePill,
    bridge.NotFoundPage,
    bridge.IconTile,
    bridge.CopyButton,
    bridge.CopyableId,
    bridge.CopyableResourceKey,
    bridge.Identifier,
    bridge.ResourceKeyChip,
    bridge.ResourceReference,
    bridge.avatarTint,
    bridge.nameInitials,
    bridge.ConflictNotice,
    bridge.ResourceModalTitle,
    bridge.useMountedModal,
    bridge.CodeBlock,
    bridge.JsonView,
    bridge.DateTimeField,
    bridge.SwitchField,
    bridge.EnabledField,
    bridge.TimeRangePicker,
    bridge.RefreshButton,
    bridge.formatDuration,
  ];
  for (const control of controls) expect(control).toBeDefined();
});
