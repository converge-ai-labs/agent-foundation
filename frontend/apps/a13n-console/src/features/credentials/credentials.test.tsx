// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ToastProvider } from "a13n-ui";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Registry } from "../../app-plugins/context";
import { createClient, type Client } from "../../service-client";
import { credentialKeys, type Credential, type SessionCredential } from "./api";
import { CredentialDetail } from "./detail";
import { useCredentialEditor } from "./editor";
import { CredentialsPage } from "./page";
import { CredentialSessions } from "./sessions";
import { RevokeCredential } from "./revoke";
import { EnvironmentCredentials } from "./environment";
import type { SecretStore, SecretStoreType } from "./secret-stores-api";

function CredentialEditor(props: Parameters<typeof useCredentialEditor>[0]) {
  const editor = useCredentialEditor(props);
  return (
    <>
      {editor.button}
      {editor.dialog}
    </>
  );
}

const context = vi.hoisted(() => ({
  client: undefined as unknown as Client,
  write: true,
  run: true,
}));
vi.mock("../../auth/context", () => ({ useClient: () => context.client }));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "ws_test" },
    basePath: "/workspace/ws_test",
    can: (verb: string) =>
      verb === "write" ? context.write : verb === "run" ? context.run : true,
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, string | number>) =>
      (typeof options?.defaultValue === "string"
        ? options.defaultValue
        : key
      ).replace(/{{(\w+)}}/g, (match, name: string) =>
        String(options?.[name] ?? match),
      ),
    i18n: { resolvedLanguage: "en" },
  }),
}));
const credential: Credential = {
  id: "ecred_test",
  organization_id: "org_test",
  workspace_id: "ws_test",
  name: "GitHub automation",
  description: "Repository checks",
  allowed_hosts: ["api.github.com"],
  state: "active",
  source: "inline",
  secret_store_id: null,
  credential_version: 1,
  version: 1,
  created_by_id: "usr_test",
  updated_by_id: "usr_test",
  created_at: "2026-11-10T00:00:00Z",
  updated_at: "2026-11-10T00:00:00Z",
  revoked_at: null,
};
const reference: SessionCredential = {
  thread_id: "thread_test",
  environment_id: "env_test",
  environment_name: "Test sandbox",
  binding_name: "default",
  session_version: 1,
  env: "GH_TOKEN",
  credential_id: credential.id,
  credential_name: credential.name,
  credential_state: "active",
  credential_version: 2,
  inject_hosts: credential.allowed_hosts,
  status: "on_next_use",
  execution_active: false,
  native_session_id: "native_test",
  applied_credential_version: 1,
  applied_session_id: "native_test",
  applied_device_generation: "18446744073709551615",
  applied_at: credential.created_at,
};
const fetcher = vi.fn<(request: Request) => Promise<Response>>();
const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { "Content-Type": "application/json" },
  });
const page = (items: unknown[], next_cursor: string | null = null) =>
  json({ items, next_cursor });
const idleSummary = {
  applied: 0,
  pending: 0,
  retry: 0,
  on_next_use: 1,
  on_create: 0,
  unknown: 0,
};
const sessionPage = (
  items: unknown[],
  next_cursor: string | null = null,
  summary = idleSummary,
) => json({ items, next_cursor, summary });
let cache: QueryClient;
function mount(children: ReactNode, path = "/") {
  return render(
    <QueryClientProvider client={cache}>
      <ToastProvider closeLabel="Dismiss">
        <MemoryRouter initialEntries={[path]}>{children}</MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>,
  );
}
function detail(path = "/credentials/ecred_test") {
  return mount(
    <Routes>
      <Route path="/credentials/:credentialId" element={<CredentialDetail />} />
    </Routes>,
    path,
  );
}
const requests = (method: string) =>
  fetcher.mock.calls
    .map(([request]) => request)
    .filter((request) => request.method === method);
function fill() {
  fireEvent.change(screen.getByRole("textbox", { name: "Name" }), {
    target: { value: credential.name },
  });
  fireEvent.change(screen.getByRole("textbox", { name: "Domains" }), {
    target: { value: "api.github.com" },
  });
  fireEvent.change(screen.getByLabelText("Token", { exact: true }), {
    target: { value: "fixture-private-token" },
  });
}
beforeEach(() => {
  context.write = true;
  context.run = true;
  cache = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  context.client = createClient({
    baseUrl: "https://service.test",
    auth: { type: "session", csrfToken: "csrf_test" },
    maxReadRetries: 0,
    fetch: fetcher as typeof fetch,
  });
  fetcher.mockReset();
});
afterEach(() => {
  cleanup();
  cache.clear();
  context.client.close();
});

it("creates a credential without caching its token and clears input on close and success", async () => {
  const user = userEvent.setup();
  fetcher.mockResolvedValue(json(credential, 201));
  mount(<CredentialEditor operation={{ kind: "create" }} />);
  await user.click(screen.getByRole("button", { name: "Add credential" }));
  fill();
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() =>
    expect(
      screen.queryByRole("dialog", {
        name: /^(Add|Edit|Rotate|Revoke) credential$/,
      }),
    ).toBeNull(),
  );
  await user.click(screen.getByRole("button", { name: "Add credential" }));
  expect(screen.getByLabelText("Token", { exact: true })).toHaveProperty(
    "value",
    "",
  );
  fill();
  await user.click(screen.getByRole("button", { name: "Create credential" }));
  await waitFor(() =>
    expect(
      screen.queryByRole("dialog", {
        name: /^(Add|Edit|Rotate|Revoke) credential$/,
      }),
    ).toBeNull(),
  );
  expect(requests("POST")).toHaveLength(1);
  expect(requests("POST")[0].headers.get("X-Workspace-ID")).toBe("ws_test");
  expect(await requests("POST")[0].clone().json()).toMatchObject({
    allowed_hosts: ["api.github.com"],
    value: "fixture-private-token",
  });
  expect(
    JSON.stringify(
      cache
        .getQueryCache()
        .getAll()
        .map((q) => q.state),
    ),
  ).not.toContain("fixture-private-token");
  expect(
    JSON.stringify(
      cache
        .getMutationCache()
        .getAll()
        .map((m) => m.state),
    ),
  ).not.toContain("fixture-private-token");
  await user.click(screen.getByRole("button", { name: "Add credential" }));
  expect(screen.getByLabelText("Token", { exact: true })).toHaveProperty(
    "value",
    "",
  );
});

