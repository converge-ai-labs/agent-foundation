import { Button } from "a13n-ui";

import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, useEffect, type ReactNode } from "react";
import { Link, Navigate, Outlet, useLocation, useParams } from "react-router";

import { useTranslation } from "react-i18next";
import { useAuth, useClient } from "../auth/context";
import { useSignOut } from "../auth/sign-out";
import { AppPluginsProvider } from "../app-plugins/registry";
import { CreateWorkspace } from "../features/settings/create-workspace";
import { workspacePath } from "../shared/paths";
import {
  allPages,
  data,
  isUnauthorized,
  workspacesKey,
  type Schema,
} from "../shared/api";
import { Empty } from "../shared/collection";
import {
  ErrorPage,
  ErrorToast,
  Loading,
  NotFoundPage,
} from "../shared/feedback";
import { Page } from "../shared/page";

type Verb = Schema["Verb"];
interface WorkspaceContextValue {
  workspace?: Schema["Workspace"];
  organization: Schema["Organization"];
  workspaces: Schema["Workspace"][];
  /** The caller's verb in the current workspace. */
  can: (verb: Verb) => boolean;
  /** The caller's verb at organization scope for administration. */
  organizationCan: (verb: Verb) => boolean;
}
const Context = createContext<WorkspaceContextValue | null>(null);
/** Personal settings render without a workspace, whichever section is open. */
const isPersonalSettings = (pathname: string) =>
  pathname === "/settings" || pathname.startsWith("/settings/");

// A reload keeps the reader in the workspace they last opened.
const lastWorkspaceKey = (userId: string) => `a13n-last-workspace:${userId}`;
function rememberedWorkspace(userId: string) {
  try {
    return localStorage.getItem(lastWorkspaceKey(userId)) ?? undefined;
  } catch {
    return undefined;
  }
}
function rememberWorkspace(userId: string, workspaceId: string) {
  try {
    localStorage.setItem(lastWorkspaceKey(userId), workspaceId);
  } catch {
    // Storage is a convenience; without it the first active workspace opens.
  }
}
export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const auth = useAuth(),
    client = useClient(),
    { t } = useTranslation();
  const route = useParams();
  const location = useLocation();
  const workspaceId = route.workspaceId;
  const organization = auth.data?.organizations[0];
  const userId = auth.data?.user.value.id;
  const workspaces = useQuery({
    queryKey: workspacesKey(userId, organization?.id),
    enabled: !!organization && !auth.anonymous,
    queryFn: async ({ signal }) => ({
      items: await allPages((cursor) =>
        client.http
          .GET("/api/v1/organizations/{organization_id}/workspaces", {
            params: {
              path: { organization_id: organization!.id },
              query: { limit: 100, cursor },
            },
            signal,
          })
          .then(data),
      ),
    }),
  });
  const items = workspaces.data?.items ?? [];
  const remembered = userId ? rememberedWorkspace(userId) : undefined;
  const workspace = workspaceId
    ? items.find((item) => item.id === workspaceId)
    : // An archived workspace runs nothing, so it is the landing page only when no other exists.
      (items.find((item) => item.id === remembered) ??
      items.find((item) => !item.archived_at) ??
      items[0]);
  const selected = workspace?.id;
  useEffect(() => {
    if (userId && selected) rememberWorkspace(userId, selected);
  }, [userId, selected]);
  if (auth.isPending || auth.anonymous || isUnauthorized(auth.error))
    return <Loading page />;
  const workspaceUnauthorized = isUnauthorized(workspaces.error);
  // A second workspace 401 can survive the replay even with a verified live session.
  const confirmedSession =
    auth.isSuccess && auth.dataUpdatedAt >= workspaces.errorUpdatedAt;
  if (
    workspaceUnauthorized &&
    (auth.isFetching ||
      workspaces.isFetching ||
      (!auth.error && !confirmedSession))
  )
    return <Loading page />;
  if (!organization) return <NoOrganization />;
  if (workspaces.isPending) return <Loading page />;
  if (workspaceId && workspaces.isSuccess && !selected)
    return (
      <NotFoundPage
        title={t("Workspace not found")}
        description={t(
          "This workspace doesn't exist, or you no longer have access to it.",
        )}
        actions={<WorkspaceRecoveryActions workspaces={items} />}
      />
    );
  const workspaceError = workspaceUnauthorized
    ? (auth.error ?? workspaces.error)
    : !workspace
      ? workspaces.error
      : null;
  if (workspaceError && isPersonalSettings(location.pathname))
    return <Outlet />;
  if (workspaceError)
    return (
      <ErrorPage
        title={t("Workspace unavailable")}
        error={workspaceError}
        actions={
          <WorkspaceRecoveryActions
            workspaces={items}
            currentWorkspaceId={selected}
            retry={async () => {
              if (workspaceUnauthorized && !(await auth.refetch()).isSuccess)
                return;
              await workspaces.refetch();
            }}
          />
        }
      />
    );
  if (workspaces.data?.items.length === 0)
    return <NoWorkspace organization={organization} />;
  if (!workspace)
    return (
      <ErrorPage
        title={t("Workspace unavailable")}
        error={new Error(t("Workspace unavailable"))}
        actions={<WorkspaceRecoveryActions workspaces={items} />}
      />
    );
  if (!workspaceId && location.pathname === "/")
    return <Navigate to={workspacePath(workspace)} replace />;
  return (
    <Context.Provider
      value={{
        organization,
        workspace,
        workspaces: workspaces.data!.items,
        can: (verb) => workspace.permissions.includes(verb),
        organizationCan: (verb) => organization.permissions.includes(verb),
      }}
    >
      {children}
    </Context.Provider>
  );
}

