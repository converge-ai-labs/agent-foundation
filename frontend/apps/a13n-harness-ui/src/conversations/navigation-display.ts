import { createContext } from "react";
import { Clock, Folder, GitBranch, Monitor } from "@phosphor-icons/react";
import { readPreference } from "../shell/preferences";

export const metadataFields = ["branch", "project", "host", "updated"] as const;
export type MetadataField = (typeof metadataFields)[number];
export type GroupBy = "projects" | "status" | "recent";

export const metadataIcons = {
  branch: GitBranch,
  project: Folder,
  host: Monitor,
  updated: Clock,
} as const;

export function readGrouping(): GroupBy {
  const saved = readPreference("navigation-view", "projects");
  return saved === "recent" || saved === "status" ? saved : "projects";
}

export function readMetadata(): MetadataField[] {
  const saved = readPreference("navigation-metadata", "").split(",");
  return metadataFields.filter((field) => saved.includes(field));
}

export const NavigationDisplay = createContext<{
  groupBy: GroupBy;
  metadata: readonly MetadataField[];
  projects: ReadonlyMap<string, string>;
  projectsLoaded: boolean;
  now: number;
} | null>(null);
