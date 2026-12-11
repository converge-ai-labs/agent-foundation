// @vitest-environment jsdom
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Link, MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { AuthProvider } from "./context";
import { JoinPage } from "./join";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: { name?: string }) =>
      key.replace("{{name}}", options?.name ?? ""),
  }),
}));

const invitePath = "/join/inl_team";
const token = "disposable-invite-token";
const email = "person@example.com";
const password = "join-password";
const csrf = "new-session-csrf";
let cache: QueryClient;

function Observe() {
  cache = useQueryClient();
  const { pathname, hash } = useLocation();
  return (
    <output aria-label="Location">
      {pathname}
      {hash}
    </output>
  );
}

afterEach(() => {
  cleanup();
  cache?.clear();
  vi.unstubAllGlobals();
});

function setup({
  signedIn = false,
  passwordEnabled = true,
  existing = false,
  hasToken = true,
  redeemRevoked = false,
  pauseLogin,
  pauseRedeem,
}: {
  signedIn?: boolean;
  passwordEnabled?: boolean;
  existing?: boolean;
  hasToken?: boolean;
  redeemRevoked?: boolean;
  pauseLogin?: Promise<void>;
  pauseRedeem?: Promise<void>;
} = {}) {
  const user = { id: "usr_person", name: "Example Person" };
  const writes: { path: string; body: unknown; csrf: string | null }[] = [];
  const fetch = vi.fn(async (request: Request) => {
    const { pathname: path } = new URL(request.url);
    if (request.method === "POST") {
      const body = await request.json();
      writes.push({ path, body, csrf: request.headers.get("X-CSRF-Token") });
      if (path.endsWith("/register") && existing) {
        return Response.json(
          {
            error: {
              code: "conflict",
              details: { reason: "email_registered" },
            },
          },
          { status: 409 },
        );
      }
      if (path.endsWith("/register") || path === "/api/v1/auth/login") {
        if (path === "/api/v1/auth/login") await pauseLogin;
        signedIn = true;
        return Response.json({ principal_id: user.id, csrf_token: csrf });
      }
      if (path.endsWith("/redeem")) {
        await pauseRedeem;
        if (body.token !== token) {
          return Response.json(
            { error: { code: "not_found" } },
            { status: 404 },
          );
        }
        if (redeemRevoked) {
          return Response.json(
            { error: { code: "conflict", details: { reason: "revoked" } } },
            { status: 409 },
          );
        }
        return Response.json({
          organization_id: "org_team",
          workspace_id: "ws_design",
          role: "viewer",
          status: "joined",
        });
      }
    }
    if (path === "/api/v1/auth/configuration") {
      return Response.json({
        initialized: true,
        password_enabled: passwordEnabled,
        oidc_providers: passwordEnabled ? [] : [{ id: "sso" }],
      });
    }
    if (!signedIn)
      return Response.json(
        { error: { code: "unauthenticated" } },
        { status: 401 },
      );
    if (path === "/api/v1/users/me") return Response.json(user);
    if (path === "/api/v1/auth/session")
      return Response.json({ user, csrf_token: csrf });
    if (path === "/api/v1/organizations")
      return Response.json({ items: [{ id: "org_team" }], next_cursor: null });
    throw new Error(`Unexpected request: ${path}`);
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <MemoryRouter
      initialEntries={[hasToken ? `${invitePath}#token=${token}` : invitePath]}
    >
      <AuthProvider>
        <Routes>
          <Route
            path="/join/:inviteLinkId"
            element={
              <>
                <JoinPage />
                <Link to="#token=invalid">Open invalid fragment</Link>
                <Link to={`#token=${token}`}>Open valid fragment</Link>
                <Link to="/join/inl_other#token=other">Open other invite</Link>
                <Link to="/">Leave invite</Link>
              </>
            }
          />
          <Route path="/" element={<h1>Home</h1>} />
          <Route
            path="/workspace/:workspaceId"
            element={<h1>Joined workspace</h1>}
          />
        </Routes>
        <Observe />
      </AuthProvider>
    </MemoryRouter>,
  );
  return {
    fetch,
    writes,
    user: userEvent.setup(),
    signIn: () => {
      signedIn = true;
    },
  };
}

it("redeems with the restored login session and replaces the invite URL", async () => {
  const { writes, user } = setup({ signedIn: true });
  await user.click(await screen.findByRole("button", { name: "Join" }));
  await screen.findByRole("heading", { name: "Joined workspace" });
  expect(writes).toEqual([
    { path: "/api/v1/invite-links/inl_team/redeem", body: { token }, csrf },
  ]);
  expect(screen.getByLabelText("Location").textContent).toBe(
    "/workspace/ws_design",
  );
});

it("registers a new account without an existing session or a second request to redeem", async () => {
  const { writes, user } = setup();
  await user.type(
    await screen.findByLabelText("Your name (optional)"),
    "Example Person",
  );
  await user.type(screen.getByLabelText("Email address"), email);
  await user.type(screen.getByLabelText("Password"), password);
  await user.click(
    screen.getByRole("button", { name: "Create account and join" }),
  );
  await screen.findByRole("heading", { name: "Home" });
  expect(writes).toEqual([
    {
      path: "/api/v1/invite-links/inl_team/register",
      body: { email, name: "Example Person", password, token },
      csrf: null,
    },
  ]);
  expect(screen.getByLabelText("Location").textContent).toBe("/");
});

it("offers sign-in after an existing email and immediately redeems with the new CSRF token", async () => {
  const { writes, user } = setup({ existing: true });
  await user.type(await screen.findByLabelText("Email address"), email);
  await user.type(screen.getByLabelText("Password"), "attempted-password");
  await user.click(
    screen.getByRole("button", { name: "Create account and join" }),
  );
  await screen.findByText(
    "This email already has an account. Sign in to use the invite link.",
  );
  expect(
    (screen.getByLabelText("Email address") as HTMLInputElement).value,
  ).toBe(email);
  expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe(
    "",
  );
  await user.type(screen.getByLabelText("Password"), password);
  await user.click(screen.getByRole("button", { name: "Sign in and join" }));
  await screen.findByRole("heading", { name: "Joined workspace" });
  expect(writes.slice(1)).toEqual([
    { path: "/api/v1/auth/login", body: { email, password }, csrf: null },
    { path: "/api/v1/invite-links/inl_team/redeem", body: { token }, csrf },
  ]);
});

it("keeps redemption errors visible after password sign-in without caching credentials", async () => {
  const { writes, user } = setup({ redeemRevoked: true });
  await user.click(
    await screen.findByRole("button", {
      name: "Already have an account? Sign in to join",
    }),
  );
  await user.type(screen.getByLabelText("Email address"), email);
  await user.type(screen.getByLabelText("Password"), password);
  await user.click(screen.getByRole("button", { name: "Sign in and join" }));
  await screen.findByText("This invite link was revoked.");
  expect(screen.getByRole("button", { name: "Join" })).toBeTruthy();
  expect(writes.at(-1)).toEqual({
    path: "/api/v1/invite-links/inl_team/redeem",
    body: { token },
    csrf,
  });
  expect(cache.getMutationCache().getAll()).toEqual([]);
});

function deferredRequest() {
  let resume!: () => void;
  const pending = new Promise<void>((resolve) => {
    resume = resolve;
  });
  return { pending, resume };
}

it.each([
  ["Open invalid fragment", `${invitePath}#token=invalid`],
  ["Open other invite", "/join/inl_other#token=other"],
  ["Leave invite", "/"],
])(
  "does not redeem after a pending login if the user selects %s",
  async (link, destination) => {
    const login = deferredRequest();
    const { writes, user } = setup({ pauseLogin: login.pending });
    await user.click(
      await screen.findByRole("button", {
        name: "Already have an account? Sign in to join",
      }),
    );
    await user.type(screen.getByLabelText("Email address"), email);
    await user.type(screen.getByLabelText("Password"), password);
    await user.click(screen.getByRole("button", { name: "Sign in and join" }));
    await waitFor(() => expect(writes).toHaveLength(1));

    await user.click(screen.getByRole("link", { name: link }));
    await act(async () => login.resume());

    expect(writes).toEqual([
      { path: "/api/v1/auth/login", body: { email, password }, csrf: null },
    ]);
    expect(screen.getByLabelText("Location").textContent).toBe(destination);
    expect(
      screen.queryByRole("heading", { name: "Joined workspace" }),
    ).toBeNull();
  },
);

it("aborts a pending redemption when the fragment changes and ignores a late success", async () => {
  const redeem = deferredRequest();
  const { fetch, writes, user } = setup({
    signedIn: true,
    pauseRedeem: redeem.pending,
  });
  await user.click(await screen.findByRole("button", { name: "Join" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  const [request] = fetch.mock.calls.find(
    ([request]) => request.method === "POST",
  )!;

  await user.click(screen.getByRole("link", { name: "Open invalid fragment" }));
  expect(request.signal.aborted).toBe(true);
  expect(
    (screen.getByRole("button", { name: "Join" }) as HTMLButtonElement)
      .disabled,
  ).toBe(false);
  await act(async () => redeem.resume());

  expect(screen.getByLabelText("Location").textContent).toBe(
    `${invitePath}#token=invalid`,
  );
  expect(
    screen.queryByRole("heading", { name: "Joined workspace" }),
  ).toBeNull();
});

it("refuses a missing token without offering an action", async () => {
  const { writes } = setup({ hasToken: false });
  await screen.findByText(
    "This invite link is incomplete. Open the full link you were given.",
  );
  expect(screen.queryByRole("button", { name: /join/i })).toBeNull();
  expect(writes).toEqual([]);
});

it("uses a corrected fragment on the same route and clears the previous link error", async () => {
  const { writes, user } = setup({ signedIn: true, hasToken: false });
  await screen.findByText(
    "This invite link is incomplete. Open the full link you were given.",
  );
  await user.click(screen.getByRole("link", { name: "Open invalid fragment" }));
  await user.click(await screen.findByRole("button", { name: "Join" }));
  const invalid = "This invite link is invalid or no longer available.";
  await screen.findByText(invalid);

  await user.click(screen.getByRole("link", { name: "Open valid fragment" }));
  expect(screen.queryByText(invalid)).toBeNull();
  await user.click(screen.getByRole("button", { name: "Join" }));
  await screen.findByRole("heading", { name: "Joined workspace" });
  expect(writes.map((request) => request.body)).toEqual([
    { token: "invalid" },
    { token },
  ]);
});

it("keeps the token on the join page while SSO signs in through another tab", async () => {
  const { writes, user, signIn } = setup({ passwordEnabled: false });
  const link = await screen.findByRole("link", { name: "Open sign-in" });
  expect(link.getAttribute("href")).toBe("/login");
  expect(link.getAttribute("target")).toBe("_blank");
  expect(screen.queryByLabelText("Password")).toBeNull();
  signIn();
  await user.click(screen.getByRole("button", { name: "Refresh sign-in" }));
  await user.click(await screen.findByRole("button", { name: "Join" }));
  await screen.findByRole("heading", { name: "Joined workspace" });
  expect(writes).toEqual([
    { path: "/api/v1/invite-links/inl_team/redeem", body: { token }, csrf },
  ]);
});
