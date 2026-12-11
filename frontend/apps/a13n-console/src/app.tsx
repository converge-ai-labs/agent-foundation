import { Button, ToastProvider, TooltipProvider } from "a13n-ui";
import { CompassIcon } from "@phosphor-icons/react";
import { lazy, Suspense, useEffect } from "react";
import { useTranslation } from "react-i18next";
import {
  BrowserRouter,
  Link,
  Navigate,
  Outlet,
  Route,
  Routes,
  useLocation,
} from "react-router";
import "./app.css";
import { AuthProvider, useAuth } from "./auth/context";
import { AppPluginsProvider } from "./app-plugins/registry";
import { AppRoute, WorkspaceHome } from "./app-plugins/views";
import { JoinPage } from "./auth/join";
import { AuthPage } from "./auth/pages";
import { ConnectionAuthorizationCallback } from "./features/connections/callback";
import { AppearanceProvider } from "./layout/appearance";
import { Shell } from "./layout/shell";
import { WorkspaceProvider, useWorkspace } from "./layout/workspace";
import { Empty } from "./shared/collection";
import { ErrorPage, Loading, NotFoundPage } from "./shared/feedback";
import { Page } from "./shared/page";

const ModelsPage = lazy(() =>
  import("./features/models/page").then((module) => ({
    default: module.ModelsPage,
  })),
);
const SchedulesPage = lazy(() =>
  import("./features/schedules/list").then((module) => ({
    default: module.SchedulesPage,
  })),
);
const ScheduleDetail = lazy(() =>
  import("./features/schedules/detail").then((module) => ({
    default: module.ScheduleDetail,
  })),
);
const Agents = lazy(() =>
  import("./features/agents/list").then((module) => ({
    default: module.Agents,
  })),
);
const AgentDetail = lazy(() =>
  import("./features/agents/detail").then((module) => ({
    default: module.AgentDetail,
  })),
);
const CreateAgent = lazy(() =>
  import("./features/agents/detail").then((module) => ({
    default: module.CreateAgent,
  })),
);
const ApiKeysPage = lazy(() =>
  import("./features/settings/keys").then((module) => ({
    default: module.ApiKeysPage,
  })),
);
const PersonalSettings = lazy(() =>
  import("./features/settings/personal").then((module) => ({
    default: module.PersonalSettings,
  })),
);
const OrganizationSettings = lazy(() =>
  import("./features/settings/pages").then((module) => ({
    default: module.OrganizationSettings,
  })),
);
const WorkspaceSettings = lazy(() =>
  import("./features/settings/pages").then((module) => ({
    default: module.WorkspaceSettings,
  })),
);
const SkillsPage = lazy(() =>
  import("./features/skills/page").then((module) => ({
    default: module.SkillsPage,
  })),
);
const SkillDetail = lazy(() =>
  import("./features/skills/page").then((module) => ({
    default: module.SkillDetail,
  })),
);
const BuiltinSkillDetail = lazy(() =>
  import("./features/skills/builtin-detail").then((module) => ({
    default: module.BuiltinSkillDetail,
  })),
);
const MemorySpacesPage = lazy(() =>
  import("./features/memories/spaces").then((module) => ({
    default: module.MemorySpacesPage,
  })),
);
const MemorySpaceDetail = lazy(() =>
  import("./features/memories/space-detail").then((module) => ({
    default: module.MemorySpaceDetail,
  })),
);
const MemoriesPage = lazy(() =>
  import("./features/memories/page").then((module) => ({
    default: module.MemoriesPage,
  })),
);
const MemoryDetail = lazy(() =>
  import("./features/memories/page").then((module) => ({
    default: module.MemoryDetail,
  })),
);
const OrganizationReviewPage = lazy(() =>
  import("./features/memories/organization-review").then((module) => ({
    default: module.OrganizationReviewPage,
  })),
);
const CreateEnvironmentTemplate = lazy(() =>
  import("./features/environments/template-create").then((module) => ({
    default: module.CreateEnvironmentTemplate,
  })),
);
const EnvironmentsPage = lazy(() =>
  import("./features/environments/page").then((module) => ({
    default: module.EnvironmentsPage,
  })),
);
const BrowsersPage = lazy(() =>
  import("./features/browsers/page").then((module) => ({
    default: module.BrowsersPage,
  })),
);
const CredentialsPage = lazy(() =>
  import("./features/credentials/page").then((module) => ({
    default: module.CredentialsPage,
  })),
);
const CredentialDetail = lazy(() =>
  import("./features/credentials/detail").then((module) => ({
    default: module.CredentialDetail,
  })),
);
const ConnectionsPage = lazy(() =>
  import("./features/connections/page").then((module) => ({
    default: module.ConnectionsPage,
  })),
);
const DataSourcesPage = lazy(() =>
  import("./features/monitoring/sources").then((module) => ({
    default: module.DataSourcesPage,
  })),
);
const DevicesPage = lazy(() =>
  import("./features/monitoring/devices").then((module) => ({
    default: module.DevicesPage,
  })),
);
const DashboardsPage = lazy(() =>
  import("./features/monitoring/page").then((module) => ({
    default: module.DashboardsPage,
  })),
);
const UsagePage = lazy(() =>
  import("./features/usage/page").then((module) => ({
    default: module.UsagePage,
  })),
);

