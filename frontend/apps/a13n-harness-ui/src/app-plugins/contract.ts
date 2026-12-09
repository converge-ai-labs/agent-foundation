import type { ComponentType, ReactNode } from "react";
import type { components } from "../api.generated";
import type { AppIcon } from "./icons";

export type Json =
  null | boolean | number | string | Json[] | { [key: string]: Json };
export type AppText = string | Readonly<Record<string, string>>;
export function appText(text: AppText, language: string): string {
  return typeof text === "string"
    ? text
    : (text[language] ??
        text[language.split("-")[0]!] ??
        text.en ??
        Object.values(text)[0] ??
        "");
}
export type AppCard = components["schemas"]["AppCard"];
export type PromptSubmitted = {
  type: "prompt_submitted";
  threadId: string;
  projectId?: string;
  sourceId: string;
};
export type HostEvent =
  components["schemas"]["SummaryInvalidation"] | PromptSubmitted | undefined;
export type ActiveWorkbenchTab =
  | { kind: "file"; path: string }
  | { kind: "changes"; path?: string }
  | { kind: "files" | "terminal" | "browser" }
  | { kind: "app"; appId: string; tabId: string; instanceKey?: string };
export type HostProject = components["schemas"]["ProjectSummary"];
export type HostContext = {
  activeProject?: HostProject;
  activeProjectId?: string;
  activeThreadId?: string;
  activeWorkbenchTab?: ActiveWorkbenchTab;
  activeThread?: components["schemas"]["ThreadSummary"];
  projects: readonly HostProject[];
  theme: "light" | "dark";
  skin: Readonly<{ appId: string; themeId: string }> | null;
  language: string;
  isMobile: boolean;
  profile: Readonly<{ display_name: string; color: string }>;
  features: Readonly<
    NonNullable<components["schemas"]["ListenerStatus"]["features"]>
  >;
};
export type AppTabTarget = {
  appId: string;
  tabId: string;
  instanceKey?: string;
  params?: Record<string, Json>;
};
export type WorkbenchTabContext = {
  tabId: string;
  instanceKey?: string;
  params?: Readonly<Record<string, Json>>;
  setTitle(title: string): void;
  close(): void;
};
export type HostActions = {
  navigateToThread(threadId: string): void;
  navigateToProject(projectId: string): void;
  navigateToAppPage(appId: string, pageId: string, subPath?: string): void;
  openWorkbenchTab(target: AppTabTarget): void;
  openHostFile(path: string, options?: { line?: number }): void;
  openNewThread(options?: { projectId?: string; coordinator?: boolean }): void;
  openNativeTab(kind: "files" | "changes" | "terminal" | "browser"): void;
  toast(options: {
    title: string;
    description?: string;
    type?: "success" | "error" | "info" | "warning";
  }): void;
};
export type PeerResult =
  | { status: "ok"; value: Json }
  | { status: "missing" | "unavailable" | "incompatible" | "failed" };
export type AppContext = {
  appId: string;
  name: string;
  version: string;
  request(path: string, init?: RequestInit): Promise<Response>;
  hostRequest(path: string, init?: RequestInit): Promise<Response>;
  connectWebSocket(
    path: string,
    options?: {
      signal?: AbortSignal;
      onMessage?: (event: MessageEvent) => void;
    },
  ): Promise<WebSocket>;
  assetUrl(path: string): string;
  queryKey(...key: Json[]): readonly unknown[];
  storage: Pick<Storage, "getItem" | "setItem" | "removeItem">;
  peer: {
    call(
      appId: string,
      capability: string,
      majorVersion: number,
      payload: Json,
      signal?: AbortSignal,
    ): Promise<PeerResult>;
  };
};
export type PeerHandlerContext = { peer: AppContext["peer"] };
type View = {
  id: string;
  label: AppText;
  component: ComponentType;
  icon?: AppIcon;
};
export type SidebarItem = {
  pageId: string;
  label?: AppText;
  icon?: AppIcon;
  badge?: ComponentType;
};
export type AppWorkbenchTab = View & {
  singleton?: boolean;
  description?: AppText;
};
export type AppComposerContext = {
  getText(): string;
  replaceText(text: string): void;
  insertText(text: string, options?: { at?: "selection" | "end" }): void;
};
export type AppComposerAction = {
  id: string;
  label: AppText;
  icon?: AppIcon;
} & (
  | {
      kind: "button" | "toggle";
      run(context: AppComposerContext, pressed: boolean): void | Promise<void>;
    }
  | { kind: "popover"; component: ComponentType<AppComposerContext> }
);
export type AppNotification = {
  id: string;
  kind: "inbox" | "root_operation";
  status: string;
  title: string;
  message: string;
  expiresAt: number;
  threadId?: string;
  projectId?: string;
  inboxItemId?: string;
  urgent: boolean;
  dismiss(): void;
  open(): void;
};
export type HostNotificationEvent = {
  type: "arrived" | "opened" | "dismissed";
  notice: Readonly<Omit<AppNotification, "open" | "dismiss">>;
};
export type NotificationPresenter = {
  accepts?(notice: AppNotification): boolean;
  component: ComponentType<{
    notice: AppNotification;
    decline(): void;
    portalTarget: HTMLElement;
  }>;
};
export type AppContribution = {
  sidebarItems?: readonly SidebarItem[];
  pages?: readonly View[];
  workbenchTabs?: readonly AppWorkbenchTab[];
  overlays?: readonly {
    id: string;
    component: ComponentType;
    managedCompanion?: true;
    label?: AppText;
  }[];
  settings?: readonly View[];
  headerActions?: readonly {
    id: string;
    label: AppText;
    component: ComponentType;
  }[];
  composerActions?: readonly AppComposerAction[];
  appCards?: readonly {
    kind: string;
    schemaVersion: number;
    component: ComponentType<{ card: AppCard }>;
  }[];
  home?: ComponentType;
  notificationPresenter?: NotificationPresenter;
  exports?: readonly {
    capability: string;
    majorVersion: number;
    handler(
      payload: Json,
      signal: AbortSignal,
      context: PeerHandlerContext,
    ): Json | Promise<Json>;
  }[];
};
export function defineApp(contribution: AppContribution): AppContribution {
  return contribution;
}
export type AppViewFallback = ReactNode;
