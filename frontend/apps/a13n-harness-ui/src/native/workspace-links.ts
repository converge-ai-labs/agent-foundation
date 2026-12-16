import { createContext } from "react";
import type { HostChangesLink, WorkbenchPanelLink } from "../shell/page-links";

export const OpenHostChanges = createContext<
  ((target: HostChangesLink) => void) | undefined
>(undefined);

export const OpenWorkbenchPanel = createContext<
  ((target: WorkbenchPanelLink) => boolean) | undefined
>(undefined);
