/** Public prebuilt ESM interface. Import this through @a13n/console. */
import * as React from "react";
export { React };
export {
  createElement,
  createContext,
  useContext,
  useState,
  useEffect,
  useMemo,
  useCallback,
  useRef,
  useId,
  lazy,
  Suspense,
  Fragment,
} from "react";
export type { ReactNode, ComponentType } from "react";
export {
  useQuery,
  useMutation,
  useQueryClient,
  useInfiniteQuery,
  queryOptions,
  infiniteQueryOptions,
} from "@tanstack/react-query";
export {
  Link,
  NavLink,
  Outlet,
  useNavigate,
  useLocation,
  useParams,
  useSearchParams,
} from "react-router";
export { useTranslation, Trans } from "react-i18next";
export {
  Button,
  Input,
  Textarea,
  Switch,
  Checkbox,
  Select,
  SelectButton,
  SelectTrigger,
  SelectValue,
  SelectPopup,
  SelectContent,
  SelectItem,
  SelectSeparator,
  SelectGroup,
  SelectGroupLabel,
  SelectLabel,
  ChoiceField,
  SearchPicker,
  SegmentedControl,
  FormField,
  ReadOnlyField,
  QuantityInput,
  UnitInput,
  formatBytes,
  formatCount,
  Field,
  FieldLabel,
  FieldItem,
  FieldDescription,
  FieldError,
  FieldControl,
  FieldValidity,
  Label,
  Badge,
  StatusPill,
  ModalFrame,
  useToast,
  type StatusPillProps,
  type StatusPillVariant,
  type SelectButtonProps,
  type SegmentedControlOption,
  type SegmentedControlProps,
  type QuantityInputProps,
  type UnitInputProps,
  type QuantityMessages,
  type QuantityUnitOption,
  type ByteUnit,
  type DurationUnit,
  type ByteBase,
  type DurationBase,
  type QuantityParts,
  type ComposedQuantity,
} from "a13n-ui";
export {
  DetailHeader,
  DetailLayout,
  DetailPage,
  Page,
  PageActions,
  useTabParam,
  Panel,
  Rail,
  RailNote,
  RailRow,
  RailSection,
  SaveBar,
  Section,
  SectionGroup,
  Sections,
  type DetailTab,
} from "../shared/page";
export {
  CollectionFooter,
  Empty,
  ListRow,
  ListRows,
  ListRowsEmpty,
  ResourceIdentity,
  ArchivedFilter,
  useCursor,
  ResourcePicker,
  type PickerItem,
  Pagination,
  ResourceTable,
  SortButton,
  Toolbar,
  type ResourceColumn,
} from "../shared/collection";
export { FieldHelp } from "../shared/forms/field-help";
export { CodeBlock } from "../shared/forms/code-block";
export { DateTimeField } from "../shared/forms/date-time-field";
export { SwitchField } from "../shared/forms/switch-field";
export { EnabledField } from "../shared/forms/enabled-field";
export { FormActions, JsonView, TextAreaField } from "../shared/forms/form";
export { FormSection } from "../shared/forms/form-section";
export {
  ByteSizeInput,
  DurationInput,
  ByteSizeField,
  DurationField,
  UnitNumberField,
  type ByteSizeInputProps,
  type DurationInputProps,
  type ByteSizeFieldProps,
  type DurationFieldProps,
  type UnitNumberFieldProps,
} from "../shared/forms/quantity-input";
export {
  Confirm,
  ConflictNotice,
  ResourceModalTitle,
  useMountedModal,
  type ConflictAction,
} from "../shared/dialogs";
export {
  IconTile,
  CopyButton,
  CopyableId,
  CopyableResourceKey,
  Identifier,
  ResourceKeyChip,
  ResourceReference,
  avatarTint,
  nameInitials,
} from "../shared/identity";
export {
  TimeRangePicker,
  RefreshButton,
  formatDuration,
  type RangeSelection,
} from "../shared/time-range";
export {
  ErrorNotice,
  ErrorPage,
  ErrorToast,
  InlineLoading,
  Loading,
  NotFoundPage,
  StatePill,
  Timestamp,
} from "../shared/feedback";
export { ApiError, ProtocolError } from "../service-client";
export { useAuth } from "../auth/context";
export { useAccess, useWorkspace } from "../layout/workspace";
import {
  useAppearance as useConsoleAppearance,
  type LegacyThemeMode,
} from "../layout/appearance";

/** Bridge v1 compatible appearance hook; omits host-internal plugin theme mutators. */
export function useAppearance(): {
  theme: LegacyThemeMode;
  setTheme: (theme: LegacyThemeMode) => void;
  dark: boolean;
  activeThemeRef: string | null;
} {
  const appearance = useConsoleAppearance();
  return {
    theme: appearance.resolved.followingSystem
      ? "system"
      : appearance.dark
        ? "dark"
        : "light",
    setTheme: (mode) => appearance.setTheme(mode),
    dark: appearance.dark,
    activeThemeRef: appearance.activeTheme?.ref ?? null,
  };
}
export { useApp } from "./context";
export type {
  AppContribution,
  AppNavigationIcon,
  AppPage,
  AppSettings,
  AppText,
} from "./types";
export const bridgeVersion = 1;
