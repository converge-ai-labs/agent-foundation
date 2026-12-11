import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Outlet, Route, Routes, useLocation } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { PersonalSettings } from "../features/settings/personal";
import { ApiError } from "../service-client";
import { workspacesKey } from "../shared/api";
import { WorkspaceProvider, useWorkspace } from "./workspace";

const mocks = vi.hoisted(() => ({
  GET: vi.fn(),
  logout: vi.fn(),
  hasOrganization: true,
  authError: null as Error | null,
  userId: "usr_test",
}));
vi.mock("../auth/context", () => ({
  useAuth: () => ({
    isPending: false,
    error: mocks.authError,
    logout: mocks.logout,
    data: {
      organizations: mocks.hasOrganization
        ? [{ id: "org_test", name: "Acme", permissions: [] }]
        : [],
      user: { value: { id: mocks.userId } },
    },
  }),
  useClient: () => ({
    http: { GET: mocks.GET },
    workspace: () => ({ GET: mocks.GET }),
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    i18n: { language: "en" },
    t: (key: string, values?: Record<string, string>) =>
      key.replace(/\{\{(\w+)\}\}/g, (_, name: string) => values?.[name] ?? ""),
  }),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  mocks.hasOrganization = true;
  mocks.authError = null;
});

function CurrentWorkspace() {
  const { workspace, basePath } = useWorkspace();
  return <p>{`${useLocation().pathname}|${workspace.id}|${basePath}`}</p>;
}
function SignInDestination() {
  const { pathname, state } = useLocation();
  return <h1>{`${pathname} ${JSON.stringify(state)}`}</h1>;
}

function mount(
  path: string,
  {
    workspacesError,
    firstArchived,
    noWorkspaces,
  }: {
    workspacesError?: Error;
    firstArchived?: boolean;
    noWorkspaces?: boolean;
  } = {},
) {
  mocks.GET.mockImplementation(async (route: string) => {
    if (route.endsWith("/workspaces")) {
      if (workspacesError) throw workspacesError;
      return {
        data: {
          items: noWorkspaces
            ? []
            : [
                {
                  id: "ws_first",
                  name: "Research",
                  permissions: ["read"],
                  archived_at: firstArchived ? "2026-09-24T00:00:00Z" : null,
                },
                {
                  id: "ws_second",
                  name: "Design",
                  permissions: ["read"],
                },
              ],
          next_cursor: null,
        },
      };
    }
    if (route === "/api/v1/users/me")
      return {
        data: { id: "usr_test", name: "Ada" },
        response: new Response(),
      };
    throw new Error(`Unexpected route: ${route}`);
  });
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="*" element={<h1>Not found</h1>} />
          <Route path="/login" element={<SignInDestination />} />
          <Route
            path="/workspace/:workspaceId/*"
            element={
              <WorkspaceProvider>
                <CurrentWorkspace />
              </WorkspaceProvider>
            }
          />
          <Route
            path="/settings"
            element={
              <WorkspaceProvider>
                <Outlet />
              </WorkspaceProvider>
            }
          >
            <Route path=":section" element={<PersonalSettings />} />
          </Route>
          <Route
            path="/"
            element={
              <WorkspaceProvider>
                <CurrentWorkspace />
              </WorkspaceProvider>
            }
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return cache;
}

it("selects the workspace named by its ID", async () => {
  mount("/workspace/ws_second/agents");
  expect(
    await screen.findByText(
      "/workspace/ws_second/agents|ws_second|/workspace/ws_second",
    ),
  ).toBeTruthy();
});
it.each(["/workspace/ws_missing/agents", "/workspace/design/agents"])(
  "does not fall back to an accessible workspace for %s",
  async (path) => {
    mount(path);
    expect(
      await screen.findByRole("heading", { name: "Workspace not found" }),
    ).toBeTruthy();
    expect(screen.queryByText(/\|ws_/)).toBeNull();
    expect(
      screen.getByRole("link", { name: "Open Design" }).getAttribute("href"),
    ).toBe("/workspace/ws_second/agents");
  },
);
it("redirects the entry page using the current workspace ID", async () => {
  mount("/");
  expect(
    await screen.findByText(
      /^\/workspace\/(ws_first|ws_second)\|\1\|\/workspace\/\1$/,
    ),
  ).toBeTruthy();
});

it("enters a workspace that still runs rather than an archived one", async () => {
  // A user who has not entered a workspace yet, so none is remembered.
  mocks.userId = "usr_first_visit";
  try {
    mount("/", { firstArchived: true });
    expect(
      await screen.findByText(
        "/workspace/ws_second|ws_second|/workspace/ws_second",
      ),
    ).toBeTruthy();
  } finally {
    mocks.userId = "usr_test";
  }
});

it("preserves the selected workspace when provider management opens in another tab", async () => {
  mount("/workspace/ws_second/settings?section=providers");
  expect(
    await screen.findByText(
      "/workspace/ws_second/settings|ws_second|/workspace/ws_second",
    ),
  ).toBeTruthy();
});

it.each([
  {
    heading: "No organization access",
    path: "/workspace/ws_previous/agents?view=all#results",
    hasOrganization: false,
  },
  {
    heading: "Acme",
    path: "/settings/profile",
    hasOrganization: true,
  },
])(
  "signs out from $heading without a return destination",
  async ({ heading, path, hasOrganization }) => {
    mocks.hasOrganization = hasOrganization;
    mocks.logout.mockResolvedValue(undefined);
    mount(path, { noWorkspaces: true });
    await screen.findByRole("heading", { name: heading });

    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));

    expect(mocks.logout).toHaveBeenCalledOnce();
    expect(
      await screen.findByRole("heading", { name: "/login null" }),
    ).toBeTruthy();
  },
);

