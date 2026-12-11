import { createContext } from "react";
import {
  Clock,
  Folder,
  GitBranch,
  LinkSimple,
  Monitor,
} from "@phosphor-icons/react";
import { readPreference } from "../shell/preferences";

export const metadataFields = [
  "branch",
  "link",
  "project",
  "host",
  "updated",
] as const;
export type MetadataField = (typeof metadataFields)[number];
export const guestMetadataFields: readonly MetadataField[] = [
  "project",
  "updated",
];
export type GroupBy = "projects" | "status" | "recent";

export const metadataIcons = {
  branch: GitBranch,
  link: LinkSimple,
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
