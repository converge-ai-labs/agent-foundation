import {
  PulseIcon,
  PuzzlePieceIcon,
  IdentificationBadgeIcon,
  RobotIcon,
  ClipboardTextIcon,
  StackIcon,
  EyeIcon,
  FolderSimpleIcon,
  DevicesIcon,
  GearSixIcon,
  SlidersIcon,
  ShieldCheckIcon,
  SlidersHorizontalIcon,
  TranslateIcon,
  UserIcon,
  UsersIcon,
  WebhooksLogoIcon,
  type Icon,
} from "@phosphor-icons/react";
import { useTranslation } from "react-i18next";
import { appIcons } from "../../app-plugins/navigation-icons";
import { workspacePath } from "../../shared/paths";
import type { Schema } from "../../shared/api";
import { useOptionalAccess } from "../../layout/workspace";
import { useAppSettings } from "../../app-plugins/views";
import { settingsKey } from "../../app-plugins/types";

export type SettingsScope = "personal" | "workspace" | "organization";

/**
 * One settings section: its URL segment, how it reads in the navigation, and
 * the title and one-line description the content column carries.
 */
export type SettingsSectionDefinition = {
  /** URL segment under the scope's settings path. */
  value: string;
  /** Navigation label. */
  label: string;
  /** Content title when it differs from the navigation label. */
  title?: string;
  description?: string;
  icon: Icon;
  permission?: Schema["Verb"];
};

const sections: Record<SettingsScope, SettingsSectionDefinition[]> = {
  personal: [
    {
      value: "preferences",
      label: "Preferences",
      description: "Choose how Console looks and feels.",
      icon: SlidersHorizontalIcon,
    },
    {
      value: "language",
      label: "Language",
      description: "Used for navigation, dates, and controls.",
      icon: TranslateIcon,
    },
    {
      value: "profile",
      label: "Profile",
      description: "Manage your name and image.",
      icon: UserIcon,
    },
    {
      value: "security",
      label: "Security",
      description: "Manage how you sign in and keep your account secure.",
      icon: ShieldCheckIcon,
    },
    {
      value: "sessions",
      label: "Login sessions",
      description: "Manage browsers signed in to your account.",
      icon: DevicesIcon,
    },
    {
      value: "activity",
      label: "Activity",
      description: "Review recent security activity on your account.",
      icon: PulseIcon,
    },
  ],
  workspace: [
    {
      value: "general",
      label: "General",
      description: "Manage this workspace's name and icon.",
      icon: GearSixIcon,
    },
    {
      value: "providers",
      label: "Providers",
      icon: SlidersIcon,
    },
    {
      value: "media-understanding",
      label: "Media understanding",
      description:
        "Models that read images, video and audio for agents whose model cannot.",
      icon: EyeIcon,
      permission: "read",
    },
    {
      value: "files",
      label: "Files",
      icon: FolderSimpleIcon,
      permission: "read",
    },
    {
      value: "members",
      label: "Members",
      description: "Manage the people who can access this workspace.",
      icon: UsersIcon,
      permission: "admin",
    },
    {
      value: "member-keys",
      label: "Member keys",
      description: "Review and revoke workspace members’ API keys.",
      icon: IdentificationBadgeIcon,
      permission: "admin",
    },
    {
      value: "service-accounts",
      label: "Service accounts",
      description: "Dedicated identities for applications and automation.",
      icon: RobotIcon,
      permission: "admin",
    },
    {
      value: "webhooks",
      label: "Webhooks",
      description:
        "Send Run and Attempt lifecycle changes to your application.",
      icon: WebhooksLogoIcon,
      permission: "admin",
    },
    {
      value: "audit",
      label: "Audit",
      description: "Review changes to access and account security.",
      icon: ClipboardTextIcon,
      permission: "admin",
    },
  ],
  organization: [
    {
      value: "app-plugins",
      label: "App plugins",
      description: "Enable installed apps for this organization.",
      icon: PuzzlePieceIcon,
    },
    {
      value: "general",
      label: "General",
      description: "Manage this organization's name and icon.",
      icon: GearSixIcon,
    },
    {
      value: "members",
      label: "Members",
      description: "Manage the people who belong to this organization.",
      icon: UsersIcon,
    },
    {
      value: "workspaces",
      label: "Workspaces",
      description: "Separate resources, members, and work into workspaces.",
      icon: StackIcon,
    },
    {
      value: "audit",
      label: "Audit",
      description: "Review changes to access and account security.",
      icon: ClipboardTextIcon,
    },
  ],
};

/**
 * Section labels by scope and URL segment, so the document title can name the
 * settings section a reader is on.
 */
export const settingsSectionLabels: Record<
  SettingsScope,
  Record<string, string>
> = {
  personal: Object.fromEntries(
    sections.personal.map((item) => [item.value, item.label]),
  ),
  workspace: Object.fromEntries(
    sections.workspace.map((item) => [item.value, item.label]),
  ),
  organization: Object.fromEntries(
    sections.organization.map((item) => [item.value, item.label]),
  ),
};

/** The section a path segment names, when this scope renders it. */
export function resolveSection(
  scope: SettingsScope,
  value: string | null | undefined,
): string | undefined {
  return sections[scope].some((item) => item.value === value)
    ? (value ?? undefined)
    : undefined;
}

export function useSettingsNavigation() {
  const { t } = useTranslation();
  const access = useOptionalAccess();
  const workspace = access?.workspace;
  const localize = (section: SettingsSectionDefinition) => ({
    ...section,
    label: t(section.label),
    title: section.title ? t(section.title) : undefined,
    description: section.description ? t(section.description) : undefined,
  });
  const workspaceApps = useAppSettings("workspace");
  const organizationApps = useAppSettings("organization");
  const appSections = (
    items: typeof workspaceApps,
  ): SettingsSectionDefinition[] =>
    items.map((section) => ({
      value: settingsKey(section.appId, section.id),
      label: section.label,
      description: section.description,
      icon: appIcons[section.navigationIcon ?? "puzzle"],
    }));
  return [
    {
      scope: "personal" as const,
      label: t("Personal"),
      path: "/settings",
      sections: sections.personal.map(localize),
    },
    ...(workspace
      ? [
          {
            scope: "workspace" as const,
            label: t("Workspace"),
            path: `${workspacePath(workspace)}/settings`,
            sections: [
              ...sections.workspace
                .filter(
                  (item) => !item.permission || access.can(item.permission),
                )
                .map(localize),
              ...appSections(workspaceApps),
            ],
          },
        ]
      : []),
    ...(access?.organizationCan("admin")
      ? [
          {
            scope: "organization" as const,
            label: t("Organization"),
            path: "/organization/settings",
            sections: [
              ...sections.organization.map(localize),
              ...appSections(organizationApps),
            ],
          },
        ]
      : []),
  ];
}