function WorkspaceRecoveryActions({
  workspaces,
  currentWorkspaceId,
  retry,
}: {
  workspaces: Schema["Workspace"][];
  currentWorkspaceId?: string;
  retry?: () => void;
}) {
  const { t } = useTranslation();
  return (
    <>
      {retry && <Button onClick={retry}>{t("Try again")}</Button>}
      {workspaces
        .filter(
          (workspace) =>
            workspace.id !== currentWorkspaceId && !workspace.archived_at,
        )
        .map((workspace) => (
          <Button
            key={workspace.id}
            variant="outline"
            render={<Link to={`${workspacePath(workspace)}/agents`} />}
          >
            {t("Open {{name}}", { name: workspace.name })}
          </Button>
        ))}
      <Button variant="ghost" render={<Link to="/settings/profile" />}>
        {t("Personal settings")}
      </Button>
    </>
  );
}
export function useOptionalAccess() {
  return useContext(Context);
}
export function useAccess() {
  const access = useOptionalAccess();
  if (!access) throw new Error("Missing access provider");
  return access;
}
export function useWorkspace() {
  const access = useAccess();
  if (!access.workspace) throw new Error("Missing workspace provider");
  return {
    ...access,
    workspace: access.workspace,
    basePath: workspacePath(access.workspace),
  };
}

function NoWorkspace({
  organization,
}: {
  organization: Schema["Organization"];
}) {
  const { t } = useTranslation(),
    location = useLocation();
  const admin = organization.permissions.includes("admin");
  const logout = useSignOut();
  return (
    <Context.Provider
      value={{
        organization,
        workspaces: [],
        can: () => false,
        organizationCan: (verb) => organization.permissions.includes(verb),
      }}
    >
      <main id="main-content">
        <Page
          title={organization.name}
          actions={
            <>
              <Link to="/settings/profile">{t("Personal settings")}</Link>
              {admin && (
                <Link to="/organization/settings">
                  {t("Organization settings")}
                </Link>
              )}
              <Button
                variant="outline"
                loading={logout.isPending}
                onClick={() => logout.mutate()}
                type="button"
              >
                {t("Sign out")}
              </Button>
            </>
          }
        >
          <ErrorToast error={logout.error} />
          {isPersonalSettings(location.pathname) ||
          location.pathname.startsWith("/organization/settings") ? (
            <AppPluginsProvider>
              <Outlet />
            </AppPluginsProvider>
          ) : (
            <Empty
              title={t("No workspaces available")}
              description={t(
                admin
                  ? "Create your first workspace to start building agents."
                  : "Ask your organization administrator to grant you workspace access.",
              )}
              action={
                admin && <CreateWorkspace organizationId={organization.id} />
              }
            />
          )}
        </Page>
      </main>
    </Context.Provider>
  );
}

function NoOrganization() {
  const { t } = useTranslation(),
    location = useLocation();
  const logout = useSignOut();
  return (
    <main id="main-content">
      <Page
        title={t("No organization access")}
        actions={
          <Button
            variant="outline"
            loading={logout.isPending}
            onClick={() => logout.mutate()}
            type="button"
          >
            {t("Sign out")}
          </Button>
        }
      >
        <ErrorToast error={logout.error} />
        {isPersonalSettings(location.pathname) ? (
          <Outlet />
        ) : (
          <>
            <p>
              {t(
                "Ask an organization administrator to invite you or restore your membership.",
              )}
            </p>
            <Link to="/settings/profile">{t("Personal settings")}</Link>
          </>
        )}
      </Page>
    </main>
  );
}