it("allows dismissal during save without reopening or navigating after completion", async () => {
  const user = userEvent.setup(),
    onSaved = vi.fn();
  let finish!: (response: Response) => void;
  fetcher.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  mount(<CredentialEditor operation={{ kind: "create" }} onSaved={onSaved} />);
  await user.click(screen.getByRole("button", { name: "Add credential" }));
  fill();
  await user.click(screen.getByRole("button", { name: "Create credential" }));
  await user.click(screen.getByRole("button", { name: "Close" }));
  await waitFor(() =>
    expect(
      screen.queryByRole("dialog", {
        name: /^(Add|Edit|Rotate|Revoke) credential$/,
      }),
    ).toBeNull(),
  );
  expect(screen.getByRole("button", { name: "Add credential" })).toHaveProperty(
    "disabled",
    true,
  );
  finish(json(credential, 201));
  await waitFor(() =>
    expect(
      cache.getQueryData(credentialKeys("ws_test").item(credential.id)),
    ).toEqual(credential),
  );
  expect(onSaved).not.toHaveBeenCalled();
  expect(
    screen.queryByRole("dialog", {
      name: /^(Add|Edit|Rotate|Revoke) credential$/,
    }),
  ).toBeNull();
});

it("blocks duplicate creation after an uncertain response and retains input", async () => {
  const user = userEvent.setup();
  fetcher.mockRejectedValue(new TypeError("Connection lost"));
  mount(<CredentialEditor operation={{ kind: "create" }} />);
  await user.click(screen.getByRole("button", { name: "Add credential" }));
  fill();
  await user.click(screen.getByRole("button", { name: "Create credential" }));
  await screen.findByText("Save could not be confirmed");
  expect(
    screen.getByRole("button", { name: "Create credential" }),
  ).toHaveProperty("disabled", true);
  expect(requests("POST")).toHaveLength(1);
  expect(screen.getByRole("textbox", { name: "Name" })).toHaveProperty(
    "value",
    credential.name,
  );
});

it("keeps rotation's original version through refresh and requires explicit stale recovery", async () => {
  const user = userEvent.setup(),
    latest = { ...credential, version: 2, credential_version: 2 };
  fetcher.mockImplementation(async (request) =>
    request.method === "GET"
      ? json(latest)
      : requests("PUT").length === 1
        ? json(
            { error: { code: "precondition_failed", message: "Changed" } },
            412,
          )
        : json({ ...latest, version: 3 }),
  );
  const view = mount(
    <CredentialEditor operation={{ kind: "rotate", credential }} />,
  );
  await user.click(screen.getByRole("button", { name: "Rotate credential" }));
  await user.type(
    screen.getByLabelText("Token", { exact: true }),
    "replacement-token",
  );
  view.rerender(
    <QueryClientProvider client={cache}>
      <ToastProvider closeLabel="Dismiss">
        <MemoryRouter>
          <CredentialEditor
            operation={{ kind: "rotate", credential: latest }}
          />
        </MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole("button", { name: "Save new token" }));
  await screen.findByText("This credential changed");
  expect(screen.getByLabelText("Token", { exact: true })).toHaveProperty(
    "value",
    "replacement-token",
  );
  await user.click(
    screen.getByRole("button", {
      name: "Load current version and keep my edits",
    }),
  );
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "Save new token" }),
    ).toHaveProperty("disabled", false),
  );
  await user.click(screen.getByRole("button", { name: "Save new token" }));
  await waitFor(() =>
    expect(
      screen.queryByRole("dialog", {
        name: /^(Add|Edit|Rotate|Revoke) credential$/,
      }),
    ).toBeNull(),
  );
  expect(requests("PUT").map((r) => r.headers.get("If-Match"))).toEqual([
    '"ecred_test:1"',
    '"ecred_test:2"',
  ]);
  expect(await requests("PUT")[1].clone().json()).toEqual({
    value: "replacement-token",
  });
});

it("searches the complete credential collection, including later pages", async () => {
  const user = userEvent.setup();
  fetcher.mockImplementation(async (request) =>
    new URL(request.url).searchParams.has("cursor")
      ? page([{ ...credential, id: "ecred_late", name: "Late token" }])
      : page([credential], "page-two"),
  );
  mount(<CredentialsPage />);
  await screen.findByRole("link", { name: /GitHub automation/ });
  await user.type(
    screen.getByRole("searchbox", { name: "Search credentials" }),
    "Late",
  );
  expect(await screen.findByRole("link", { name: /Late token/ })).toBeTruthy();
  await waitFor(() =>
    expect(
      screen.queryByRole("link", { name: /GitHub automation/ }),
    ).toBeNull(),
  );
});

it("shows saved revocation separately from idle removal and retries only through the sync endpoint", async () => {
  const user = userEvent.setup();
  fetcher.mockImplementation(async (request) =>
    new URL(request.url).pathname.endsWith("/sessions")
      ? sessionPage([{ ...reference, credential_state: "revoked" }])
      : json({ ...credential, state: "revoked", credential_version: 2 }),
  );
  detail();
  expect(await screen.findByText("On next use")).toBeTruthy();
  expect(screen.queryByText("Removal confirmed")).toBeNull();
  await user.click(
    screen.getByRole("button", { name: "Sync active Sessions" }),
  );
  await screen.findByText(
    "Synchronization requested. Check each Session for confirmation; idle Sessions were not connected.",
  );
  expect(requests("POST")).toHaveLength(1);
  expect(requests("POST")[0].url).toBe(
    "https://service.test/api/v1/egress-credentials/ecred_test/sync",
  );
});

