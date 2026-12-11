import {
  createContext,
  useCallback,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useLocation, useMatch, useNavigate } from "react-router";
import { useToast } from "a13n-ui";
import { useAppearance } from "../appearance/react";
import { useTranslation } from "../i18n";
import { useProjects, useTransport } from "../transport/context";
import { subscribeSummaryEvents } from "../transport/events";
import { useNewDraftDetail } from "../conversations/new-draft-session";
import {
  HostActionsContext,
  HostEventsContext,
  HostViewContext,
} from "./context";
import { observePrompts } from "./host-events";
import type {
  ActiveWorkbenchTab,
  HostActions,
  HostContext,
  HostEvent,
} from "./contract";
import { useAppRegistry } from "./registry";
import { useAppSkin } from "./skins";

export type NativeAppActions = Pick<
  HostActions,
  "openWorkbenchTab" | "openHostFile" | "openNativeTab"
>;
export const RegisterNativeAppActions = createContext<
  ((actions: NativeAppActions) => () => void) | null
>(null);
export const ReportNativeAppTab = createContext<
  ((tab: ActiveWorkbenchTab | undefined) => void) | null
>(null);

export function WorkbenchAppScope({
  activeThread,
  profile,
  features,
  isMobile,
  children,
}: Pick<HostContext, "activeThread" | "profile" | "features" | "isMobile"> & {
  children: ReactNode;
}) {
  const { apps } = useAppRegistry();
  const { activeSkin } = useAppSkin();
  const projects = useProjects().data ?? [];
  const transport = useTransport();
  const { i18n } = useTranslation();
  const { dark } = useAppearance();
  const projectPath = useMatch("/projects/:projectId")?.params.projectId;
  const draftId = useMatch("/drafts/:draftId")?.params.draftId;
  const draft = useNewDraftDetail(draftId);
  const location = useLocation();
  const projectId = draftId
    ? draft.data?.defaults?.project_id
    : (activeThread?.configuration.project_id ??
      projectPath ??
      new URLSearchParams(location.search).get("project"));
  const navigate = useNavigate();
  const toast = useToast();
  const native = useRef<NativeAppActions | null>(null);
  const [activeWorkbenchTab, setActiveWorkbenchTab] =
    useState<ActiveWorkbenchTab>();
  const register = useCallback((actions: NativeAppActions) => {
    native.current = actions;
    return () => {
      if (native.current === actions) native.current = null;
    };
  }, []);
  const subscribe = useCallback(
    (listener: (event: HostEvent) => void) => {
      const summary = subscribeSummaryEvents(transport, listener);
      const prompts = observePrompts(transport, listener);
      return () => {
        summary();
        prompts();
      };
    },
    [transport],
  );
  return (
    <RegisterNativeAppActions value={register}>
      <ReportNativeAppTab value={setActiveWorkbenchTab}>
        <HostEventsContext value={subscribe}>
          <HostViewContext
            value={{
              activeProject: projects.find(
                (project) => project.project_id === projectId,
              ),
              activeProjectId: projectId || undefined,
              activeThreadId: activeThread?.thread_id,
              activeThread,
              activeWorkbenchTab,
              projects,
              theme: dark ? "dark" : "light",
              skin: activeSkin
                ? { appId: activeSkin.appId, themeId: activeSkin.themeId }
                : null,
              language: i18n.resolvedLanguage ?? "en",
              isMobile,
              profile,
              features,
            }}
          >
            <HostActionsContext
              value={{
                navigateToThread: (id) =>
                  void navigate(`/threads/${encodeURIComponent(id)}`),
                navigateToProject: (id) =>
                  void navigate(`/projects/${encodeURIComponent(id)}`),
                navigateToAppPage: (appId, pageId, subPath) => {
                  const segments = subPath?.split("/").filter(Boolean) ?? [];
                  if (
                    segments.some(
                      (segment) => segment === "." || segment === "..",
                    )
                  )
                    return;
                  const suffix = segments
                    .map((segment) => `/${encodeURIComponent(segment)}`)
                    .join("");
                  if (
                    apps.some(
                      (app) =>
                        app.entry.app_id === appId &&
                        app.contribution.pages?.some(({ id }) => id === pageId),
                    )
                  )
                    void navigate(
                      `/apps/${encodeURIComponent(appId)}/${encodeURIComponent(pageId)}${suffix}`,
                    );
                },
                openWorkbenchTab: (tab) =>
                  native.current?.openWorkbenchTab(tab),
                openHostFile: (...args) =>
                  native.current?.openHostFile(...args),
                openNativeTab: (kind) => native.current?.openNativeTab(kind),
                openNewThread: (options) => {
                  const search = new URLSearchParams();
                  if (options?.projectId !== undefined)
                    search.set("project", options.projectId);
                  if (options?.coordinator !== undefined)
                    search.set("coordinatorMode", String(options.coordinator));
                  void navigate({
                    pathname: "/new",
                    search: search.toString(),
                  });
                },
                toast: (options) => {
                  toast?.add(options);
                },
              }}
            >
              {children}
            </HostActionsContext>
          </HostViewContext>
        </HostEventsContext>
      </ReportNativeAppTab>
    </RegisterNativeAppActions>
  );
}
