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
  useToast,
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
  Pagination,
  ResourceTable,
  SortButton,
  Toolbar,
  type ResourceColumn,
} from "../shared/collection";
export {
  FieldHelp,
  FormActions,
  FormSection,
  TextAreaField,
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
} from "../shared/forms";
export { Confirm } from "../shared/dialogs";
export {
  ErrorNotice,
  ErrorPage,
  ErrorToast,
  InlineLoading,
  Loading,
  Timestamp,
} from "../shared/feedback";
export { ApiError, ProtocolError } from "../service-client";
export { useAuth } from "../auth/context";
export { useAccess, useWorkspace } from "../layout/workspace";
export { useAppearance } from "../layout/appearance";
export { useApp } from "./context";
export type {
  AppContribution,
  AppNavigationIcon,
  AppPage,
  AppSettings,
  AppText,
} from "./types";
export const bridgeVersion = 1;