it("keeps metadata and Session status readable without mutation authority", async () => {
  context.write = false;
  fetcher.mockImplementation(async (request) =>
    new URL(request.url).pathname.endsWith("/sessions")
      ? sessionPage([reference])
      : json(credential),
  );
  detail();
  await screen.findByText("On next use");
  expect(
    screen.queryByRole("button", { name: "Rotate credential" }),
  ).toBeNull();
  expect(screen.queryByRole("button", { name: "Edit credential" })).toBeNull();
  expect(
    screen.queryByRole("button", { name: "Sync active Sessions" }),
  ).toBeNull();
  const user = userEvent.setup();
  await user.click(screen.getByRole("tab", { name: "Configuration" }));
  expect(screen.queryByRole("button", { name: "Revoke" })).toBeNull();
});

it("pages Session evidence without treating an old applied version as removal", async () => {
  const user = userEvent.setup();
  fetcher.mockImplementation(async (request) =>
    new URL(request.url).searchParams.has("cursor")
      ? sessionPage(
          [
            {
              ...reference,
              credential_state: "revoked",
              status: "applied",
              applied_credential_version: 2,
            },
          ],
          null,
          { ...idleSummary, applied: 1 },
        )
      : sessionPage([reference], "page-two", { ...idleSummary, applied: 1 }),
  );
  mount(<CredentialSessions credential={credential} />);
  await screen.findByText("On next use");
  const summary = () =>
    screen.getByRole("region", { name: "All Session bindings" });
  expect(within(summary()).getByText("2")).toBeTruthy();
  expect(
    within(summary()).getByText("Current version confirmed").parentElement
      ?.textContent,
  ).toBe("Current version confirmed1");
  expect(
    within(summary()).getByText("Waiting for next use").parentElement
      ?.textContent,
  ).toBe("Waiting for next use1");
  await user.click(screen.getByRole("button", { name: "Next" }));
  await screen.findByText("Removal confirmed");
  expect(
    within(summary()).getByText("Waiting for next use").parentElement
      ?.textContent,
  ).toBe("Waiting for next use1");
  expect(new URL(requests("GET").at(-1)!.url).searchParams.get("cursor")).toBe(
    "page-two",
  );
});

it("freezes revocation's reviewed version and reloads before another confirmation", async () => {
  const user = userEvent.setup(),
    latest = { ...credential, version: 2, credential_version: 2 };
  fetcher.mockImplementation(async (request) =>
    request.method === "GET"
      ? json(latest)
      : requests("POST").length === 1
        ? json(
            { error: { code: "precondition_failed", message: "Changed" } },
            412,
          )
        : json({ ...latest, state: "revoked", version: 3 }),
  );
  const view = mount(<RevokeCredential credential={credential} />);
  await user.click(screen.getByRole("button", { name: "Revoke" }));
  expect(
    screen.getByText(
      "Idle Sessions may retain the old token until next use or expiry. This does not revoke the token at its upstream provider.",
    ),
  ).toBeTruthy();
  view.rerender(
    <QueryClientProvider client={cache}>
      <ToastProvider closeLabel="Dismiss">
        <MemoryRouter>
          <RevokeCredential credential={latest} />
        </MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>,
  );
  await user.click(
    within(screen.getByRole("dialog")).getByRole("button", {
      name: "Revoke credential",
    }),
  );
  await screen.findByText("Review the current credential");
  expect(
    screen.getByRole("button", { name: "Revoke credential" }),
  ).toHaveProperty("disabled", true);
  await user.click(
    screen.getByRole("button", { name: "Load current version" }),
  );
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "Revoke credential" }),
    ).toHaveProperty("disabled", false),
  );
  await user.click(screen.getByRole("button", { name: "Revoke credential" }));
  await waitFor(() =>
    expect(
      screen.queryByRole("dialog", {
        name: /^(Add|Edit|Rotate|Revoke) credential$/,
      }),
    ).toBeNull(),
  );
  expect(requests("POST").map((r) => r.headers.get("If-Match"))).toEqual([
    '"ecred_test:1"',
    '"ecred_test:2"',
  ]);
});

it("preserves a creation draft when a background refresh replaces the empty state", async () => {
  const user = userEvent.setup();
  fetcher.mockImplementation(async () => page([]));
  mount(<CredentialsPage />);
  await screen.findByText("No credentials yet");
  await user.click(screen.getByRole("button", { name: "Add credential" }));
  fill();
  act(() =>
    cache.setQueryData(
      [...credentialKeys("ws_test").lists, undefined, "", "all"],
      { items: [credential], next_cursor: null },
    ),
  );
  expect(screen.getByRole("dialog")).toBeTruthy();
  expect(screen.getByLabelText("Token", { exact: true })).toHaveProperty(
    "value",
    "fixture-private-token",
  );
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() =>
    expect(
      screen.queryByRole("dialog", {
        name: /^(Add|Edit|Rotate|Revoke) credential$/,
      }),
    ).toBeNull(),
  );
  await user.click(screen.getByRole("button", { name: "Add credential" }));
  expect(screen.getByLabelText("Token", { exact: true })).toHaveProperty(
    "value",
    "",
  );
});

it("reads environment application evidence only after opening its credential section", async () => {
  const user = userEvent.setup();
  fetcher.mockImplementation(async () => sessionPage([reference]));
  mount(<EnvironmentCredentials environmentId="env_test" />);
  expect(requests("GET")).toHaveLength(0);
  await user.click(screen.getByRole("button", { name: "Credentials" }));
  await screen.findByText("On next use");
  expect(requests("GET")).toHaveLength(1);
  expect(requests("GET")[0].url).toBe(
    "https://service.test/api/v1/environments/env_test/credential-sessions?limit=30",
  );
  expect(requests("GET")[0].headers.get("X-Workspace-ID")).toBe("ws_test");
  expect(requests("POST")).toHaveLength(0);
  await user.click(screen.getByRole("button", { name: "Credentials" }));
  await waitFor(() => expect(screen.queryByText("On next use")).toBeNull());
});

