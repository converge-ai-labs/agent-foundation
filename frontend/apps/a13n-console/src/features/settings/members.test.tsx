// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError } from "../../service-client";
import { MemoryRouter } from "react-router";
import { Page } from "../../shared/page";
import { MemberSettings } from "./members";

const access = vi.hoisted(() => ({
  organizationAdmin: true,
  workspaceAdmin: true,
  archived: false,
}));
const http = vi.hoisted(() => ({
  GET: vi.fn(),
  POST: vi.fn(),
  PATCH: vi.fn(),
  DELETE: vi.fn(),
}));
vi.mock("../../auth/context", () => ({
  useClient: () => ({ http, workspace: () => http }),
}));
vi.mock("../../layout/workspace", () => ({
  useAccess: () => ({
    organization: { id: "org_acme" },
    workspace: { archived_at: access.archived ? "2026-09-01T00:00:00Z" : null },
    can: () => access.workspaceAdmin,
    organizationCan: () => access.organizationAdmin,
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: { defaultValue?: string }) =>
      options?.defaultValue ?? key,
    i18n: { resolvedLanguage: "en" },
  }),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  access.organizationAdmin = true;
  access.workspaceAdmin = true;
  access.archived = false;
});

const scope = { kind: "workspace", id: "ws_design" } as const;
function grant(
  id: string,
  role: string,
  principal: { id: string; kind: string; name: string },
) {
  return {
    id,
    role,
    organization_id: "org_acme",
    workspace_id: scope.id,
    created_by_id: "usr_admin",
    created_at: "2026-09-01T00:00:00Z",
    principal: { email: null, image_url: null, status: "active", ...principal },
  };
}
const ada = { id: "usr_ada", kind: "user", name: "Ada" };

function setup(items: () => ReturnType<typeof grant>[], passwords = true) {
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/configuration")
      ? { password_enabled: passwords }
      : path.endsWith("/members")
        ? { items: [{ ...ada, email: "ada@example.com" }], next_cursor: null }
        : { items: items(), next_cursor: null },
    response: new Response(),
  }));
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <MemoryRouter>
        <Page title="Access settings">
          <MemberSettings scope={scope} />
        </Page>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

it("offers both member actions once and only Invite when there are no invitations", async () => {
  const user = setup(() => []);
  const members = (await screen.findByText("No members")).closest<HTMLElement>(
    '[data-slot="empty"]',
  )!;
  expect(screen.getAllByRole("button", { name: "Add member" })).toEqual([
    within(members).getByRole("button", { name: "Add member" }),
  ]);
  const invite = await within(members).findByRole("button", { name: "Invite" });
  expect(screen.getAllByRole("button", { name: "Invite" })).toEqual([invite]);

  await user.click(screen.getByRole("tab", { name: "Invitations" }));
  const invitations = (
    await screen.findByText("No invitations")
  ).closest<HTMLElement>('[data-slot="empty"]')!;
  expect(screen.queryByRole("button", { name: "Add member" })).toBeNull();
  expect(screen.getAllByRole("button", { name: "Invite" })).toEqual([
    within(invitations).getByRole("button", { name: "Invite" }),
  ]);
});

it.each([true, false])(
  "renders no empty actions without membership access (passwords: %s)",
  async (passwords) => {
    access.workspaceAdmin = false;
    access.organizationAdmin = false;
    const user = setup(() => [], passwords);
    await screen.findByText("No members");
    expect(document.querySelector('[data-slot="empty-content"]')).toBeNull();
    await user.click(screen.getByRole("tab", { name: "Invitations" }));
    await screen.findByText("No invitations");
    expect(document.querySelector('[data-slot="empty-content"]')).toBeNull();
  },
);