const FindingsPage = lazy(() =>
  import("./features/findings/page").then((module) => ({
    default: module.FindingsPage,
  })),
);
const FindingDetail = lazy(() =>
  import("./features/findings/detail").then((module) => ({
    default: module.FindingDetail,
  })),
);

const TracesPage = lazy(() =>
  import("./features/traces/page").then((module) => ({
    default: module.TracesPage,
  })),
);
const TraceDetailPage = lazy(() =>
  import("./features/traces/detail").then((module) => ({
    default: module.TraceDetailPage,
  })),
);
const ConversationsPage = lazy(() =>
  import("./features/conversations/page").then((module) => ({
    default: module.ConversationsPage,
  })),
);
const NewConversation = lazy(() =>
  import("./features/conversations/page").then((module) => ({
    default: module.NewConversation,
  })),
);
const SessionLayout = lazy(() =>
  import("./features/conversations/page").then((module) => ({
    default: module.SessionLayout,
  })),
);
const ThreadLayout = lazy(() =>
  import("./features/conversations/page").then((module) => ({
    default: module.ThreadLayout,
  })),
);
const RunPage = lazy(() =>
  import("./features/conversations/transcript").then((module) => ({
    default: module.RunPage,
  })),
);

export function Authenticated() {
  const auth = useAuth();
  const { pathname, search, hash } = useLocation();
  const { t } = useTranslation();
  if (auth.isPending) return <Loading page />;
  if (auth.anonymous)
    return (
      <Navigate
        to="/login"
        replace
        state={
          auth.explicitlySignedOut
            ? null
            : { returnTo: { pathname, search, hash } }
        }
      />
    );
  if (auth.error && !auth.data)
    return (
      <ErrorPage
        error={auth.error}
        actions={
          <Button onClick={() => void auth.refetch()}>{t("Try again")}</Button>
        }
      />
    );
  return <Outlet key={auth.data?.sessionVersion} />;
}
function WorkspaceShell() {
  return (
    <WorkspaceProvider>
      <AppPluginsProvider>
        <Shell />
      </AppPluginsProvider>
    </WorkspaceProvider>
  );
}
/** Inside a workspace the shell stays, so the way back is its first page. */
function NotFound() {
  const { t } = useTranslation();
  const { basePath } = useWorkspace();
  return (
    <Page title={t("Page not found")}>
      <Empty
        icon={<CompassIcon aria-hidden="true" />}
        title={t("Nothing at this address")}
        description={t("The link may be out of date, or the page has moved.")}
        action={
          <Button render={<Link to={`${basePath}/agents`} />}>
            {t("Go to agents")}
          </Button>
        }
      />
    </Page>
  );
}
/** Outside the shell nothing else on screen leads anywhere, so it offers the way in. */
function MissingPage() {
  const { t } = useTranslation();
  return (
    <NotFoundPage
      title={t("Page not found")}
      description={t("The link may be out of date, or the page has moved.")}
      actions={<Button render={<Link to="/" />}>{t("Open Console")}</Button>}
    />
  );
}
export function App() {
  return (
    <AppearanceProvider>
      <AppContent />
    </AppearanceProvider>
  );
}
function AppContent() {
  const { i18n } = useTranslation();
  useEffect(() => {
    document.documentElement.lang = i18n.resolvedLanguage ?? "en";
  }, [i18n.resolvedLanguage]);
  return (
    <div className="isolate">
      <a href="#main-content" className="skip-link">
        {i18n.t("Skip to content")}
      </a>
      <ToastProvider closeLabel={i18n.t("Dismiss")}>
        <TooltipProvider>
          <BrowserRouter>
            <AuthProvider>
              <Suspense fallback={<Loading page />}>
                <Routes>
                  <Route
                    path="/connections/callback"
                    element={<ConnectionAuthorizationCallback />}
                  />
                  {[
                    "/login",
                    "/forgot-password",
                    "/reset-password",
                    "/confirm-email",
                    "/invitations/:invitationId/accept",
                  ].map((path) => (
                    <Route
                      key={path}
                      path={path}
                      element={<AuthPage key={path} />}
                    />
                  ))}
                  <Route path="/join/:inviteLinkId" element={<JoinPage />} />
                  <Route element={<Authenticated />}>
                    <Route
                      path="/workspace/:workspaceId"
                      element={<WorkspaceShell />}
                    >
                      <Route index element={<WorkspaceHome />} />
                      <Route
                        path="apps/:appId/:pageId/*"
                        element={<AppRoute />}
                      />
                      <Route path="agents" element={<Agents />} />
                      <Route path="browsers" element={<BrowsersPage />} />
                      <Route path="agents/new" element={<CreateAgent />} />
                      <Route path="agents/:agentId" element={<AgentDetail />} />
                      <Route path="schedules" element={<SchedulesPage />} />
                      <Route
                        path="schedules/:scheduleId"
                        element={<ScheduleDetail />}
                      />
                      <Route path="sessions" element={<ConversationsPage />}>
                        <Route path="new" element={<NewConversation />} />
                        <Route path=":sessionId" element={<SessionLayout />}>
                          <Route
                            path="threads/:threadId"
                            element={<ThreadLayout />}
                          >
                            <Route path="runs/:runId" element={<RunPage />} />
                          </Route>
                        </Route>
                      </Route>
                      <Route path="findings" element={<FindingsPage />} />
                      <Route
                        path="findings/:findingId"
                        element={<FindingDetail />}
                      />
                      <Route path="monitoring" element={<DashboardsPage />} />
                      <Route
                        path="monitoring/sources"
                        element={<DataSourcesPage />}
                      />
                      <Route
                        path="monitoring/devices"
                        element={<DevicesPage />}
                      />
                      <Route path="usage" element={<UsagePage />} />
                      <Route path="traces" element={<TracesPage />} />
                      <Route
                        path="traces/:traceId"
                        element={<TraceDetailPage />}
                      />
                      <Route path="connections" element={<ConnectionsPage />} />
                      <Route path="credentials" element={<CredentialsPage />} />
                      <Route
                        path="credentials/:credentialId"
                        element={<CredentialDetail />}
                      />
                      <Route
                        path="environments"
                        element={<EnvironmentsPage />}
                      />
                      <Route
                        path="environments/new"
                        element={<CreateEnvironmentTemplate />}
                      />
                      <Route
                        path="environments/instances"
                        element={<EnvironmentsPage section="instances" />}
                      />
                      <Route path="skills" element={<SkillsPage />} />
                      <Route path="skills/:skillId" element={<SkillDetail />} />
                      <Route
                        path="skills/builtin/:name"
                        element={<BuiltinSkillDetail />}
                      />
                      <Route
                        path="memory-spaces"
                        element={<MemorySpacesPage />}
                      />
                      <Route
                        path="memory-spaces/:spaceId"
                        element={<MemorySpaceDetail />}
                      />
                      <Route path="memories" element={<MemoriesPage />} />
                      <Route
                        path="memory-organizations/:organizationId/review"
                        element={<OrganizationReviewPage />}
                      />
                      <Route
                        path="memories/:memoryId"
                        element={<MemoryDetail />}
                      />
                      <Route path="models" element={<ModelsPage />} />
                      <Route path="api-keys" element={<ApiKeysPage />} />
                      <Route
                        path="settings/service-accounts/:accountId"
                        element={<WorkspaceSettings />}
                      />
                      <Route
                        path="settings/webhooks/:subscriptionId"
                        element={<WorkspaceSettings />}
                      />
                      <Route
                        path="settings/:section?"
                        element={<WorkspaceSettings />}
                      />
                      <Route path="*" element={<NotFound />} />
                    </Route>
                    <Route element={<WorkspaceShell />}>
                      <Route path="/" element={null} />
                      <Route
                        path="/settings/:section?"
                        element={<PersonalSettings />}
                      />
                      <Route
                        path="/organization/settings/:section?"
                        element={<OrganizationSettings />}
                      />
                    </Route>
                  </Route>
                  <Route path="*" element={<MissingPage />} />
                </Routes>
              </Suspense>
            </AuthProvider>
          </BrowserRouter>
        </TooltipProvider>
      </ToastProvider>
    </div>
  );
}