it("disables sync for an empty collection and hides the summary when refresh fails", async () => {
  const user = userEvent.setup();
  fetcher.mockImplementation(async () =>
    sessionPage([], null, { ...idleSummary, on_next_use: 0 }),
  );
  mount(<CredentialSessions credential={credential} />);
  await screen.findByText("No Session references");
  const summary = screen.getByRole("region", { name: "All Session bindings" });
  expect(within(summary).getByText("0")).toBeTruthy();
  expect(within(summary).queryByRole("definition")).toBeNull();
  const sync = screen.getByRole("button", { name: "Sync active Sessions" });
  expect(sync).toHaveProperty("disabled", true);
  await user.click(sync);
  expect(requests("POST")).toHaveLength(0);
  fetcher.mockImplementation(async () =>
    json(
      {
        error: {
          code: "internal_error",
          message: "Application status unavailable",
        },
      },
      503,
    ),
  );
  await user.click(screen.getByRole("button", { name: "Refresh" }));
  await screen.findByText("Application status unavailable");
  expect(
    screen.queryByRole("region", { name: "All Session bindings" }),
  ).toBeNull();
  expect(screen.queryByText("No Session references")).toBeNull();
});

it("shows App ownership and preserves inspection and sync without editing controls", async () => {
  const user = userEvent.setup();
  fetcher.mockImplementation(async (request) =>
    new URL(request.url).pathname.endsWith("/sessions")
      ? sessionPage([])
      : json({ ...credential, app_id: "claw" }),
  );
  mount(
    <Registry.Provider
      value={{
        apps: [],
        pending: false,
        error: null,
        catalog: [
          {
            app_id: "claw",
            name: "Claw Reports",
            version: "1",
            distribution: "claw",
            enabled: false,
            factory_keys: [],
            provider_types: [],
            frontend: null,
          },
        ],
      }}
    >
      <Routes>
        <Route
          path="/credentials/:credentialId"
          element={<CredentialDetail />}
        />
      </Routes>
    </Registry.Provider>,
    "/credentials/ecred_test",
  );
  expect(
    (await screen.findByText("Managed by Claw Reports"))
      .closest("[title]")
      ?.getAttribute("title"),
  ).toContain("(claw)");
  expect(
    screen.getByRole("button", { name: "Sync active Sessions" }),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Edit credential" })).toBeNull();
  expect(
    screen.queryByRole("button", { name: "Rotate credential" }),
  ).toBeNull();
  await user.click(screen.getByRole("tab", { name: "Configuration" }));
  expect(screen.getByText("api.github.com")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Revoke" })).toBeNull();
});

it("forwards the App selection to credential reads and identifies the matching row", async () => {
  const appId = "credential.app";
  fetcher.mockImplementation(async () =>
    page([{ ...credential, app_id: appId }]),
  );
  mount(<CredentialsPage />, `/credentials?app_id=${appId}`);
  expect(
    (await screen.findByRole("row", { name: /GitHub automation/ })).textContent,
  ).toContain(appId);
  expect(
    requests("GET").some(
      (request) => new URL(request.url).searchParams.get("app_id") === appId,
    ),
  ).toBe(true);
});

const vaultType: SecretStoreType = {
  type: "vault_kv2",
  requires_field: true,
  profiles: ["platform-prod"],
  configuration_schema: {
    type: "object",
    required: ["endpoint"],
    properties: {
      endpoint: { type: "string", format: "uri", title: "Endpoint" },
      mount: { type: "string", title: "Mount" },
    },
  },
  credential_schema: {
    type: "object",
    required: ["token", "role_id"],
    properties: {
      token: { type: "string", minLength: 1, title: "Token" },
      role_id: { type: "string", minLength: 1, title: "Role ID" },
    },
  },
};
const awsType: SecretStoreType = {
  ...vaultType,
  type: "aws_secrets_manager",
  requires_field: false,
  profiles: [],
};
const vault: SecretStore = {
  id: "sstore_vault",
  name: "Team vault",
  description: "For repository automation",
  type: vaultType.type,
  profile: null,
  enabled: true,
  config: { endpoint: "https://vault.test" },
  version: 3,
  workspace_id: credential.workspace_id,
  organization_id: credential.organization_id,
  created_by_id: credential.created_by_id,
  updated_by_id: credential.updated_by_id,
  created_at: credential.created_at,
  updated_at: credential.updated_at,
};
const aws = {
  ...vault,
  id: "sstore_aws",
  type: awsType.type,
  name: "Cloud secrets",
};
const managed = {
  ...vault,
  id: "sstore_profile",
  name: "Managed vault",
  profile: "platform-prod",
  config: {},
};
const disabledStore = {
  ...aws,
  id: "sstore_disabled",
  name: "Offline store",
  enabled: false,
};
const externalCredential: Credential = {
  ...credential,
  source: "external",
  secret_store_id: vault.id,
};

function storeRead(
  request: Request,
  stores = [vault, aws, managed, disabledStore],
) {
  const path = new URL(request.url).pathname;
  if (request.method !== "GET") return undefined;
  if (path.endsWith("/secret-store-types")) return json([vaultType, awsType]);
  if (path.endsWith("/secret-stores")) return page(stores);
  return undefined;
}

async function choose(
  user: ReturnType<typeof userEvent.setup>,
  label: string,
  option: string | RegExp,
) {
  await user.click(await screen.findByRole("combobox", { name: label }));
  await user.click(await screen.findByRole("option", { name: option }));
}
function changeLabel(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label, { exact: true }), {
    target: { value },
  });
}
async function storeAction(
  user: ReturnType<typeof userEvent.setup>,
  store: string,
  action: string,
) {
  const row = await screen.findByRole("row", { name: new RegExp(store) });
  await user.click(within(row).getByRole("button", { name: "Actions" }));
  await user.click(await screen.findByRole("menuitem", { name: action }));
}