it("offers retry and personal settings when workspaces fail", async () => {
  mount("/workspace/ws_second/agents", {
    workspacesError: new Error("Workspaces unavailable"),
  });

  expect(
    await screen.findByRole("heading", { name: "Workspace unavailable" }),
  ).toBeTruthy();
  expect(
    screen
      .getByRole("link", { name: "Personal settings" })
      .getAttribute("href"),
  ).toBe("/settings/profile");

  const workspaceCalls = () =>
    mocks.GET.mock.calls.filter(([route]) =>
      String(route).endsWith("/workspaces"),
    ).length;
  const beforeRetry = workspaceCalls();
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(workspaceCalls()).toBeGreaterThan(beforeRetry));
});

it("waits for the authentication guard instead of showing an error for the workspace 401", async () => {
  const error = new ApiError(
    401,
    "unauthenticated",
    "Authentication is required",
    {},
    null,
  );
  const cache = mount("/workspace/ws_second/agents", {
    workspacesError: error,
  });
  await waitFor(() =>
    expect(
      cache.getQueryState(workspacesKey("usr_test", "org_test"))?.error,
    ).toBe(error),
  );
  expect(
    screen.queryByRole("heading", {
      name: /Workspace (unavailable|not found)|No organization/,
    }),
  ).toBeNull();
});

it("keeps the workspace mounted when refreshing its list fails", async () => {
  const cache = mount("/workspace/ws_second/agents");
  const shell = await screen.findByText(/agents\|ws_second\|/);
  const error = new Error("Network unavailable");
  mocks.GET.mockRejectedValue(error);
  await act(() =>
    cache.invalidateQueries({
      queryKey: workspacesKey("usr_test", "org_test"),
    }),
  );
  expect(
    cache.getQueryState(workspacesKey("usr_test", "org_test"))?.error,
  ).toBe(error);
  expect(screen.getByText(/agents\|ws_second\|/)).toBe(shell);
});

it.each([true, false])(
  "renders personal settings without workspace access (has organization: %s)",
  async (hasOrganization) => {
    mocks.hasOrganization = hasOrganization;
    mount("/settings/profile", {
      workspacesError: new Error("Network unavailable"),
    });
    expect(
      await screen.findByRole("heading", { name: "Profile" }),
    ).toBeTruthy();
    expect(
      (
        await screen.findByRole<HTMLInputElement>("textbox", {
          name: "Display name",
        })
      ).value,
    ).toBe("Ada");
  },
);

it("opens personal settings if a workspace 401 is followed by a transient identity error", async () => {
  mocks.authError = new Error("Identity unavailable");
  mount("/settings/profile", {
    workspacesError: new ApiError(
      401,
      "unauthenticated",
      "Authentication is required",
      {},
      null,
    ),
  });
  expect(await screen.findByRole("heading", { name: "Profile" })).toBeTruthy();
  expect(
    await screen.findByRole("textbox", { name: "Display name" }),
  ).toBeTruthy();
  expect(screen.queryByText("Identity unavailable")).toBeNull();
});
