// @vitest-environment jsdom
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { Authenticated } from "../app";
import { WorkspaceProvider } from "../layout/workspace";
import { workspacesKey } from "../shared/api";
import { AuthProvider, useAuth, useClient } from "./context";
import { useSignOut } from "./sign-out";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const json = (body: unknown, status = 200) => Response.json(body, { status });
const unauthenticated = () => json({ error: { code: "unauthenticated" } }, 401);
const csrfMismatch = () =>
  json(
    { error: { code: "forbidden", details: { reason: "csrf_mismatch" } } },
    403,
  );
const paths = {
  user: "/api/v1/users/me",
  session: "/api/v1/auth/session",
  organizations: "/api/v1/organizations",
  workspaces: "/api/v1/organizations/org_test/workspaces",
  logout: "/api/v1/auth/logout",
  resource: "/api/v1/apps/example/resource",
};
let cache: QueryClient;
let auth: ReturnType<typeof useAuth>;
let client: ReturnType<typeof useClient>;

function Observe() {
  auth = useAuth();
  client = useClient();
  cache = useQueryClient();
  return null;
}

afterEach(() => {
  cleanup();
  cache?.clear();
  vi.unstubAllGlobals();
});

function service() {
  const server = {
    session: { id: "usr_first", csrf: "first-csrf" } as
      { id: string; csrf: string } | undefined,
    intercept: (
      _request: Request,
      _path: string,
    ): Response | Promise<Response> | undefined => undefined,
  };
  const fetch = vi.fn(async (request: Request) => {
    const path = new URL(request.url).pathname;
    const intercepted = server.intercept(request, path);
    if (intercepted) return intercepted;
    const session = server.session;
    if (!session) return unauthenticated();
    const user = { id: session.id, name: session.id };
    if (path === paths.user) return json(user);
    if (path === paths.session) return json({ user, csrf_token: session.csrf });
    if (path === paths.organizations)
      return json({ items: [{ id: "org_test", permissions: [] }] });
    if (path === paths.workspaces)
      return json({
        items: [{ id: "ws_test", name: "Research", permissions: ["read"] }],
      });
    if (
      request.method !== "GET" &&
      request.headers.get("X-CSRF-Token") !== session.csrf
    )
      return csrfMismatch();
    if (path === paths.logout) {
      server.session = undefined;
      return new Response(null, { status: 204 });
    }
    return json({});
  });
  vi.stubGlobal("fetch", fetch);
  return {
    server,
    calls: (path: string) =>
      fetch.mock.calls
        .map(([request]) => request)
        .filter((request) => new URL(request.url).pathname === path),
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function mount() {
  return render(
    <AuthProvider>
      <Observe />
    </AuthProvider>,
  );
}

async function ready(id = "usr_first") {
  await waitFor(() => expect(auth.data?.user.value.id).toBe(id));
}

it("cancels an older identity probe and coalesces direct 401s into one fresh probe", async () => {
  const { server, calls } = service();
  mount();
  await ready();
  const old = deferred<Response>();
  let oldSignal: AbortSignal | undefined;
  server.intercept = (request, path) => {
    if (path === paths.session && server.session) {
      oldSignal = request.signal;
      return old.promise;
    }
    return undefined;
  };
  void auth.refetch();
  await waitFor(() => expect(oldSignal).toBeDefined());
  server.session = undefined;
  await act(() =>
    Promise.allSettled([
      client.request(paths.resource),
      client.workspaceBlob("ws_test", "/api/v1/assets/image"),
      client.http.GET("/api/v1/users/me"),
    ]),
  );
  await waitFor(() => expect(auth.anonymous).toBe(true));
  expect(oldSignal?.aborted).toBe(true);
  expect(auth.data).toBeUndefined();
  expect(cache.getQueryData(["identity"])).toBeUndefined();
  expect(calls(paths.session)).toHaveLength(3);
  await act(async () =>
    old.resolve(json({ user: { id: "usr_first" }, csrf_token: "old" })),
  );
  expect(auth.anonymous).toBe(true);
  expect(calls(paths.session)).toHaveLength(3);
});

it("prioritizes a 401 even when another identity read fails first", async () => {
  const { server } = service();
  mount();
  await ready();
  const expired = deferred<Response>();
  const slow = deferred<Response>();
  let slowSignal: AbortSignal | undefined;
  server.intercept = (request, path) => {
    if (path === paths.user) return json({ error: { code: "internal" } }, 500);
    if (path === paths.session) return expired.promise;
    if (path === paths.organizations) {
      slowSignal = request.signal;
      return slow.promise;
    }
    return undefined;
  };
  const refresh = auth.refresh();
  await waitFor(() => expect(slowSignal).toBeDefined());
  expired.resolve(unauthenticated());
  await act(() => refresh);
  await waitFor(() => expect(auth.anonymous).toBe(true));
  expect(slowSignal?.aborted).toBe(true);
  expect(cache.getQueryData(["identity"])).toBeUndefined();
  await act(async () => slow.resolve(json({ items: [] })));
});

it("refreshes stale CSRF and purges the previous account's queries and mutations", async () => {
  const { server, calls } = service();
  mount();
  await ready();
  cache.setQueryData(["previous-user"], { private: "cached" });
  let cancelled: AbortSignal | undefined;
  const work = cache.fetchQuery({
    queryKey: ["previous-work"],
    queryFn: ({ signal }) => {
      cancelled = signal;
      return new Promise(() => {});
    },
  });
  void work.catch(() => {});
  await cache
    .getMutationCache()
    .build(cache, { mutationFn: async () => "private" })
    .execute(undefined);
  server.session = { id: "usr_second", csrf: "second-csrf" };
  await expect(
    client.request(paths.resource, { method: "POST" }),
  ).rejects.toMatchObject({ status: 403 });
  await ready("usr_second");
  expect(cancelled?.aborted).toBe(true);
  expect(cache.getQueryData(["previous-user"])).toBeUndefined();
  expect(cache.getMutationCache().getAll()).toEqual([]);
  await client.request(paths.resource, { method: "POST" });
  expect(
    calls(paths.resource).map((request) => request.headers.get("X-CSRF-Token")),
  ).toEqual(["first-csrf", "second-csrf"]);
});

it("revalidates a missing CSRF token without replaying the blocked mutation", async () => {
  const { server, calls } = service();
  mount();
  await ready();
  client.setCsrfToken(undefined);
  server.session = undefined;
  await expect(
    client.request(paths.resource, { method: "POST" }),
  ).rejects.toThrow("CSRF");
  await waitFor(() => expect(auth.anonymous).toBe(true));
  expect(calls(paths.resource)).toHaveLength(0);
});

it.each(["/api/v1/auth/login", "/api/v1/invitations/inv_test/accept"])(
  "does not revalidate a wrong-password mutation at %s",
  async (path) => {
    const { server, calls } = service();
    mount();
    await ready();
    server.intercept = (_request, target) =>
      target === path ? unauthenticated() : undefined;
    const mutation = cache.getMutationCache().build(cache, {
      mutationFn: () => client.request(path, { method: "POST" }),
    });
    await expect(mutation.execute(undefined)).rejects.toMatchObject({
      status: 401,
    });
    expect(calls(paths.session)).toHaveLength(1);
    expect(auth.data?.user.value.id).toBe("usr_first");
  },
);

it.each(["valid", "expired", "stale", "missing"] as const)(
  "signs out with %s credentials and fetches identity once on the next login",
  async (state) => {
    const { server, calls } = service();
    mount();
    await ready();
    const former = client;
    cache.setQueryData(["private"], { private: "cached" });
    if (state === "expired") server.session = undefined;
    if (state === "stale") client.setCsrfToken("old-token");
    if (state === "missing") client.setCsrfToken(undefined);
    await act(async () => {
      await auth.logout();
    });
    expect(server.session).toBeUndefined();
    await waitFor(() => expect(client).not.toBe(former));
    expect(auth.anonymous).toBe(true);
    expect(auth.error).toMatchObject({ status: 401 });
    expect(cache.getQueryData(["identity"])).toBeUndefined();
    expect(cache.getQueryData(["private"])).toBeUndefined();
    expect(calls(paths.session)).toHaveLength(
      state === "stale" || state === "missing" ? 2 : 1,
    );
    await expect(former.request(paths.resource)).rejects.toMatchObject({
      name: "AbortError",
    });
    const before = calls(paths.session).length;
    server.session = { id: "usr_new", csrf: "new-csrf" };
    await act(async () => auth.authenticated("new-csrf"));
    await ready("usr_new");
    expect(calls(paths.session)).toHaveLength(before + 1);
  },
);

const deepPath =
  "/workspace/ws_test/sessions/ses_test/threads/thr_test/runs/run_test";
function Destination() {
  const { pathname, state } = useLocation();
  return <h1>{`${pathname} ${JSON.stringify(state)}`}</h1>;
}
function SignOutButton() {
  const logout = useSignOut();
  return <button onClick={() => logout.mutate()}>Sign out</button>;
}
function mountWorkspace() {
  const view = render(
    <AuthProvider>
      <Observe />
      <MemoryRouter initialEntries={[`${deepPath}?tab=debug#event`]}>
        <Routes>
          <Route path="/login" element={<Destination />} />
          <Route element={<Authenticated />}>
            <Route
              path="/workspace/:workspaceId/sessions/:sessionId/threads/:threadId/runs/:runId"
              element={
                <WorkspaceProvider>
                  <p>Open run</p>
                  <SignOutButton />
                </WorkspaceProvider>
              }
            />
          </Route>
        </Routes>
      </MemoryRouter>
    </AuthProvider>,
  );
  return view;
}

it.each(["direct client", "workspace refresh"] as const)(
  "redirects an open deep route on expiry during %s",
  async (failure) => {
    const { server } = service();
    const { container } = mountWorkspace();
    await screen.findByText("Open run");
    const content: string[] = [];
    const observer = new MutationObserver(() =>
      content.push(container.textContent ?? ""),
    );
    observer.observe(container, { childList: true, subtree: true });
    try {
      server.session = undefined;
      if (failure === "workspace refresh")
        await act(() =>
          cache.invalidateQueries({
            queryKey: workspacesKey("usr_first", "org_test"),
          }),
        );
      else
        await expect(client.request(paths.resource)).rejects.toMatchObject({
          status: 401,
        });
      expect((await screen.findByRole("heading")).textContent).toBe(
        `/login ${JSON.stringify({ returnTo: { pathname: deepPath, search: "?tab=debug", hash: "#event" } })}`,
      );
      expect(content.join()).not.toMatch(
        /Workspace (not found|unavailable)|No organization access/,
      );
    } finally {
      observer.disconnect();
    }
  },
);

it("keeps a mounted workspace during a transient identity refresh failure", async () => {
  const { server } = service();
  mountWorkspace();
  const run = await screen.findByText("Open run");
  server.intercept = (_request, path) =>
    path === paths.user ? json({}, 500) : undefined;
  await act(() => auth.refresh());
  await waitFor(() => expect(auth.error).toMatchObject({ status: 500 }));
  expect(screen.getByText("Open run")).toBe(run);
});

it("recovers a workspace 401 if the same account signed in again in another tab", async () => {
  const { server, calls } = service();
  mountWorkspace();
  await screen.findByText("Open run");
  server.session = { id: "usr_first", csrf: "replacement" };
  server.intercept = (_request, path) => {
    if (path !== paths.workspaces) return undefined;
    server.intercept = () => undefined;
    return unauthenticated();
  };
  await act(() =>
    cache.invalidateQueries({
      queryKey: workspacesKey("usr_first", "org_test"),
    }),
  );
  await waitFor(() => expect(calls(paths.workspaces)).toHaveLength(3));
  await screen.findByText("Open run");
});

it("rechecks a newer 401 that arrives during a pre-expiry probe", async () => {
  const { server, calls } = service();
  mount();
  await ready();
  const old = deferred<Response>();
  server.intercept = (_request, path) =>
    path === paths.session && server.session ? old.promise : undefined;
  client.setCsrfToken("stale");
  await expect(
    client.request(paths.resource, { method: "POST" }),
  ).rejects.toMatchObject({ status: 403 });
  await waitFor(() => expect(calls(paths.organizations)).toHaveLength(2));
  server.session = undefined;
  await expect(client.request(paths.resource)).rejects.toMatchObject({
    status: 401,
  });
  await act(async () =>
    old.resolve(json({ user: { id: "usr_first" }, csrf_token: "first-csrf" })),
  );
  await waitFor(() => expect(auth.anonymous).toBe(true));
  expect(calls(paths.session)).toHaveLength(3);
});

it("retries a mixed identity snapshot without publishing mismatched credentials", async () => {
  const { server, calls } = service();
  mount();
  await ready();
  server.session = { id: "usr_second", csrf: "second-csrf" };
  server.intercept = (_request, path) => {
    if (path !== paths.user) return undefined;
    server.intercept = () => undefined;
    return json({ id: "usr_first" });
  };
  await act(() => auth.refresh());
  await ready("usr_second");
  expect(calls(paths.session)).toHaveLength(3);
});

it("does not revoke a different account when refreshing CSRF for logout", async () => {
  const { server, calls } = service();
  mount();
  await ready();
  server.session = { id: "usr_second", csrf: "second-csrf" };
  await expect(auth.logout()).rejects.toMatchObject({ status: 403 });
  await ready("usr_second");
  expect(server.session.id).toBe("usr_second");
  expect(calls(paths.logout)).toHaveLength(1);
});

it("does not deliver an old account's mutation completion to the replacement session", async () => {
  const { server, calls } = service();
  mount();
  await ready();
  const old = deferred<Response>();
  server.intercept = (_request, path) =>
    path === paths.resource ? old.promise : undefined;
  const onSuccess = vi.fn();
  const mutation = cache.getMutationCache().build(cache, {
    mutationFn: () => client.request(paths.resource, { method: "PATCH" }),
    onSuccess,
  });
  const result = mutation.execute(undefined);
  await waitFor(() => expect(calls(paths.resource)).toHaveLength(1));
  server.session = { id: "usr_second", csrf: "second-csrf" };
  await act(() => auth.refresh());
  await ready("usr_second");
  expect(calls(paths.resource)[0].signal.aborted).toBe(true);
  old.resolve(json({ data: "old account" }));
  await expect(result).rejects.toMatchObject({ name: "AbortError" });
  expect(onSuccess).not.toHaveBeenCalled();
});

it("replaces the deep route without returnTo on explicit local sign-out", async () => {
  const { calls } = service();
  mountWorkspace();
  await userEvent.click(
    await screen.findByRole("button", { name: "Sign out" }),
  );
  expect(
    await screen.findByRole("heading", { name: "/login null" }),
  ).toBeTruthy();
  expect(calls(paths.logout)).toHaveLength(1);
  expect(auth.anonymous).toBe(true);
  expect(cache.getQueryData(["identity"])).toBeUndefined();
});

it("opens the OIDC logout URL before clearing the session and unmounting the sign-out control", async () => {
  const { server } = service();
  const logoutUrl = "https://identity.example.test/logout";
  server.intercept = (_request, path) => {
    if (path !== paths.logout) return undefined;
    server.session = undefined;
    return json({ logout_url: logoutUrl });
  };
  const assign = vi.fn(() =>
    expect(cache.getQueryData(["identity"])).toBeDefined(),
  );
  vi.stubGlobal(
    "window",
    new Proxy(window, {
      get: (target, key) =>
        key === "location"
          ? { origin: target.location.origin, assign }
          : Reflect.get(target, key, target),
    }),
  );
  mountWorkspace();
  await userEvent.click(
    await screen.findByRole("button", { name: "Sign out" }),
  );
  expect(assign).toHaveBeenCalledExactlyOnceWith(logoutUrl);
  await waitFor(() => expect(auth.anonymous).toBe(true));
  expect(cache.getQueryData(["identity"])).toBeUndefined();
  expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
});

it("retries a stale workspace 401 after confirming the same session is live", async () => {
  const { server, calls } = service();
  mountWorkspace();
  await screen.findByText("Open run");
  const sessionVersion = auth.data?.sessionVersion;
  server.intercept = (_request, path) => {
    if (path !== paths.workspaces) return undefined;
    server.intercept = () => undefined;
    return unauthenticated();
  };
  const queryKey = workspacesKey("usr_first", "org_test");
  await act(() => cache.invalidateQueries({ queryKey }));
  await waitFor(() => expect(calls(paths.workspaces)).toHaveLength(3));
  await waitFor(() =>
    expect(cache.getQueryState(queryKey)?.status).toBe("success"),
  );
  expect(calls(paths.session)).toHaveLength(2);
  expect(auth.data?.sessionVersion).toBe(sessionVersion);
  expect(await screen.findByText("Open run")).toBeTruthy();
});

it("offers a workspace retry if the identity probe after a 401 fails temporarily", async () => {
  const { server, calls } = service();
  mountWorkspace();
  await screen.findByText("Open run");
  server.intercept = (_request, path) => {
    if (path === paths.workspaces) return unauthenticated();
    if (path === paths.user)
      return json({ error: { message: "Identity unavailable" } }, 500);
    return undefined;
  };
  await act(() =>
    cache.invalidateQueries({
      queryKey: workspacesKey("usr_first", "org_test"),
    }),
  );
  expect(
    await screen.findByRole("heading", { name: "Workspace unavailable" }),
  ).toBeTruthy();
  expect(screen.getByText("Identity unavailable")).toBeTruthy();
  expect(calls(paths.session)).toHaveLength(2);
  expect(calls(paths.workspaces)).toHaveLength(2);
  server.intercept = () => undefined;
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText("Open run")).toBeTruthy();
  expect(calls(paths.session)).toHaveLength(3);
  expect(calls(paths.workspaces)).toHaveLength(3);
});

it("surfaces a persistent workspace 401 without looping after a successful identity check", async () => {
  const { server, calls } = service();
  mountWorkspace();
  await screen.findByText("Open run");
  server.intercept = (_request, path) =>
    path === paths.workspaces ? unauthenticated() : undefined;
  await act(() =>
    cache.invalidateQueries({
      queryKey: workspacesKey("usr_first", "org_test"),
    }),
  );
  expect(
    await screen.findByRole("heading", { name: "Workspace unavailable" }),
  ).toBeTruthy();
  expect(calls(paths.session)).toHaveLength(3);
  expect(calls(paths.workspaces)).toHaveLength(3);
  expect(auth.anonymous).toBe(false);
});