it("switches from Credentials to the store tab and filters across store pages for a reader", async () => {
  context.write = false;
  context.run = false;
  const user = userEvent.setup();
  fetcher.mockImplementation(async (request) => {
    const url = new URL(request.url);
    if (url.pathname.endsWith("/egress-credentials")) return page([credential]);
    if (url.pathname.endsWith("/secret-stores"))
      return url.searchParams.has("cursor")
        ? page([managed])
        : page([vault, disabledStore], "next");
    return storeRead(request) ?? json({});
  });
  mount(<CredentialsPage />, "/credentials");
  expect(await screen.findByText("Inline")).toBeTruthy();
  await user.click(screen.getByRole("tab", { name: "Secret stores" }));
  const row = await screen.findByRole("row", { name: /Team vault/ });
  expect(row.textContent).toContain("HashiCorp Vault KV v2");
  expect(row.textContent).toContain("CredentialEnabled3");
  expect(screen.queryByRole("button", { name: "Add secret store" })).toBeNull();
  expect(within(row).queryByRole("button", { name: "Actions" })).toBeNull();
  fireEvent.change(
    screen.getByRole("searchbox", { name: "Search secret stores" }),
    { target: { value: "platform-prod" } },
  );
  expect(
    (await screen.findByRole("row", { name: /Managed vault/ })).textContent,
  ).toContain("Profile: platform-prod");
  await waitFor(() => expect(screen.queryByText("Team vault")).toBeNull());
});

it.each(["credential", "profile"] as const)(
  "creates a store in %s mode using only that mode's payload",
  async (mode) => {
    const user = userEvent.setup();
    fetcher.mockImplementation(
      async (request) => storeRead(request, []) ?? json(vault, 201),
    );
    mount(<CredentialsPage />, "/credentials?tab=secret-stores");
    await user.click(
      await screen.findByRole("button", { name: "Add secret store" }),
    );
    await screen.findByRole("dialog");
    changeLabel("Name", "New vault");
    await choose(user, "Type", "HashiCorp Vault KV v2");
    if (mode === "profile") {
      await user.click(
        screen.getByRole("button", { name: "Operator profile" }),
      );
      await choose(user, "Operator profile", "platform-prod");
      expect(screen.queryByLabelText("Endpoint")).toBeNull();
      expect(screen.queryByLabelText("Token")).toBeNull();
    } else {
      changeLabel("Endpoint", "https://vault.test");
      changeLabel("Role ID", "fixture-role");
      changeLabel("Token", "fixture-vault-token");
    }
    await user.click(
      screen.getByRole("button", { name: "Create secret store" }),
    );
    await waitFor(() => expect(requests("POST")).toHaveLength(1));
    expect(await requests("POST")[0].clone().json()).toEqual({
      name: "New vault",
      description: "",
      enabled: true,
      type: vaultType.type,
      ...(mode === "profile"
        ? { profile: "platform-prod" }
        : {
            config: vault.config,
            credential: {
              role_id: "fixture-role",
              token: "fixture-vault-token",
            },
          }),
    });
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: "Add secret store" }),
      ).toBeNull(),
    );
  },
);

