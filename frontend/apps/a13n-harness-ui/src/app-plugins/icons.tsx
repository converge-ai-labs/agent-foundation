import {
  Bell,
  BookOpen,
  Bug,
  Calendar,
  ChartBar,
  ChatCircle,
  Code,
  Compass,
  Database,
  Eye,
  FileText,
  Folder,
  Gear,
  Globe,
  Heart,
  Lightning,
  ListChecks,
  MagnifyingGlass,
  PawPrint,
  Play,
  PuzzlePiece,
  Robot,
  Rocket,
  Sparkle,
  Stack,
  Star,
  TerminalWindow,
  Tray,
  Wrench,
} from "@phosphor-icons/react";
import type { ComponentType, SVGProps } from "react";

export type AppIconName =
  | "puzzle"
  | "sparkles"
  | "robot"
  | "chat"
  | "terminal"
  | "code"
  | "database"
  | "folder"
  | "file"
  | "globe"
  | "calendar"
  | "checklist"
  | "chart"
  | "bell"
  | "gear"
  | "lightning"
  | "wrench"
  | "layers"
  | "search"
  | "star"
  | "heart"
  | "paw"
  | "book"
  | "compass"
  | "bug"
  | "rocket"
  | "inbox"
  | "play"
  | "eye";

const hostIcons = {
  puzzle: PuzzlePiece,
  sparkles: Sparkle,
  robot: Robot,
  chat: ChatCircle,
  terminal: TerminalWindow,
  code: Code,
  database: Database,
  folder: Folder,
  file: FileText,
  globe: Globe,
  calendar: Calendar,
  checklist: ListChecks,
  chart: ChartBar,
  bell: Bell,
  gear: Gear,
  lightning: Lightning,
  wrench: Wrench,
  layers: Stack,
  search: MagnifyingGlass,
  star: Star,
  heart: Heart,
  paw: PawPrint,
  book: BookOpen,
  compass: Compass,
  bug: Bug,
  rocket: Rocket,
  inbox: Tray,
  play: Play,
  eye: Eye,
} satisfies Record<AppIconName, typeof PuzzlePiece>;

export type AppIcon = AppIconName | ComponentType;
export const hostIconNames: readonly AppIconName[] = Object.freeze(
  Object.keys(hostIcons) as AppIconName[],
);

export function isAppIconName(value: unknown): value is AppIconName {
  return typeof value === "string" && Object.hasOwn(hostIcons, value);
}

export function HostIcon({
  name,
  size = 16,
  ...props
}: Omit<SVGProps<SVGSVGElement>, "name" | "ref"> & {
  name: AppIconName;
  size?: number | string;
}) {
  const Icon = isAppIconName(name) ? hostIcons[name] : PuzzlePiece;
  return <Icon size={size} aria-hidden="true" {...props} />;
}
