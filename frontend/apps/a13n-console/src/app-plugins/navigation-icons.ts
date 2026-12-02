import {
  CalendarIcon,
  ChartBarIcon,
  LightningIcon,
  PuzzlePieceIcon,
  RobotIcon,
  type Icon,
} from "@phosphor-icons/react";
import type { AppNavigationIcon } from "./types";

export const appIcons: Record<AppNavigationIcon, Icon> = {
  puzzle: PuzzlePieceIcon,
  robot: RobotIcon,
  chart: ChartBarIcon,
  calendar: CalendarIcon,
  lightning: LightningIcon,
};