it("edits store metadata without a credential, but requires the complete credential for a different endpoint", async () => {
  const user = userEvent.setup();
  const key = credentialKeys("ws_test").item(externalCredential.id);
  cache.setQueryData(key, externalCredential);
  fetcher.mockImplementation(
    async (request) => storeRead(request) ?? json({ ...vault, version: 4 }),
  );
  mount(<CredentialsPage />, "/credentials?tab=secret-stores");
  await storeAction(user, "Team vault", "Edit secret store");
  changeLabel("Name", "Renamed vault");
  expect(screen.queryByLabelText("Token")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Save changes" }));
  await waitFor(() => expect(requests("PATCH")).toHaveLength(1));
  expect(await requests("PATCH")[0].clone().json()).toEqual({
    name: "Renamed vault",
  });
  expect(requests("PATCH")[0].headers.get("If-Match")).toBe('"sstore_vault:3"');
  expect(cache.getQueryState(key)?.isInvalidated).toBe(false);
  await waitFor(() =>
    expect(
      screen.queryByRole("dialog", { name: "Edit secret store" }),
    ).toBeNull(),
  );

  await storeAction(user, "Team vault", "Edit secret store");
  changeLabel("Endpoint", "https://new-vault.test");
  expect(
    screen.getByText(
      "Changing configuration requires a complete replacement credential.",
    ),
  ).toBeTruthy();
  changeLabel("Token", "replacement");
  expect(screen.getByLabelText("Role ID").hasAttribute("required")).toBe(true);
  await user.click(screen.getByRole("button", { name: "Save changes" }));
  expect(requests("PATCH")).toHaveLength(1);
  changeLabel("Role ID", "fixture-role");
  await user.click(screen.getByRole("button", { name: "Save changes" }));
  await waitFor(() => expect(requests("PATCH")).toHaveLength(2));
  expect(await requests("PATCH")[1].clone().json()).toEqual({
    config: { endpoint: "https://new-vault.test" },
    credential: { role_id: "fixture-role", token: "replacement" },
  });
  await waitFor(() =>
    expect(cache.getQueryState(key)?.isInvalidated).toBe(true),
  );
});

it.each([400, 503])(
  "preserves the typed replacement after an HTTP %s save error",
  async (status) => {
    const user = userEvent.setup();
    const key = credentialKeys("ws_test").item(externalCredential.id);
    cache.setQueryData(key, externalCredential);
    fetcher.mockImplementation(
      async (request) =>
        storeRead(request) ??
        json(
          {
            error: {
              code: status === 400 ? "invalid_argument" : "unavailable",
              message: "fixture failure",
            },
          },
          status,
        ),
    );
    mount(<CredentialsPage />, "/credentials?tab=secret-stores");
    await storeAction(user, "Team vault", "Edit secret store");
    await user.click(
      await screen.findByRole("button", { name: "Replace credential" }),
    );
    changeLabel("Token", "typed-replacement");
    changeLabel("Role ID", "typed-role");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await screen.findByRole("alert");
    expect(screen.getByLabelText("Token", { exact: true })).toHaveProperty(
      "value",
      "typed-replacement",
    );
    expect(screen.getByLabelText("Role ID")).toHaveProperty(
      "value",
      "typed-role",
    );
    expect(cache.getQueryState(key)?.isInvalidated).toBe(status === 503);
  },
);

it.each([true, false])(
  "reloads a stale store and preserves credentials only if the endpoint is unchanged (changed: %s)",
  async (changed) => {
    const user = userEvent.setup();
    const latestEndpoint = changed
      ? "https://remote-vault.test"
      : vault.config.endpoint;
    const latest = {
      ...vault,
      config: { endpoint: latestEndpoint },
      version: 4,
    };
    fetcher.mockImplementation(async (request) => {
      if (request.method === "PATCH")
        return json(
          {
            error: { code: "precondition_failed", message: "fixture conflict" },
          },
          412,
        );
      return storeRead(request) ?? json(latest);
    });
    mount(<CredentialsPage />, "/credentials?tab=secret-stores");
    await storeAction(user, "Team vault", "Edit secret store");
    await user.click(
      await screen.findByRole("button", { name: "Replace credential" }),
    );
    changeLabel("Name", "My renamed vault");
    changeLabel("Mount", "locally-edited-mount");
    if (changed) changeLabel("Endpoint", "https://local-draft.test");
    changeLabel("Token", "old-endpoint-token");
    changeLabel("Role ID", "old-endpoint-role");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    const reload = await screen.findByRole("button", {
      name: "Load current version",
    });
    expect(
      screen.getByLabelText("Token", { exact: true }).matches(":disabled"),
    ).toBe(true);
    expect(screen.getByLabelText("Role ID").matches(":disabled")).toBe(true);
    await user.click(reload);
    await waitFor(() =>
      expect(
        screen.queryByRole("button", {
          name: "Load current version",
        }),
      ).toBeNull(),
    );
    expect(screen.getByLabelText("Endpoint")).toHaveProperty(
      "value",
      latestEndpoint,
    );
    expect(screen.getByLabelText("Mount")).toHaveProperty(
      "value",
      "locally-edited-mount",
    );
    expect(screen.getByLabelText("Name", { exact: true })).toHaveProperty(
      "value",
      "My renamed vault",
    );
    expect(screen.getByLabelText("Token", { exact: true })).toHaveProperty(
      "value",
      changed ? "" : "old-endpoint-token",
    );
    expect(screen.getByLabelText("Role ID")).toHaveProperty(
      "value",
      changed ? "" : "old-endpoint-role",
    );
    if (changed) {
      expect(
        screen.getByText(
          "The saved configuration changed. Review it and re-enter the credential.",
        ),
      ).toBeTruthy();
      await user.click(screen.getByRole("button", { name: "Save changes" }));
      expect(requests("PATCH")).toHaveLength(1);
    }
  },
);

it("shows schema validation details before saving a connection", async () => {
  const user = userEvent.setup();
  fetcher.mockImplementation(
    async (request) => storeRead(request) ?? json(vault),
  );
  mount(<CredentialsPage />, "/credentials?tab=secret-stores");
  await storeAction(user, "Team vault", "Edit secret store");
  changeLabel("Endpoint", "incorrect-endpoint");
  changeLabel("Token", "typed-replacement");
  changeLabel("Role ID", "typed-role");
  fireEvent.submit(
    screen
      .getByRole("dialog", { name: "Edit secret store" })
      .querySelector("form")!,
  );
  expect((await screen.findByRole("alert")).textContent).toContain(
    'settings/endpoint must match format "uri"',
  );
  expect(requests("PATCH")).toHaveLength(0);
});

it("offers retry when schema discovery fails during a workspace store edit", async () => {
  const user = userEvent.setup();
  let fail = true;
  fetcher.mockImplementation(async (request) => {
    if (fail && new URL(request.url).pathname.endsWith("/secret-store-types"))
      return json(
        { error: { code: "unavailable", message: "fixture failure" } },
        503,
      );
    return storeRead(request) ?? json(vault);
  });
  mount(<CredentialsPage />, "/credentials?tab=secret-stores");
  await storeAction(user, "Team vault", "Edit secret store");
  const dialog = within(
    screen.getByRole("dialog", { name: "Edit secret store" }),
  );
  const retry = await dialog.findByRole("button", { name: "Reload" });
  expect(dialog.queryByLabelText("Endpoint")).toBeNull();
  fail = false;
  await user.click(retry);
  expect(await dialog.findByLabelText("Endpoint")).toHaveProperty(
    "value",
    vault.config.endpoint,
  );
});

it("shows operator-managed authentication as read-only while allowing a store to be disabled", async () => {
  const user = userEvent.setup();
  fetcher.mockImplementation(
    async (request) =>
      storeRead(request) ?? json({ ...managed, enabled: false, version: 4 }),
  );
  mount(<CredentialsPage />, "/credentials?tab=secret-stores");
  await storeAction(user, "Managed vault", "Edit secret store");
  const dialog = await screen.findByRole("dialog", {
    name: "Edit secret store",
  });
  expect(within(dialog).getByText("Profile: platform-prod")).toBeTruthy();
  expect(within(dialog).queryByLabelText("Endpoint")).toBeNull();
  expect(within(dialog).queryByLabelText("Token")).toBeNull();
  await user.click(within(dialog).getByRole("switch", { name: "Enabled" }));
  await user.click(
    within(dialog).getByRole("button", { name: "Save changes" }),
  );
  await waitFor(() => expect(requests("PATCH")).toHaveLength(1));
  expect(await requests("PATCH")[0].clone().json()).toEqual({ enabled: false });
});

it.each([204, 503])(
  "reports a runner's probe result (HTTP %s) without leaking diagnostics or allowing edits",
  async (status) => {
    context.write = false;
    const user = userEvent.setup();
    fetcher.mockImplementation(
      async (request) =>
        storeRead(request) ??
        (status === 204
          ? new Response(null, { status })
          : json(
              {
                error: {
                  code: "unavailable",
                  message: "private-upstream-body",
                  details: { reason: "secret_store_timeout" },
                },
              },
              status,
            )),
    );
    mount(<CredentialsPage />, "/credentials?tab=secret-stores");
    const row = await screen.findByRole("row", { name: /Team vault/ });
    await user.click(within(row).getByRole("button", { name: "Actions" }));
    const test = await screen.findByRole("menuitem", {
      name: "Test connection",
    });
    expect(
      screen.queryByRole("menuitem", { name: "Edit secret store" }),
    ).toBeNull();
    expect(
      screen.queryByRole("menuitem", { name: "Delete secret store" }),
    ).toBeNull();
    await user.click(test);
    expect(
      await screen.findByText(
        status === 204
          ? "Secret store connection succeeded"
          : "secret_store_timeout",
      ),
    ).toBeTruthy();
    expect(new URL(requests("POST")[0].url).pathname).toBe(
      `/api/v1/secret-stores/${vault.id}/test`,
    );
    expect(screen.queryByText("private-upstream-body")).toBeNull();
  },
);

it("deletes a reviewed store revision only with write and explains reference conflicts", async () => {
  context.run = false;
  const user = userEvent.setup();
  fetcher.mockImplementation(
    async (request) =>
      storeRead(request) ??
      json(
        {
          error: {
            code: "conflict",
            message: "In use",
            details: { reason: "secret_store_in_use" },
          },
        },
        409,
      ),
  );
  mount(<CredentialsPage />, "/credentials?tab=secret-stores");
  await storeAction(user, "Team vault", "Delete secret store");
  await user.click(
    within(await screen.findByRole("dialog")).getByRole("button", {
      name: "Delete secret store",
    }),
  );
  expect(
    await screen.findByText(/Rotate or revoke egress credentials/),
  ).toBeTruthy();
  expect(requests("DELETE")[0].headers.get("If-Match")).toBe(
    '"sstore_vault:3"',
  );
  expect(
    within(screen.getByRole("dialog")).getByText("Team vault"),
  ).toBeTruthy();
});

it("creates from an enabled store, enforcing its required field and hiding the locator from caches", async () => {
  const user = userEvent.setup();
  const other = { ...aws, name: vault.name };
  fetcher.mockImplementation(
    async (request) =>
      storeRead(request, [vault, other, disabledStore]) ??
      json(externalCredential, 201),
  );
  mount(<CredentialEditor operation={{ kind: "create" }} />);
  await user.click(screen.getByRole("button", { name: "Add credential" }));
  changeLabel("Name", "External token");
  changeLabel("Domains", "api.github.com");
  await user.click(
    screen.getByRole("button", { name: "External secret store" }),
  );
  await user.click(
    await screen.findByRole("combobox", { name: "Secret store" }),
  );
  expect(screen.queryByRole("option", { name: /Offline store/ })).toBeNull();
  const sameName = screen.getAllByRole("option", { name: /Team vault/ });
  expect(sameName.map((option) => option.textContent)).toEqual([
    expect.stringContaining(vault.id),
    expect.stringContaining(other.id),
  ]);
  await user.click(within(screen.getByRole("listbox")).getByText(vault.id));
  changeLabel("Secret key", "team/private-path");
  expect(screen.getByLabelText("Secret field").hasAttribute("required")).toBe(
    true,
  );
  await user.click(screen.getByRole("button", { name: "Create credential" }));
  expect(requests("POST")).toHaveLength(0);
  changeLabel("Secret field", "token");
  changeLabel("Secret version (optional)", "21");
  await user.click(screen.getByRole("button", { name: "Create credential" }));
  await waitFor(() => expect(requests("POST")).toHaveLength(1));
  expect(await requests("POST")[0].clone().json()).toMatchObject({
    secret_ref: {
      store_id: vault.id,
      key: "team/private-path",
      field: "token",
      version: "21",
    },
  });
  expect(await requests("POST")[0].clone().json()).not.toHaveProperty("value");
  expect(
    JSON.stringify(
      cache
        .getQueryCache()
        .getAll()
        .map((item) => item.state.data),
    ),
  ).not.toContain("team/private-path");
  expect(
    JSON.stringify(
      cache
        .getMutationCache()
        .getAll()
        .map((item) => item.state.variables),
    ),
  ).not.toContain("team/private-path");
});

it.each(["inline", "external"] as const)(
  "rotates a credential with %s source in place to the other source",
  async (source) => {
    const user = userEvent.setup();
    fetcher.mockImplementation(
      async (request) =>
        storeRead(request) ??
        json(source === "inline" ? externalCredential : credential, 202),
    );
    mount(
      <CredentialEditor
        operation={{
          kind: "rotate",
          credential: source === "inline" ? credential : externalCredential,
        }}
      />,
    );
    await user.click(screen.getByRole("button", { name: "Rotate credential" }));
    if (source === "inline") {
      await user.click(
        screen.getByRole("button", { name: "External secret store" }),
      );
      await choose(user, "Secret store", /Cloud secrets/);
      expect(
        screen
          .getByLabelText("Secret field (optional)")
          .hasAttribute("required"),
      ).toBe(false);
      changeLabel("Secret key", "ci/token");
      await user.click(
        screen.getByRole("button", { name: "Save new reference" }),
      );
    } else {
      expect(
        (await screen.findByLabelText<HTMLInputElement>("Secret key")).value,
      ).toBe("");
      await user.click(screen.getByRole("button", { name: "Inline value" }));
      changeLabel("Token", "new-inline-value");
      await user.click(screen.getByRole("button", { name: "Save new token" }));
    }
    await waitFor(() => expect(requests("PUT")).toHaveLength(1));
    const request = requests("PUT")[0];
    expect(new URL(request.url).pathname).toBe(
      `/api/v1/egress-credentials/${credential.id}/value`,
    );
    expect(request.headers.get("If-Match")).toBe('"ecred_test:1"');
    expect(await request.clone().json()).toEqual(
      source === "inline"
        ? { secret_ref: { store_id: aws.id, key: "ci/token" } }
        : { value: "new-inline-value" },
    );
  },
);

it.each(["credential", "environment"])(
  "reports disabled-store removal only after confirmation in the %s Session view",
  async (view) => {
    const user = userEvent.setup();
    const fromDisabledStore = {
      ...externalCredential,
      secret_store_id: disabledStore.id,
      credential_version: reference.credential_version,
    };
    let confirmed = false;
    fetcher.mockImplementation(async () =>
      sessionPage(
        [
          {
            ...reference,
            execution_active: true,
            status: confirmed ? "applied" : "pending",
            applied_credential_version: confirmed
              ? null
              : reference.applied_credential_version,
            applied_session_id: confirmed ? null : reference.applied_session_id,
            applied_device_generation: confirmed
              ? null
              : reference.applied_device_generation,
            applied_at: confirmed ? null : reference.applied_at,
          },
        ],
        null,
        {
          ...idleSummary,
          on_next_use: 0,
          applied: confirmed ? 1 : 0,
          pending: confirmed ? 0 : 1,
        },
      ),
    );
    if (view === "credential")
      mount(<CredentialSessions credential={fromDisabledStore} />);
    else {
      mount(<EnvironmentCredentials environmentId="env_test" />);
      await user.click(screen.getByRole("button", { name: "Credentials" }));
    }
    expect(await screen.findByText("Awaiting synchronization")).toBeTruthy();
    expect(screen.queryByText("Removal confirmed")).toBeNull();

    confirmed = true;
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("Removal confirmed")).toBeTruthy();
    expect(screen.queryByText("No confirmed application")).toBeNull();
  },
);

