/** Public prebuilt ESM interface, resolved through @a13n/harness-ui. */
import * as React from "react";
export { React };
export {
  createContext,
  createElement,
  Fragment,
  lazy,
  memo,
  Suspense,
  use,
  useCallback,
  useContext,
  useDeferredValue,
  useEffect,
  useEffectEvent,
  useId,
  useLayoutEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
  useSyncExternalStore,
  useTransition,
} from "react";
export type { ComponentType, ReactNode } from "react";
export { createPortal } from "react-dom";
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
  useMatch,
} from "react-router";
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
  Badge,
  StatusPill,
  ModalFrame,
  Menu,
  MenuTrigger,
  MenuPopup,
  MenuItem,
  MenuGroup,
  MenuGroupLabel,
  MenuSeparator,
  MenuCheckboxItem,
  MenuRadioGroup,
  MenuRadioItem,
  MenuSub,
  MenuSubTrigger,
  MenuSubPopup,
  Tooltip,
  TooltipTrigger,
  TooltipPopup,
  TooltipProvider,
  Tabs,
  TabsList,
  TabsTab,
  TabsPanel,
  useToast,
  useMediaQuery,
} from "a13n-ui";
export { PageHeader, ErrorNotice } from "../shell/ui";
export { SettingsSection, SettingsRow } from "../shell/settings";
export { appText, defineApp } from "./contract";
export {
  HostIcon,
  hostIconNames,
  type AppIcon,
  type AppIconName,
} from "./icons";
export type {
  ActiveWorkbenchTab,
  AppCard,
  AppComposerAction,
  AppComposerContext,
  AppContext,
  AppContribution,
  AppNotification,
  AppTabTarget,
  AppText,
  AppWorkbenchTab,
  HostActions,
  HostContext,
  HostEvent,
  HostNotificationEvent,
  PromptSubmitted,
  HostProject,
  Json,
  NotificationPresenter,
  PeerHandlerContext,
  PeerResult,
  SidebarItem,
  WorkbenchTabContext,
} from "./contract";
export {
  useApp,
  useHostActions,
  useHostContext,
  useHostEvents,
  useWorkbenchTab,
} from "./context";
export {
  useModels,
  useAgents,
  ModelPicker,
  AgentPicker,
} from "./resource-pickers";
export { useAppThread, type AppThreadMessage } from "./app-thread";
export {
  useHostActivity,
  type HostActivity,
  type ActivePhase,
} from "./host-activity";
export { useHostNotifications } from "./host-events";
export const bridgeVersion = 1;
