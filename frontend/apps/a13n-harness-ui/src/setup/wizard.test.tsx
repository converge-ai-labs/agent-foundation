// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { BrowserRouter, Link, Route, Routes } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createTransport, type Schema } from "../transport/client";
import { TransportContext } from "../transport/context";
import { LanguageProvider } from "../i18n/language";
import { i18n } from "../i18n";
import { ConnectivityContext } from "../shell/connection";
import { ConnectivityStore } from "../transport/connectivity";
import { isConnectionError } from "../transport/client";

const checking = new ConnectivityStore(isConnectionError, () => {});
import { SetupWizard } from "./wizard";
import { SetupPage } from "./setup";
import {
  readWizardDraft,
  saveWizardDraft,
  wizardDismissed,
} from "./wizard-state";

const status: Schema<"SetupStatus"> = {
  needed: true,
  fresh: true,
  draft_scope: "test-installation",
  configuration_path: "/tmp/config.yaml",
  providers: [
    { provider: "codex", available: true, selected: true, action: "none" },
  ],
  agents: {},
  projects: {},
  default_agent: null,
  default_project: null,
  environment_profile: "environment-native",
  defaults: { environment_profile: "environment-native", shell_review: true },
};
const json = (body: unknown, code = 200) =>
  new Response(JSON.stringify(body), {
    status: code,
    headers: { "Content-Type": "application/json" },
  });
const files = {
  "config.yaml": "defaults: {agent: agent-primary}\n",
  "agents/codex.yaml": "id: agent-primary\n",
};
let published = false;
let created = false;
let creationId = "";
let keyReferences: string[] = [];
let calls: { path: string; method: string; body?: Record<string, unknown> }[] =
  [];