it("searches by credential ID, source, store ID, and loaded store name", async () => {
  fetcher.mockImplementation(
    async (request) =>
      storeRead(request) ??
      page([
        externalCredential,
        { ...credential, id: "ecred_other", name: "Other credential" },
      ]),
  );
  mount(<CredentialsPage />);
  await screen.findByRole("row", { name: /Other credential/ });
  const search = screen.getByRole("searchbox", { name: "Search credentials" });
  for (const term of [
    externalCredential.id,
    "external",
    vault.id,
    vault.name,
  ]) {
    fireEvent.change(search, { target: { value: term } });
    await screen.findByRole("row", { name: /GitHub automation/ });
    expect(screen.queryByRole("row", { name: /Other credential/ })).toBeNull();
  }
});

it("keeps inventory available while requesting the store directory and lets a store search retry", async () => {
  const user = userEvent.setup();
  let resolveDirectory!: (response: Response) => void;
  const pending = new Promise<Response>((resolve) => {
    resolveDirectory = resolve;
  });
  let attempts = 0;
  fetcher.mockImplementation(async (request) => {
    if (new URL(request.url).pathname.endsWith("/secret-stores"))
      return attempts++ === 0 ? pending : page([vault]);
    return storeRead(request) ?? page([externalCredential]);
  });
  mount(<CredentialsPage />);
  await screen.findByRole("row", { name: /GitHub automation/ });
  fireEvent.change(
    screen.getByRole("searchbox", { name: "Search credentials" }),
    {
      target: { value: vault.name },
    },
  );
  expect(screen.queryByText("No matching credentials")).toBeNull();
  resolveDirectory(
    json({ error: { code: "unavailable", message: "fixture failure" } }, 503),
  );
  const retry = await screen.findByRole("button", { name: "Reload" });
  expect(screen.queryByText("No matching credentials")).toBeNull();
  await user.click(retry);
  expect(
    await screen.findByRole("row", { name: /GitHub automation/ }),
  ).toBeTruthy();
});