it("keeps Add member in the header on the invitations tab when password sign-in is off", async () => {
  const user = setup(() => [], false);
  await screen.findByText("No members");
  await user.click(screen.getByRole("tab", { name: "Invitations" }));
  await screen.findByText("No invitations");
  expect(document.querySelector('[data-slot="empty-content"]')).toBeNull();
  expect(screen.getByRole("button", { name: "Add member" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Invite" })).toBeNull();
});

it("changes a role from the member's current grant after someone replaced it", async () => {
  let current = grant("rb_old", "viewer", ada);
  const user = setup(() => [current]);
  http.PATCH.mockImplementation(
    async (_path: string, init: { params: { path: { grant_id: string } } }) => {
      if (init.params.path.grant_id === "rb_old")
        throw new ApiError(
          404,
          "not_found",
          "grant rb_old not found",
          {},
          null,
        );
      return { data: current, response: new Response() };
    },
  );

  await user.click(
    await screen.findByRole("button", { name: "Member actions" }),
  );
  await user.click(
    await screen.findByRole("menuitem", { name: "Change role" }),
  );
  // Someone else changes the role while the dialog is open.
  current = grant("rb_new", "runner", ada);
  await user.click(screen.getByRole("combobox", { name: "Role" }));
  await user.click(await screen.findByRole("option", { name: "builder" }));
  await user.click(screen.getByRole("button", { name: "Save changes" }));

  await screen.findByText("This member changed");
  await user.click(screen.getByRole("button", { name: "Load current role" }));
  await waitFor(() =>
    expect(
      screen.getByRole("combobox", { name: "Role" }).textContent,
    ).toContain("runner"),
  );
  await user.click(screen.getByRole("combobox", { name: "Role" }));
  await user.click(await screen.findByRole("option", { name: "builder" }));
  await user.click(screen.getByRole("button", { name: "Save changes" }));

  await waitFor(() => expect(http.PATCH).toHaveBeenCalledTimes(2));
  expect(http.PATCH).toHaveBeenLastCalledWith(
    "/api/v1/workspaces/{workspace_id}/grants/{grant_id}",
    {
      params: { path: { workspace_id: scope.id, grant_id: "rb_new" } },
      body: { role: "builder" },
    },
  );
  await waitFor(() =>
    expect(screen.queryByText("This member changed")).toBeNull(),
  );
});

it("warns that removing a service account's role disables it", async () => {
  const user = setup(() => [
    grant("rb_bot", "runner", {
      id: "sa_bot",
      kind: "service_account",
      name: "Deploy bot",
    }),
  ]);
  http.DELETE.mockResolvedValue({ response: new Response(null) });

  await user.click(
    await screen.findByRole("button", { name: "Member actions" }),
  );
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  await screen.findByText(
    "This removes the service account's only role, which disables it and revokes its keys.",
  );
  await user.click(screen.getByRole("button", { name: "Remove member" }));
  await waitFor(() =>
    expect(http.DELETE).toHaveBeenCalledWith(
      "/api/v1/workspaces/{workspace_id}/grants/{grant_id}",
      { params: { path: { workspace_id: scope.id, grant_id: "rb_bot" } } },
    ),
  );
});

it("offers the organization's users when adding a workspace member", async () => {
  const user = setup(() => []);
  await user.click(
    (await screen.findAllByRole("button", { name: "Add member" }))[0]!,
  );
  await waitFor(() =>
    expect(http.GET).toHaveBeenCalledWith(
      "/api/v1/organizations/{organization_id}/members",
      expect.objectContaining({
        params: {
          path: { organization_id: "org_acme" },
          query: { kind: "user", cursor: undefined, limit: 100 },
        },
      }),
    ),
  );
});

it.each(["workspace", "organization"] as const)(
  "invites directly from %s Members and opens invitation records",
  async (kind) => {
    const target = {
      kind,
      id: kind === "workspace" ? "ws_design" : "org_acme",
    };
    http.GET.mockImplementation(async (path: string) => ({
      data: path.endsWith("/configuration")
        ? { password_enabled: true }
        : {
            items: path.endsWith("/invitations")
              ? [
                  {
                    id: "inv_ada",
                    email: "ada@example.com",
                    role: "viewer",
                    created_at: "2026-10-20T00:00:00Z",
                    expires_at: "2099-10-27T00:00:00Z",
                    accepted_at: null,
                    revoked_at: null,
                  },
                ]
              : [grant("rb_ada", "viewer", ada)],
            next_cursor: null,
          },
      response: new Response(),
    }));
    http.POST.mockResolvedValue({
      data: { delivery: "sent" },
      response: new Response(),
    });
    render(
      <MemoryRouter>
        <QueryClientProvider
          client={
            new QueryClient({ defaultOptions: { queries: { retry: false } } })
          }
        >
          <MemberSettings scope={target} />
        </QueryClientProvider>
      </MemoryRouter>,
    );
    const user = userEvent.setup();
    await screen.findByText("Ada");
    await user.click(await screen.findByRole("button", { name: "Invite" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Email address" }), {
      target: { value: "ada@example.com" },
    });
    await user.click(screen.getByRole("button", { name: "Send invitation" }));
    await screen.findByText("Invitation sent");
    expect(http.POST).toHaveBeenCalledWith(
      `/api/v1/${kind}s/{${kind}_id}/invitations`,
      {
        params: { path: { [`${kind}_id`]: target.id } },
        body: { email: "ada@example.com", role: "viewer" },
      },
    );
    await user.click(screen.getByRole("button", { name: "Done" }));
    await user.click(screen.getByRole("tab", { name: "Invitations" }));
    await screen.findByText("ada@example.com");
    expect(
      screen
        .getByRole("tab", { name: "Invitations" })
        .getAttribute("aria-selected"),
    ).toBe("true");
    expect(http.GET).toHaveBeenCalledWith(
      `/api/v1/${kind}s/{${kind}_id}/invitations`,
      expect.objectContaining({
        params: {
          path: { [`${kind}_id`]: target.id },
          query: { cursor: undefined, limit: 30 },
        },
      }),
    );
  },
);

it("lets workspace administrators grant by principal ID without listing the organization directory", async () => {
  access.organizationAdmin = false;
  const user = setup(() => [grant("rb_ada", "admin", ada)]);
  await screen.findByText("Ada");
  await user.click(screen.getByRole("button", { name: "Add member" }));
  const dialog = screen.getByRole("dialog", { name: "Add existing member" });
  http.POST.mockResolvedValue({
    response: new Response(null, { status: 201 }),
  });
  fireEvent.change(
    within(dialog).getByRole("textbox", { name: "Principal ID" }),
    { target: { value: "usr_grace" } },
  );
  await user.click(within(dialog).getByRole("button", { name: "Add member" }));
  expect(http.POST).toHaveBeenCalledWith(
    "/api/v1/workspaces/{workspace_id}/grants",
    {
      params: { path: { workspace_id: scope.id } },
      body: { principal_id: "usr_grace", role: "viewer" },
    },
  );
  expect(http.GET.mock.calls.some(([path]) => path.endsWith("/members"))).toBe(
    false,
  );
});

it.each([undefined, true])(
  "renders invitation actions from the known policy (%s) until disabled",
  async (cached) => {
    let complete: (value: unknown) => void = () => {};
    const configuration = new Promise((resolve) => {
      complete = resolve;
    });
    http.GET.mockImplementation(async (path: string) => {
      const data = path.endsWith("/configuration")
        ? await configuration
        : {
            items: [
              {
                id: "inv_old",
                email: "old@example.com",
                role: "viewer",
                created_at: "2026-10-20T00:00:00Z",
                expires_at: "2099-10-27T00:00:00Z",
                accepted_at: null,
                revoked_at: null,
              },
            ],
            next_cursor: null,
          };
      return { data, response: new Response() };
    });
    const cache = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    if (cached)
      cache.setQueryData(["auth-configuration"], { password_enabled: true });
    render(
      <QueryClientProvider client={cache}>
        <MemoryRouter initialEntries={["/?tab=invitations"]}>
          <MemberSettings scope={{ kind: "organization", id: "org_acme" }} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const user = userEvent.setup();
    await screen.findByText("old@example.com");
    expect(Boolean(screen.queryByRole("button", { name: "Invite" }))).toBe(
      cached === true,
    );
    await user.click(
      screen.getByRole("button", { name: "Invitation actions" }),
    );
    if (cached) await screen.findByText("Resend", { exact: true });
    else expect(screen.queryByText("Resend", { exact: true })).toBeNull();
    complete({ password_enabled: false });
    await waitFor(() =>
      expect(cache.getQueryData(["auth-configuration"])).toEqual({
        password_enabled: false,
      }),
    );
    expect(screen.queryByRole("button", { name: "Invite" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reset password" })).toBeNull();
    expect(screen.queryByRole("menuitem", { name: "Resend" })).toBeNull();
    expect(screen.getByRole("menuitem", { name: "Revoke" })).toBeTruthy();
  },
);

it("edits the effective organization role and only offers SSO defaults for OIDC users", async () => {
  const grace = { id: "usr_grace", kind: "user", name: "Grace" };
  const items = [
    {
      ...grant("rb_sso_ada", "admin", ada),
      workspace_id: null,
      source: "oidc",
    },
    {
      ...grant("rb_grace", "viewer", grace),
      workspace_id: null,
      source: "manual",
    },
  ];
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/configuration")
      ? { password_enabled: false }
      : { items, next_cursor: null },
    response: new Response(),
  }));
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <MemoryRouter>
        <MemberSettings scope={{ kind: "organization", id: "org_acme" }} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const user = userEvent.setup();
  const sso = await screen.findByRole("row", { name: /Ada.*SSO/ });
  await user.click(within(sso).getByRole("button", { name: "Member actions" }));
  const edit = await screen.findByRole("menuitem", { name: "Change role" });
  expect(screen.queryByRole("menuitem", { name: "Remove" })).toBeNull();
  await user.click(edit);
  const editor = await screen.findByRole("dialog", { name: "Change role" });
  expect(
    within(editor).getByRole("combobox", { name: "Role source" }).textContent,
  ).toContain("Use SSO default");
  expect(within(editor).queryByRole("combobox", { name: "Role" })).toBeNull();
  await user.click(within(editor).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), {
    interval: 5,
  });
  const manual = screen.getByRole("row", { name: /Grace.*viewer/i });
  await user.click(
    within(manual).getByRole("button", { name: "Member actions" }),
  );
  await user.click(
    await screen.findByRole("menuitem", { name: "Change role" }),
  );
  const passwordEditor = await screen.findByRole("dialog", {
    name: "Change role",
  });
  expect(
    within(passwordEditor).queryByRole("combobox", { name: "Role source" }),
  ).toBeNull();
  expect(
    within(passwordEditor).getByRole("combobox", { name: "Role" }),
  ).toBeTruthy();
});

it("keeps only ordinary manual removal available in an archived workspace", async () => {
  access.archived = true;
  const user = setup(() => [
    { ...grant("oidcrb_ada", "admin", ada), source: "oidc" },
    {
      ...grant("rb_grace", "viewer", {
        id: "usr_grace",
        kind: "user",
        name: "Grace",
      }),
      source: "manual",
      overrides_sso: true,
    },
    grant("rb_lee", "runner", { id: "usr_lee", kind: "user", name: "Lee" }),
  ]);
  const sso = await screen.findByRole("row", { name: /Ada.*SSO/ });
  const override = screen.getByRole("row", { name: /Grace.*Manual/ });
  for (const row of [sso, override]) {
    expect(
      within(row).queryByRole("button", { name: "Member actions" }),
    ).toBeNull();
  }
  const manual = screen.getByRole("row", { name: /Lee.*runner/ });
  await user.click(
    within(manual).getByRole("button", { name: "Member actions" }),
  );
  expect(await screen.findByRole("menuitem", { name: "Remove" })).toBeTruthy();
  expect(screen.queryByRole("menuitem", { name: "Change role" })).toBeNull();
});

const localMember = { ...ada, email: "ada@example.com" };
const ssoMember = {
  id: "usr_sso",
  kind: "user",
  name: "SSO Member",
  email: null,
  oidc_email: "sso@example.com",
};
const orgScope = { kind: "organization", id: "org_acme" } as const;

function setupPasswordReset(
  memberScope: typeof scope | typeof orgScope,
  emailDelivery: boolean,
  passwordEnabled = true,
) {
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/configuration")
      ? {
          password_enabled: passwordEnabled,
          manual_password_reset: passwordEnabled,
          email_delivery: emailDelivery,
        }
      : {
          items: [
            grant("rb_ada", "runner", localMember),
            grant("rb_sso", "runner", ssoMember),
          ],
          next_cursor: null,
        },
    response: new Response(),
  }));
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <MemberSettings scope={memberScope} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return user;
}

it.each([
  [orgScope, true],
  [scope, false],
] as const)(
  "confirms a specific member from the row menu (%j, SMTP: %s)",
  async (memberScope, emailDelivery) => {
    const user = setupPasswordReset(memberScope, emailDelivery);
    http.POST.mockResolvedValue({
      data: {
        email_queued: emailDelivery,
        reset_url: "https://service.test/reset-password#token=fixture",
      },
      response: new Response(),
    });
    const row = await screen.findByRole("row", { name: /Ada/ });
    async function openReset() {
      await user.click(
        within(row).getByRole("button", { name: "Member actions" }),
      );
      const menu = await screen.findByRole("menu", { name: "Member actions" });
      await user.click(
        within(menu).getByRole("menuitem", { name: "Reset password" }),
      );
      const dialog = await screen.findByRole("dialog", {
        name: "Reset member password?",
      });
      return { dialog, menu };
    }
    const { dialog, menu } = await openReset();
    expect(within(dialog).getByText("Ada")).toBeTruthy();
    expect(within(dialog).getByText("ada@example.com")).toBeTruthy();
    expect(within(dialog).queryByRole("combobox")).toBeNull();
    expect(http.POST).not.toHaveBeenCalled();
    await user.click(
      within(dialog).getByRole("button", { name: "Reset password" }),
    );
    expect(http.POST).toHaveBeenCalledExactlyOnceWith(
      "/api/v1/organizations/{organization_id}/members/{user_id}/password-reset",
      { params: { path: { organization_id: "org_acme", user_id: ada.id } } },
    );
    await screen.findByRole("button", { name: "Copy reset link" });
    expect(Boolean(screen.queryByText("Password reset email queued"))).toBe(
      emailDelivery,
    );
    await user.click(screen.getByRole("button", { name: "Done" }));
    // ModalFrame closes the parent menu after the dialog's exit completes.
    await waitFor(() => expect(menu.isConnected).toBe(false));
    await openReset();
    expect(
      screen.queryByRole("button", { name: "Copy reset link" }),
    ).toBeNull();
  },
);

it.each(["SSO member", "workspace administrator", "password sign-in disabled"])(
  "omits the row reset for %s",
  async (scenario) => {
    if (scenario === "workspace administrator")
      access.organizationAdmin = false;
    const user = setupPasswordReset(
      scope,
      false,
      scenario !== "password sign-in disabled",
    );
    const row = await screen.findByRole("row", {
      name: scenario === "SSO member" ? /SSO Member/ : /Ada/,
    });
    await user.click(
      within(row).getByRole("button", { name: "Member actions" }),
    );
    await screen.findByRole("menuitem", { name: "Change role" });
    expect(
      screen.queryByRole("menuitem", { name: "Reset password" }),
    ).toBeNull();
  },
);

it.each(["workspace", "organization"] as const)(
  "creates, shows once, and revokes a shareable %s link even when passwords are disabled",
  async (kind) => {
    const target = kind === "workspace" ? scope : { kind, id: "org_acme" };
    const api = `/api/v1/${kind}s/{${kind}_id}/invite-links`;
    const path = { [`${kind}_id`]: target.id };
    const inviteUrl =
      "https://console.example.test/join/inl_new#token=disposable-test-token";
    let item:
      | {
          id: string;
          role: string;
          version: number;
          created_at: string;
          expires_at: string;
          revoked_at: string | null;
        }
      | undefined;
    http.GET.mockImplementation(async (route: string) => ({
      data: route.endsWith("/configuration")
        ? { password_enabled: false }
        : { items: route === api && item ? [item] : [], next_cursor: null },
      response: new Response(),
    }));
    http.POST.mockImplementation(async (route: string) => {
      if (route === api) {
        item = {
          id: "inl_new",
          role: "admin",
          version: 1,
          created_at: new Date().toISOString(),
          expires_at: new Date(Date.now() + 86400000).toISOString(),
          revoked_at: null,
        };
        return {
          data: { invite_link: item, invite_url: inviteUrl },
          response: new Response(),
        };
      }
      if (route === `${api}/{link_id}/revoke` && item) {
        item = { ...item, version: 2, revoked_at: new Date().toISOString() };
        return { data: item, response: new Response() };
      }
      throw new Error(`Unexpected POST: ${route}`);
    });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={["/?tab=invitations"]}>
          <MemberSettings scope={target} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const user = userEvent.setup();
    await screen.findByText("No shareable links");
    expect(
      screen.getByRole("heading", { name: "Email invitations" }),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Invite" })).toBeNull();
    await user.click(
      screen.getByRole("button", { name: "Create invite link" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Create invite link",
    });
    const role = within(dialog).getByRole("combobox", { name: "Role" });
    expect(role.textContent).toContain("viewer");
    await user.click(role);
    await user.click(await screen.findByRole("option", { name: "admin" }));
    await within(dialog).findByText(
      /Anyone with this link can join with admin access/,
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Create link" }),
    );
    await within(dialog).findByText(inviteUrl);
    expect(within(dialog).getByRole("button", { name: "Copy" })).toBeTruthy();
    expect(http.POST).toHaveBeenCalledWith(api, {
      params: { path },
      body: { role: "admin" },
    });
    await user.click(within(dialog).getByRole("button", { name: "Done" }));
    const table = await screen.findByRole("table", { name: "Shareable links" });
    await waitFor(() => expect(screen.queryByText(inviteUrl)).toBeNull());
    expect(table.querySelector('[data-state="active"]')).toBeTruthy();
    await user.click(
      within(table).getByRole("button", { name: "Invite link actions" }),
    );
    await user.click(await screen.findByRole("menuitem", { name: "Revoke" }));
    const confirmation = await screen.findByRole("dialog", {
      name: "Revoke invite link",
    });
    await user.click(
      within(confirmation).getByRole("button", { name: "Revoke invite link" }),
    );
    await waitFor(() =>
      expect(table.querySelector('[data-state="revoked"]')).toBeTruthy(),
    );
    expect(within(table).getByRole("cell", { name: "—" })).toBeTruthy();
    expect(http.POST).toHaveBeenLastCalledWith(`${api}/{link_id}/revoke`, {
      params: { path: { ...path, link_id: "inl_new" } },
      headers: { "If-Match": '"inl_new:1"' },
    });
  },
);