let override: ((request: Request) => Promise<Response | undefined>) | undefined;
async function fetcher(request: Request): Promise<Response> {
  const path = decodeURIComponent(new URL(request.url).pathname);
  const body =
    request.method === "GET" || request.method === "DELETE"
      ? undefined
      : await request.clone().json();
  calls.push({ path, method: request.method, body });
  const response = await override?.(request);
  if (response) return response;
  if (path === "/api/acp-agents/presets") return json([]);
  if (path === "/api/auth/logins") return json(null);
  if (
    path.startsWith("/api/auth/accounts/") ||
    path.startsWith("/api/subscriptions/accounts/")
  )
    return json({
      usable: true,
      availability: "available",
      required_action: "none",
      account_id: "account-test",
      source: "file",
      expiry: "valid",
      shared_with_cli: false,
    });
  if (path === "/api/auth/keys") {
    if (request.method === "PUT") {
      keyReferences.push(body.credential_ref);
      return json({ credential_ref: body.credential_ref });
    }
    return json(keyReferences.map((credential_ref) => ({ credential_ref })));
  }
  if (path === "/api/models/choices")
    return json({
      connections: [
        {
          id: "codex",
          label: "Codex subscription",
          provider: "openai-codex",
          authentication: "codex_subscription",
          account: {
            provider: "codex",
            managed_accounts: true,
            supports_groups: true,
            supports_usage: true,
            supports_allow_credits: true,
            supports_reset_vouchers: true,
            label: "Codex",
            login_methods: ["device", "browser"],
          },
          models: [{ value: "gpt-5.6-sol", label: "Release Codex model" }],
          default_model: "gpt-5.6-sol",
        },
        {
          id: "chatgpt-subscription",
          label: "ChatGPT subscription",
          provider: "chatgpt",
          authentication: "chatgpt_subscription",
          account: {
            provider: "chatgpt",
            label: "ChatGPT",
            login_methods: ["manual_callback"],
          },
          models: [{ value: "fixture", label: "Fixture" }],
          default_model: "fixture",
        },
        {
          id: "openai-responses",
          label: "OpenAI API",
          provider: "openai-responses",
          authentication: "api_key",
          base_url: "https://api.openai.com/v1",
          supports_base_url: true,
          credential_env: "OPENAI_API_KEY",
          supports_session_affinity: true,
          models: [{ value: "gpt-5.4", label: "GPT-5.4" }],
          default_model: "gpt-5.4",
        },
      ],
      session_affinity_presets: [
        {
          label: "LiteLLM",
          header: "x-litellm-session-id",
          description: "Enable session affinity on your gateway first.",
        },
      ],
    });
  if (path === "/api/models/catalog")
    return json({ items: [], status: "unavailable" });
  if (path === "/api/models/options")
    return json({
      name: body.model_id,
      route: `${body.connection}:${body.model_id}`,
      presets: [
        { value: "high", label: "High", settings: { thinking: "high" } },
      ],
      context_window: 350000,
      known_context_window: null,
      native_tools: [],
      shell_review_models: [
        { value: "gpt-5.4-mini", label: "GPT-5.4 mini" },
        { value: "gpt-5.4", label: "GPT-5.4" },
      ],
    });
  if (path === "/api/models/prepare")
    return json({
      route: `${body.connection === "codex" ? "openai-codex" : body.connection}:${body.model_id}`,
      authentication: body.authentication ?? { kind: "codex_subscription" },
      model_configuration: body.base_url ? { base_url: body.base_url } : {},
      settings: { thinking: "high" },
      model_characteristics: { context_window_tokens: 350000 },
    });
  if (path === "/api/envd")
    return json({ installed: false, phase: "idle", source: "managed" });
  if (path === "/api/setup/preview")
    return json({
      files,
      preserved_paths: [],
      project_paths: ["/tmp/staging"],
    });
  if (path === "/api/setup/apply") {
    published = true;
    return json({ completed: true, published_paths: Object.keys(files) });
  }
  if (path.startsWith("/api/configuration/sources/"))
    return published
      ? json({
          content: files[path.split("/sources/")[1] as keyof typeof files],
        })
      : json(
          { error: { code: "source_not_found", message: "Not saved" } },
          404,
        );
  if (path === "/api/setup")
    return json({
      ...status,
      needed: !published,
      fresh: !published,
      default_agent: published ? "agent-primary" : null,
    });
  if (path === "/api/threads" && request.method === "POST") {
    created = true;
    creationId = body.thread_id;
    return json({ thread_id: creationId });
  }
  if (path.startsWith("/api/threads/"))
    return created
      ? json({
          thread: {
            thread_id: creationId,
            configuration: {
              agent_source: { kind: "agent", id: "agent-primary" },
              environment_profile_id: "environment-native",
              project_id: null,
            },
          },
        })
      : json(
          {
            error: { code: "thread_missing", message: "Thread does not exist" },
          },
          400,
        );
  throw new Error(`Unexpected request: ${request.method} ${path}`);
}
function mount(selected = status, disconnected = false, page = false) {
  const queries = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false, networkMode: "always" },
    },
  });
  const transport = createTransport("", () => {});
  const view = render(
    <LanguageProvider>
      <QueryClientProvider client={queries}>
        <TransportContext value={transport}>
          <ConnectivityContext.Provider value={disconnected ? checking : null}>
            <BrowserRouter>
              <Routes>
                <Route
                  path="/setup"
                  element={
                    page ? <SetupPage /> : <SetupWizard status={selected} />
                  }
                />
                <Route path="/threads/:threadId" element={<p>First chat</p>} />
                <Route path="/" element={<p>Workbench</p>} />
                <Route
                  path="/settings/agents"
                  element={
                    <Link to="/setup?wizard=1&from=agents">
                      Guided setup from Agents
                    </Link>
                  }
                />
              </Routes>
            </BrowserRouter>
          </ConnectivityContext.Provider>
        </TransportContext>
      </QueryClientProvider>
    </LanguageProvider>,
  );
  return { ...view, queries };
}
beforeEach(() => {
  localStorage.clear();
  calls = [];
  published = false;
  created = false;
  creationId = "";
  keyReferences = [];
  override = undefined;
  window.history.replaceState(null, "", "/setup");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  vi.stubGlobal("fetch", vi.fn(fetcher));
});
afterEach(async () => {
  cleanup();
  vi.useRealTimers();
  await i18n.changeLanguage("en");
  vi.unstubAllGlobals();
});
async function continueStep() {
  await waitFor(() =>
    expect(
      (screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false),
  );
  fireEvent.click(screen.getByRole("button", { name: "Continue" }));
}
async function reviewConfiguration() {
  await chooseModel();
  await continueStep();
  await screen.findByText("Generated files (2)");
  await waitFor(() =>
    expect(
      (
        screen.getByRole("button", {
          name: "Save and start",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false),
  );
}

it("keeps a connected account ready when reselecting the current connection", async () => {
  mount();
  await chooseModel();
  fireEvent.click(screen.getByRole("button", { name: /Codex subscription/ }));
  await continueStep();
  expect(
    await screen.findByRole("heading", { name: "Capabilities and workspace" }),
  ).toBeTruthy();
});

it("uses server model choices, saves, reconciles and creates exactly one chat without sending input", async () => {
  mount();
  await reviewConfiguration();
  expect(
    screen.getByText(/Automatic memory updates use model quota/),
  ).toBeTruthy();
  const identity = readWizardDraft(status.draft_scope!)!.threadId;
  expect(identity).toMatch(/^thread_[0-9a-f]{32}$/);
  expect(
    screen.queryByRole("button", { name: "Review configuration" }),
  ).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Save and start" }));
  await screen.findByText("First chat");
  expect(creationId).toBe(identity);
  expect(
    calls.filter((c) => c.path === "/api/threads" && c.method === "POST"),
  ).toHaveLength(1);
  expect(
    calls.some(
      (c) => c.path.includes("submit") || c.path.includes("preflight"),
    ),
  ).toBe(false);
  expect(readWizardDraft(status.draft_scope!)).toBeUndefined();
});

it.each(["_"])(
  "restores a retained thread%s identity without reallocating it",
  async (separator) => {
    const identity = `thread${separator}${"a".repeat(32)}`;
    saveWizardDraft(status.draft_scope!, {
      version: 2,
      step: 0,
      track: "subscription",
      engine: "codex",
      selection: { ...status.defaults!, default_agent: "agent-primary" },
      threadId: identity,
    });
    expect(readWizardDraft(status.draft_scope!)?.threadId).toBe(identity);
    mount();
    await reviewConfiguration();
    fireEvent.click(screen.getByRole("button", { name: "Save and start" }));
    await screen.findByText("First chat");
    expect(creationId).toBe(identity);
  },
);

it("recovers lost publication and creation acknowledgements through exact reads, without duplicate writes", async () => {
  override = async (request) => {
    const path = new URL(request.url).pathname;
    if (path === "/api/setup/apply") {
      published = true;
      throw new TypeError("Lost publication response");
    }
    if (path === "/api/threads" && request.method === "POST") {
      created = true;
      creationId = (await request.json()).thread_id;
      throw new TypeError("Lost creation response");
    }
    return undefined;
  };
  mount();
  await reviewConfiguration();
  fireEvent.click(screen.getByRole("button", { name: "Save and start" }));
  await screen.findByText("First chat");
  expect(calls.filter((c) => c.path === "/api/setup/apply")).toHaveLength(1);
  expect(calls.filter((c) => c.path === "/api/threads")).toHaveLength(1);
});

it("keeps partial publication pending across reload and never automatically retries", async () => {
  override = async (request) => {
    if (new URL(request.url).pathname === "/api/setup/apply")
      return json({
        completed: false,
        error_message: "Partial save",
        published_paths: [],
      });
  };
  const view = mount();
  await reviewConfiguration();
  fireEvent.click(screen.getByRole("button", { name: "Save and start" }));
  await screen.findByText("Not saved");
  expect(readWizardDraft(status.draft_scope!)?.pending?.files).toEqual(files);
  view.unmount();
  mount();
  await screen.findByText("Resume your saved setup");
  expect(calls.filter((c) => c.path === "/api/setup/apply")).toHaveLength(1);
  expect(calls.some((c) => c.path === "/api/threads")).toBe(false);
});

it("automatically checks Sandbox after selection, reports failure and never downgrades it", async () => {
  override = async (request) => {
    if (new URL(request.url).pathname === "/api/environments/preflight")
      return json({
        ready: false,
        message: "Isolation unavailable",
        instructions: ["Fix the host or explicitly select Full Control."],
      });
  };
  mount();
  await chooseModel();
  await continueStep();
  fireEvent.click(screen.getByRole("button", { name: "Sandbox" }));
  await screen.findByText("Generated files (2)");
  expect(
    (
      screen.getByRole("button", {
        name: "Save and start",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  await screen.findByText("Isolation unavailable");
  expect(
    readWizardDraft(status.draft_scope!)?.selection.environment_profile,
  ).toBe("environment-sandbox");
  expect(calls.some((c) => c.path === "/api/setup/apply")).toBe(false);
});

it("retains nonsecret choices on refresh and dismissal, never the API key input", async () => {
  const view = mount();
  await selectApi();
  fireEvent.change(await screen.findByLabelText("Provider API key"), {
    target: { value: "never-store-this-secret" },
  });
  await waitFor(() =>
    expect(readWizardDraft(status.draft_scope!)).toBeTruthy(),
  );
  expect(JSON.stringify(localStorage)).not.toContain("never-store-this-secret");
  view.unmount();
  mount();
  expect(
    ((await screen.findByLabelText("Provider API key")) as HTMLInputElement)
      .value,
  ).toBe("");
  expect(readWizardDraft("different-installation")).toBeUndefined();
  fireEvent.click(screen.getAllByRole("button", { name: "Set up later" })[0]!);
  await screen.findByText("Workbench");
  expect(wizardDismissed(status.draft_scope!)).toBe(true);
});

it.each(["codex"])(
  "resumes an active %s device login without starting another authorization",
  async (provider) => {
    override = async (request) => {
      const path = new URL(request.url).pathname;
      if (provider !== "codex" && path === "/api/models/choices")
        return json({
          connections: [
            {
              id: provider,
              provider,
              label: "Example Cloud",
              authentication: "plugin_subscription",
              default_model: "demo",
              models: [],
              account: {
                provider,
                label: "Example Cloud",
                login_methods: ["device"],
                managed_accounts: true,
                supports_groups: true,
              },
            },
          ],
        });
      if (
        path === "/api/auth/logins" ||
        path === "/api/auth/logins/login-restored"
      )
        return json({
          session_id: "login-restored",
          account_id: `acct-${provider}-default`,
          provider,
          method: "device",
          state: "waiting",
          verification_url: "https://example.com/device",
          user_code: "ABCD-1234",
        });
    };
    mount();
    await selectTrack("Subscription");
    if (provider !== "codex") {
      fireEvent.click(
        await screen.findByRole("button", { name: /Example Cloud/ }),
      );
    }
    await screen.findByText("ABCD-1234");
    expect(
      screen.getByRole("link", { name: /Open provider sign-in/ }),
    ).toBeTruthy();
    expect(
      calls.filter((c) => c.path === "/api/auth/logins" && c.method === "POST"),
    ).toHaveLength(0);
    expect(JSON.stringify(localStorage)).not.toContain("ABCD-1234");
  },
);

it("does not complete recovery into an existing chat with different execution authority", async () => {
  const first = mount();
  await chooseModel();
  await waitFor(() =>
    expect(readWizardDraft(status.draft_scope!)).toBeTruthy(),
  );
  const draft = readWizardDraft(status.draft_scope!)!;
  first.unmount();
  published = true;
  created = true;
  creationId = draft.threadId;
  saveWizardDraft(status.draft_scope!, {
    ...draft,
    step: 1,
    pending: {
      selection: {
        ...draft.selection,
        default_agent: "agent-primary",
        environment_profile: "environment-sandbox",
      },
      files,
    },
  });
  mount();
  fireEvent.click(
    await screen.findByRole("button", {
      name: "Resume setup",
    }),
  );
  await screen.findByText(/first chat already uses different settings/);
  expect(window.location.pathname).toBe("/setup");
  expect(readWizardDraft(status.draft_scope!)?.pending).toBeTruthy();
  expect(
    calls.some(
      (call) => call.path === "/api/threads" && call.method === "POST",
    ),
  ).toBe(false);
});

it("never persists credentials embedded in an endpoint, even before backend validation returns", async () => {
  mount();
  await selectApi();
  fireEvent.change(await screen.findByLabelText("Provider API key"), {
    target: { value: "fake-test-key" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save API key" }));
  fireEvent.click(await screen.findByText("Base URL", { selector: "summary" }));
  const input = await screen.findByLabelText("Base URL");
  for (const url of [
    "https://user:embedded-secret@example.com/v1",
    "https://example.com/v1?api_key=embedded-secret",
  ]) {
    fireEvent.change(input, { target: { value: url } });
    expect((input as HTMLInputElement).value).toBe(url);
    expect(JSON.stringify(localStorage)).not.toContain("embedded-secret");
  }
});

it("offers affinity presets and captures a custom replacement alongside the endpoint", async () => {
  mount();
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await selectApi();
  fireEvent.change(await screen.findByLabelText("Provider API key"), {
    target: { value: "test-key" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save API key" }));
  await waitFor(() =>
    expect(
      (
        screen.getByRole("button", {
          name: "Continue",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false),
  );
  await user.click(
    await screen.findByText("Model defaults", { selector: "summary" }),
  );
  const affinity = screen.getByRole("combobox", {
    name: "Gateway session affinity",
  });
  await user.click(affinity);
  await user.click(await screen.findByRole("option", { name: /LiteLLM/ }));
  expect(
    readWizardDraft(status.draft_scope!)?.selection.model?.model_configuration
      ?.session_affinity_header,
  ).toBe("x-litellm-session-id");

  await user.click(affinity);
  await user.click(
    await screen.findByRole("option", { name: "Custom header" }),
  );
  const input = (await screen.findByLabelText(
    "Session affinity header",
  )) as HTMLInputElement;
  expect(input.value).toBe("x-litellm-session-id");
  fireEvent.change(input, { target: { value: "x-company-session" } });
  await continueStep();
  const model = readWizardDraft(status.draft_scope!)?.selection.model;
  expect(model?.model_configuration).toEqual({
    base_url: "https://api.openai.com/v1",
    session_affinity_header: "x-company-session",
  });
  expect(model?.settings).not.toHaveProperty("extra_headers");
});

it("keeps a newly selected API connection when an initial prepare resolves mid-switch", async () => {
  let resolvePrepare: ((response: Response) => void) | undefined;
  let prepareEntered!: () => void;
  const prepareStarted = new Promise<void>((resolve) => {
    prepareEntered = resolve;
  });
  override = async (request) => {
    if (
      new URL(request.url).pathname === "/api/models/prepare" &&
      !resolvePrepare
    ) {
      prepareEntered();
      return new Promise<Response>((resolve) => {
        resolvePrepare = resolve;
      });
    }
    return undefined;
  };
  const { queries } = mount();
  const oldRecipe = json({
    route: "openai-codex:gpt-5.6-sol",
    authentication: { kind: "codex_subscription" },
    model_configuration: {},
    settings: { thinking: "high" },
    model_characteristics: { context_window_tokens: 350000 },
  });
  try {
    await selectTrack("Subscription");
    await prepareStarted;
    await selectApi();
    await screen.findByLabelText("Provider API key");
    const selection = readWizardDraft(status.draft_scope!)?.selection;
    expect(queries.isMutating()).toBeGreaterThan(0);
    await act(async () => resolvePrepare!(oldRecipe));
    await waitFor(() => expect(queries.isMutating()).toBe(0));
    expect(screen.getByLabelText("Provider API key")).toBeTruthy();
    expect(
      screen.getByRole("combobox", { name: "All API providers" }).textContent,
    ).toContain("OpenAI API");
    expect(readWizardDraft(status.draft_scope!)?.selection).toEqual(selection);
  } finally {
    resolvePrepare?.(oldRecipe);
  }
});

it("uses a detected server key and configures shell review on the workspace step", async () => {
  const first = mount({ ...status, detected_env_keys: ["OPENAI_API_KEY"] });
  await selectApi();
  fireEvent.click(
    await screen.findByRole("button", { name: "Use server key" }),
  );
  await continueStep();
  const review = screen.getByRole("switch", { name: "Shell review" });
  expect(review.getAttribute("aria-checked")).toBe("false");
  expect(
    screen.queryByRole("switch", { name: "Set as default agent" }),
  ).toBeNull();
  fireEvent.click(review);
  fireEvent.change(await screen.findByLabelText("Review model ID (optional)"), {
    target: { value: "custom/reviewer" },
  });
  await waitFor(() =>
    expect(
      calls.findLast((call) => call.path === "/api/setup/preview")?.body,
    ).toMatchObject({
      shell_review: true,
      shell_review_model: "custom/reviewer",
      model: { authentication: { kind: "api_key", env: "OPENAI_API_KEY" } },
    }),
  );
  first.unmount();
  mount();
  expect(
    await screen.findByLabelText("Review model ID (optional)"),
  ).toHaveProperty("value", "custom/reviewer");
});

async function selectTrack(track: "Subscription" | "API Key") {
  fireEvent.click(
    await screen.findByRole("button", { name: new RegExp(`^${track}`) }),
  );
  await continueStep();
}

async function selectApi() {
  if (screen.queryByRole("button", { name: "Back" })) {
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
  }
  await selectTrack("API Key");
}

async function chooseModel() {
  await selectTrack("Subscription");
  expect(await screen.findByText(/Account: account-test/)).toBeTruthy();
}

it("shows download, verification and isolation progress; cancels and retries before saving Sandbox", async () => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  let complete: ((value: Response) => void) | undefined;
  let phase = "downloading";
  let aborted = false;
  override = async (request) => {
    const path = new URL(request.url).pathname;
    if (path === "/api/envd")
      return json({
        phase,
        installed: phase === "idle",
        downloaded_bytes: 1048576,
        total_bytes: 2097152,
      });
    if (path === "/api/environments/preflight")
      return new Promise((resolve, reject) => {
        complete = resolve;
        request.signal.addEventListener("abort", () => {
          aborted = true;
          reject(new DOMException("Aborted", "AbortError"));
        });
      });
    if (created && path.startsWith("/api/threads/"))
      return json({
        thread: {
          thread_id: creationId,
          configuration: {
            agent_source: { kind: "agent", id: "agent-primary" },
            environment_profile_id: "environment-sandbox",
            project_id: null,
          },
        },
      });
  };
  mount();
  await reviewConfiguration();
  fireEvent.click(screen.getByRole("button", { name: "Sandbox" }));
  await screen.findByRole("progressbar", { name: "envd download" });
  expect(
    screen.getAllByText("Downloading envd… 1 MiB / 2 MiB").length,
  ).toBeGreaterThan(0);
  expect(
    (
      screen.getByRole("button", {
        name: "Save and start",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Cancel preparation" }));
  await waitFor(() => expect(aborted).toBe(true));
  expect(screen.getAllByText(/Preparation cancelled/).length).toBeGreaterThan(
    0,
  );
  phase = "verifying";
  fireEvent.click(screen.getByRole("button", { name: "Retry sandbox" }));
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(
    (await screen.findAllByText("Verifying envd download…")).length,
  ).toBeGreaterThan(0);
  phase = "idle";
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(
    (await screen.findAllByText("Checking Sandbox isolation…")).length,
  ).toBeGreaterThan(0);
  complete!(
    json({ ready: true, message: "Isolation ready", instructions: [] }),
  );
  await screen.findAllByText("Ready to save");
  await waitFor(() =>
    expect(
      (
        screen.getByRole("button", {
          name: "Save and start",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false),
  );
  fireEvent.click(screen.getByRole("button", { name: "Save and start" }));
  await screen.findByText("First chat");
  expect(calls.filter((call) => call.path === "/api/setup/apply")).toHaveLength(
    1,
  );
}, 10000);

it("cancels obsolete Sandbox checks when changing roots or returning to Direct", async () => {
  const aborted: string[] = [];
  override = async (request) => {
    if (new URL(request.url).pathname === "/api/setup/preview") {
      const selection = await request.json();
      return json({
        files,
        project_paths: [selection.project_path || "/tmp/staging"],
      });
    }
    if (new URL(request.url).pathname === "/api/environments/preflight") {
      const { project_path } = await request.clone().json();
      return new Promise((_, reject) =>
        request.signal.addEventListener("abort", () => {
          aborted.push(project_path);
          reject(new DOMException("Aborted", "AbortError"));
        }),
      );
    }
  };
  mount();
  await reviewConfiguration();
  fireEvent.click(screen.getByRole("button", { name: "Sandbox" }));
  await screen.findByRole("button", { name: "Cancel preparation" });
  fireEvent.change(screen.getByLabelText("Project directory (optional)"), {
    target: { value: "/other" },
  });
  await waitFor(() => expect(aborted).toContain("/tmp/staging"));
  await waitFor(() =>
    expect(
      calls.filter((call) => call.path === "/api/environments/preflight"),
    ).toHaveLength(2),
  );
  fireEvent.click(screen.getByRole("button", { name: "Full Control" }));
  await waitFor(() => expect(aborted).toContain("/other"));
  await waitFor(() =>
    expect(
      (
        screen.getByRole("button", {
          name: "Save and start",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false),
  );
  expect(calls.some((call) => call.path === "/api/setup/apply")).toBe(false);
});

it("shows configuration validation failures and recovers after correcting the Project directory", async () => {
  override = async (request) => {
    if (
      new URL(request.url).pathname === "/api/setup/preview" &&
      (await request.json()).project_path === "/missing"
    )
      return json(
        {
          error: {
            code: "project_missing",
            message: "Project directory does not exist",
          },
        },
        400,
      );
  };
  mount();
  await reviewConfiguration();
  fireEvent.change(screen.getByLabelText("Project directory (optional)"), {
    target: { value: "/missing" },
  });
  await screen.findByText("Project directory does not exist");
  expect(
    (
      screen.getByRole("button", {
        name: "Save and start",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  fireEvent.change(screen.getByLabelText("Project directory (optional)"), {
    target: { value: "" },
  });
  await waitFor(() =>
    expect(
      (
        screen.getByRole("button", {
          name: "Save and start",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false),
  );
  expect(screen.queryByText("Project directory does not exist")).toBeNull();
});

it("switches onboarding languages without losing choices, focus selection, or replaying preparation", async () => {
  mount();
  await reviewConfiguration();
  fireEvent.click(screen.getByText("Advanced"));
  const instructions = screen.getByLabelText(
    "Additional agent instructions",
  ) as HTMLTextAreaElement;
  fireEvent.change(instructions, {
    target: { value: "Keep my instructions 原样保留" },
  });
  instructions.setSelectionRange(5, 7);
  const identity = readWizardDraft(status.draft_scope!)!.threadId;
  const preparations = calls.filter(
    (c) => c.path === "/api/models/prepare",
  ).length;
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(screen.getByRole("combobox", { name: "Display language" }));
  await user.click(await screen.findByRole("option", { name: "简体中文" }));
  expect(screen.getByLabelText("附加智能体指令")).toBe(instructions);
  expect(instructions.value).toBe("Keep my instructions 原样保留");
  expect(instructions.selectionStart).toBe(5);
  expect(instructions.selectionEnd).toBe(7);
  expect(readWizardDraft(status.draft_scope!)!.threadId).toBe(identity);
  expect(calls.filter((c) => c.path === "/api/models/prepare")).toHaveLength(
    preparations,
  );
  expect(document.documentElement.lang).toBe("zh-CN");
  await screen.findByText("生成的文件（2）");
  expect(screen.getByText("第 3 步，共 3 步")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "保存并开始" }));
  await screen.findByText("First chat");
  expect(creationId).toBe(identity);
  expect(calls.filter((c) => c.path === "/api/setup/apply")).toHaveLength(1);
  expect(
    calls.filter((c) => c.path === "/api/threads" && c.method === "POST"),
  ).toHaveLength(1);
  expect(calls.some((c) => c.path.includes("submit"))).toBe(false);
});

it("keeps an unsaved provider key in memory when switching language without saving or persisting it", async () => {
  saveWizardDraft(status.draft_scope!, {
    version: 2,
    step: 1,
    track: "api",
    engine: "openai-responses",
    threadId: `thread_${"a".repeat(32)}`,
    selection: { ...status.defaults!, default_agent: "agent-primary" },
    modelDraft: {
      connection: "openai-responses",
      modelId: "gpt-5.4",
      baseUrl: "https://api.openai.com/v1",
    },
  });
  mount();
  const field = await screen.findByLabelText("Provider API key");
  fireEvent.change(field, {
    target: { value: "test-only-unsaved-provider-key" },
  });
  const writes = calls.filter((call) => call.method !== "GET").length;
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(screen.getByRole("combobox", { name: "Display language" }));
  await user.click(await screen.findByRole("option", { name: "简体中文" }));
  expect(screen.getByLabelText("提供商 API 密钥")).toBe(field);
  expect(field).toHaveProperty("value", "test-only-unsaved-provider-key");
  expect(JSON.stringify(localStorage)).not.toContain(
    "test-only-unsaved-provider-key",
  );
  expect(calls.filter((call) => call.method !== "GET")).toHaveLength(writes);
  expect(screen.getByRole("button", { name: "保存 API 密钥" })).toBeTruthy();
});

it.each([
  ["reconcile", true],
  ["first chat", false],
] as const)(
  "keeps %s network recovery with global notice=%s and allows resume",
  async (stage, disconnected) => {
    mount(status, disconnected);
    await reviewConfiguration();
    override = async (request) => {
      const path = new URL(request.url).pathname;
      if (
        (stage === "reconcile" &&
          path.startsWith("/api/configuration/sources/")) ||
        (stage === "first chat" && path.startsWith("/api/threads"))
      )
        throw new TypeError("Connection interrupted");
      return undefined;
    };
    fireEvent.click(screen.getByRole("button", { name: "Save and start" }));
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Resume setup" }),
      ).toHaveProperty("disabled", false),
    );
    if (disconnected) expect(screen.queryByRole("alert")).toBeNull();
    else
      expect(screen.getByRole("alert").textContent).toContain(
        "Unable to reach the server",
      );
    expect(readWizardDraft(status.draft_scope!)?.pending?.files).toEqual(files);
    override = undefined;
    fireEvent.click(screen.getByRole("button", { name: "Resume setup" }));
    await screen.findByText("First chat");
    expect(calls.filter((c) => c.path === "/api/setup/apply")).toHaveLength(1);
  },
);

const detectedAcp = [
  { id: "codex", name: "Codex", detected_path: "/bin/codex" },
  { id: "claude_code", name: "Claude Code", detected_path: "/bin/claude" },
  { id: "gemini_cli", name: "Gemini CLI", detected_path: "/bin/gemini" },
  { id: "antigravity", name: "Antigravity", detected_path: "/bin/agy" },
].map((preset) => ({ ...preset, availability: "installed" }));

async function openAcpChooser() {
  fireEvent.click(
    screen.getByText("External CLI agents (ACP)", { selector: "summary" }),
  );
  return screen.findByRole("button", { name: /Custom ACP/ });
}

it("keeps discovery inert and offers only non-redundant CLI imports for Codex", async () => {
  override = async (request) => {
    if (new URL(request.url).pathname === "/api/acp-agents/presets")
      return json(detectedAcp);
  };
  mount({ ...status, acp_presets: { "acp-claude-code": "claude_code" } });
  expect(calls.some(({ path }) => path === "/api/acp-agents/presets")).toBe(
    false,
  );
  expect(
    calls.some(
      ({ path }) =>
        path.endsWith("preset-auth") || path === "/api/models/prepare",
    ),
  ).toBe(false);
  await chooseModel();
  expect(
    screen.getByRole("button", { name: /Codex subscription/ }),
  ).toBeTruthy();
  const more = screen.getByText("More options", { selector: "summary" });
  expect(more.parentElement?.hasAttribute("open")).toBe(false);
  fireEvent.click(more);
  fireEvent.click(screen.getByRole("button", { name: /Sign in with ChatGPT/ }));
  expect(screen.getByText(/choose the native Codex subscription/)).toBeTruthy();
  await openAcpChooser();
  fireEvent.click(
    await screen.findByRole("button", { name: /Codex CLI \(ACP\)/ }),
  );
  expect(screen.getByText(/choose the native Codex subscription/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /Codex subscription/ }));
  await continueStep();
  fireEvent.click(
    screen.getByRole("button", { name: "Look for installed CLI agents" }),
  );
  const gemini = await screen.findByRole("switch", { name: "Gemini CLI" });
  expect(screen.queryByRole("switch", { name: "Codex" })).toBeNull();
  expect(screen.queryByRole("switch", { name: "Claude Code" })).toBeNull();
  fireEvent.click(gemini);
  await waitFor(() =>
    expect(
      calls.findLast(({ path }) => path === "/api/setup/preview")?.body,
    ).toMatchObject({
      additional_acp_presets: ["gemini_cli"],
      enable_live: true,
      enable_dictation: true,
      shell_review: true,
    }),
  );
});

it("signs into a detected ACP CLI before saving, then opens the published ACP agent", async () => {
  let finishLogin: (response: Response) => void;
  let signedIn = false;
  override = async (request) => {
    const path = new URL(request.url).pathname;
    if (path === "/api/acp-agents/presets") return json(detectedAcp);
    if (path === "/api/acp-agents/preset-auth") {
      const { preset, action } = await request.clone().json();
      if (preset !== "antigravity") return json({ state: "ready" });
      if (action === "login")
        return new Promise((resolve) => {
          finishLogin = resolve;
        });
      return json(
        signedIn
          ? { state: "ready" }
          : {
              state: "auth_required",
              methods: [{ id: "agy-browser", name: "Google", kind: "browser" }],
            },
      );
    }
    if (path === "/api/acp-agents/preset-auth/inputs")
      return json([
        {
          kind: "mcp_elicitation",
          request_id: "setup-input",
          thread_id: "acp-setup-preview",
          server_id: "acp",
          mode: "form",
          message: "Fixture sign-in",
          private_form: true,
          state: "pending",
          url: "https://example.test/sign-in",
          schema: {
            type: "object",
            properties: { callback: { type: "string" } },
            required: ["callback"],
          },
        },
      ]);
    if (path === "/api/acp-agents/preset-auth/inputs/setup-input/response") {
      signedIn = true;
      finishLogin(json({ state: "login_completed" }));
      return json({ state: "accepted" });
    }
    if (path === "/api/setup" && published)
      return json({
        ...status,
        fresh: false,
        needed: false,
        default_agent: "acp-antigravity",
      });
    if (path === "/api/setup/preview")
      return json({
        files,
        agent_id: "acp-antigravity",
        project_paths: ["/tmp/staging"],
      });
    if (path.startsWith("/api/threads/") && created)
      return json({
        thread: {
          configuration: {
            agent_source: { kind: "acp_agent", id: "acp-antigravity" },
            environment_profile_id: "environment-native",
            project_id: null,
          },
        },
      });
  };
  mount();
  await selectTrack("Subscription");
  await openAcpChooser();
  fireEvent.click(
    await screen.findByRole("button", { name: /Antigravity.*Installed/ }),
  );
  await screen.findByRole("button", { name: "Continue without signing in" });
  fireEvent.click(
    await screen.findByRole("button", { name: "Sign in with Google" }),
  );
  const callback = await screen.findByLabelText(
    "Callback URL or authorization code",
  );
  expect(callback.getAttribute("type")).toBe("password");
  expect(
    screen.queryByRole("button", { name: "Continue without signing in" }),
  ).toBeNull();
  fireEvent.change(callback, { target: { value: "fixture-private-callback" } });
  expect(JSON.stringify(localStorage)).not.toContain(
    "fixture-private-callback",
  );
  fireEvent.click(screen.getByRole("button", { name: "Send response" }));
  await screen.findByText("Ready");
  expect(calls.some(({ path }) => path === "/api/setup/apply")).toBe(false);
  await continueStep();
  expect(
    (screen.getByRole("button", { name: "Sandbox" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  await waitFor(() =>
    expect(
      (
        screen.getByRole("button", {
          name: "Save and start",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false),
  );
  fireEvent.click(screen.getByRole("button", { name: "Save and start" }));
  await screen.findByText("First chat");
  expect(
    calls.find(
      ({ path, method }) => path === "/api/threads" && method === "POST",
    )?.body,
  ).toMatchObject({
    defaults: {
      agent_id: "acp-antigravity",
      environment_profile_id: "environment-native",
    },
  });
});

it.each([true])(
  "re-enters setup and returns from Settings Agents=%s without replacing defaults",
  async (settings) => {
    const configured = {
      ...status,
      fresh: false,
      needed: false,
      default_agent: "agent-original",
      default_project: "project-original",
      agents: { "agent-original": "Original agent" },
    };
    override = async (request) => {
      if (new URL(request.url).pathname === "/api/setup")
        return json({
          ...configured,
          agents: {
            ...configured.agents,
            ...(published ? { "agent-primary": "New connection" } : {}),
          },
        });
    };
    if (settings) window.history.replaceState(null, "", "/settings/agents");
    mount(status, false, true);
    const entry = settings ? "Guided setup from Agents" : "Add connection";
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    await user.click(await screen.findByRole("link", { name: entry }));
    await chooseModel();
    await continueStep();
    expect(screen.getByText("Current default: Original agent")).toBeTruthy();
    const toggle = screen.getByRole("switch", { name: "Set as default agent" });
    expect(toggle.getAttribute("aria-checked")).toBe("false");
    expect(screen.queryByText("Project directory (optional)")).toBeNull();
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(toggle);
    await waitFor(() =>
      expect(
        (
          screen.getByRole("button", {
            name: "Save connection",
          }) as HTMLButtonElement
        ).disabled,
      ).toBe(false),
    );
    fireEvent.click(screen.getByRole("button", { name: "Save connection" }));
    await screen.findByRole("link", { name: entry });
    expect(
      calls.find(({ path }) => path === "/api/setup/apply")?.body,
    ).toMatchObject({
      selection: { set_as_default: false, configure_workspace: false },
    });
    expect(calls.some(({ path }) => path === "/api/threads")).toBe(false);
  },
);

it("preserves Sandbox when switching an ACP default choice back to a native engine", async () => {
  override = async (request) => {
    const path = new URL(request.url).pathname;
    if (path === "/api/acp-agents/presets") return json(detectedAcp);
    if (path === "/api/acp-agents/preset-auth")
      return json({ state: "auth_required" });
  };
  mount({
    ...status,
    fresh: false,
    default_agent: "agent-original",
    environment_profile: "environment-sandbox",
  });
  await selectTrack("Subscription");
  await openAcpChooser();
  fireEvent.click(
    await screen.findByRole("button", { name: /Antigravity.*Installed/ }),
  );
  fireEvent.click(
    await screen.findByRole("button", { name: "Continue without signing in" }),
  );
  expect(
    screen.queryByRole("switch", {
      name: "Recommended model tools & built-in subagents",
    }),
  ).toBeNull();
  fireEvent.click(screen.getByRole("switch", { name: "Set as default agent" }));
  fireEvent.click(screen.getByRole("button", { name: "Back" }));
  fireEvent.click(screen.getByRole("button", { name: /Codex subscription/ }));
  expect(
    screen.queryByRole("button", { name: "Continue without signing in" }),
  ).toBeNull();
  await continueStep();
  await waitFor(() =>
    expect(
      calls.findLast(({ path }) => path === "/api/setup/preview")?.body,
    ).toMatchObject({
      set_as_default: true,
      configure_workspace: false,
      environment_profile: "environment-sandbox",
    }),
  );
  expect(screen.queryByRole("button", { name: "Full Control" })).toBeNull();
  fireEvent.click(screen.getByRole("switch", { name: "Set as default agent" }));
  expect(
    screen.getByRole("switch", { name: "Recommended model tools" }),
  ).toBeTruthy();
});

it("asks for an explicit first check of a custom ACP executable", async () => {
  override = async (request) => {
    if (new URL(request.url).pathname === "/api/acp-agents/preset-auth")
      return json({ state: "ready" });
  };
  mount();
  await selectTrack("Subscription");
  fireEvent.click(await openAcpChooser());
  fireEvent.change(screen.getByLabelText("Executable"), {
    target: { value: "fixture-acp" },
  });
  await screen.findByText("Check the executable before continuing.");
  expect(calls.some(({ path }) => path.endsWith("preset-auth"))).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Check connection" }));
  await screen.findByText("Ready");
});