it("shows external store metadata, refreshes the source, and syncs via the separate Session endpoint", async () => {
  const user = userEvent.setup();
  let current = externalCredential;
  fetcher.mockImplementation(async (request) => {
    const path = new URL(request.url).pathname;
    if (path.endsWith("/refresh")) {
      current = { ...current, credential_version: 7, version: 7 };
      return json(current, 202);
    }
    if (path.endsWith("/sync")) return json({}, 202);
    if (path.endsWith("/sessions")) return sessionPage([reference]);
    return storeRead(request) ?? json(current);
  });
  detail("/credentials/ecred_test?tab=configuration");
  expect(await screen.findByText("External")).toBeTruthy();
  const link = await screen.findByRole("link", { name: "Team vault" });
  expect(link.getAttribute("href")).toContain(
    `tab=secret-stores&store=${vault.id}`,
  );
  expect(screen.queryByText("Token", { exact: true })).toBeNull();
  await user.click(
    screen.getByRole("button", { name: "Refresh external secret" }),
  );
  expect(
    await screen.findByText("Refresh completed. Credential version: 7."),
  ).toBeTruthy();
  expect(screen.getByText("7", { exact: true })).toBeTruthy();
  await user.click(screen.getByRole("tab", { name: "Session application" }));
  await user.click(
    await screen.findByRole("button", { name: "Sync active Sessions" }),
  );
  await waitFor(() =>
    expect(
      requests("POST").map((request) =>
        new URL(request.url).pathname.split("/").at(-1),
      ),
    ).toEqual(["refresh", "sync"]),
  );
});

it.each(["no-write", "revoked", "inline"] as const)(
  "does not offer refresh for credential variant %s",
  async (variant) => {
    context.write = variant !== "no-write";
    const current =
      variant === "inline"
        ? credential
        : {
            ...externalCredential,
            state: variant === "revoked" ? "revoked" : "active",
          };
    fetcher.mockImplementation(
      async (request) => storeRead(request) ?? json(current),
    );
    detail("/credentials/ecred_test?tab=configuration");
    expect(
      await screen.findByText(variant === "inline" ? "Inline" : "External"),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Refresh external secret" }),
    ).toBeNull();
  },
);
