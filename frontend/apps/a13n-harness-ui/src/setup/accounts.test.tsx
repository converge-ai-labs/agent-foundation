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
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { i18n } from "../i18n";
import { ProviderAccount } from "./accounts";
import { createTransport, type Schema } from "../transport/client";
import { TransportContext } from "../transport/context";

const verificationUrl = "https://login.example.com/device";
let login: Schema<"LoginStatus">;
let writeText: ReturnType<typeof vi.fn>;
const json = (body: unknown) =>
  new Response(JSON.stringify(body), {
    headers: { "Content-Type": "application/json" },
  });
function mount(
  connection: Schema<"AccountConnection"> = {
    provider: "codex",
    managed_accounts: true,
    supports_groups: true,
    supports_usage: true,
    supports_allow_credits: true,
    supports_reset_vouchers: true,
    label: "Codex",
    login_methods: ["device", "browser"],
  },
) {
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queries}>
      <TransportContext value={createTransport("", () => {})}>
        <ProviderAccount connection={connection} inline />
      </TransportContext>
    </QueryClientProvider>,
  );
}
beforeEach(() => {
  login = {
    session_id: "login-test",
    provider: "codex",
    account_id: "acct-codex-default",
    method: "device",
    state: "waiting",
    verification_url: verificationUrl,
    user_code: "ABCD-1234",
  };
  writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (
        path.startsWith("/api/auth/accounts/") ||
        path.startsWith("/api/subscriptions/accounts/")
      )
        return json({ usable: false, required_action: "login" });
      if (path === "/api/auth/logins" || path === "/api/auth/logins/login-test")
        return json(login);
      throw new Error(`Unexpected request: ${path}`);
    }),
  );
});
afterEach(async () => {
  cleanup();
  await i18n.changeLanguage("en");
  vi.unstubAllGlobals();
});

it("makes reauthentication primary and hides the stale credential expiry", async () => {
  const requests: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const { pathname } = new URL(request.url);
      if (pathname.startsWith("/api/subscriptions/accounts/"))
        return json({
          availability: "available",
          usable: false,
          required_action: "reauthenticate",
          account_id: "native-id",
          source: "file",
          expiry: "valid",
          expires_at: "2099-01-01T00:00:00Z",
          message:
            "This login was imported from the CLI and its shared refresh grant was rejected. Sign in here to create an independent Harness UI session without affecting the CLI.",
        });
      if (request.method === "POST") {
        requests.push(pathname);
        return json(login);
      }
      return json(pathname.endsWith("login-test") ? login : null);
    }),
  );
  mount();
  expect(await screen.findByText("Reauthentication required")).toBeTruthy();
  expect(
    screen.getByText(/create an independent Harness UI session/),
  ).toBeTruthy();
  expect(screen.getByText(/Account: native-id/)).toBeTruthy();
  expect(screen.queryByText(/Session expires|file - valid/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Sign in again" }));
  await waitFor(() => expect(requests).toEqual(["/api/auth/logins"]));
});

it("recovers device login with a visible URL, ordered instructions and a copyable code", async () => {
  mount();
  const link = await screen.findByRole("link", {
    name: /Open provider sign-in/,
  });
  expect(link.getAttribute("href")).toBe(verificationUrl);
  expect(link.getAttribute("target")).toBe("_blank");
  expect(link.getAttribute("rel")).toBe("noopener noreferrer");
  expect(
    screen.getAllByRole("listitem").map((item) => item.textContent),
  ).toEqual([
    expect.stringContaining("Open the verification page"),
    expect.stringContaining("Enter this device code"),
  ]);
  fireEvent.click(screen.getByRole("button", { name: "Copy code" }));
  await screen.findByRole("button", { name: "Copied" });
  expect(writeText).toHaveBeenCalledWith("ABCD-1234");
});

it.each(["rejected", "unavailable"])(
  "leaves the code selectable when clipboard access is %s",
  async (failure) => {
    if (failure === "unavailable") vi.stubGlobal("navigator", {});
    else writeText.mockRejectedValue(new Error("Permission denied"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Copy code" }));
    await screen.findByText(
      "Couldn't copy. Select the code above and copy it manually.",
    );
    expect(screen.getByText("ABCD-1234")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Copied" })).toBeNull();
  },
);

it("shows the browser verification link without inventing a device-code step", async () => {
  login = { ...login, method: "browser", user_code: null };
  mount();
  await screen.findByRole("link", { name: /Open provider sign-in/ });
  expect(screen.getAllByRole("listitem")).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "Copy code" })).toBeNull();
});

it.each(["succeeded", "failed", "cancelled"] as const)(
  "does not offer stale verification actions after login is %s",
  async (state) => {
    login = { ...login, state };
    mount();
    await screen.findByText(`Login: ${state}`);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.queryByRole("button", { name: "Copy code" })).toBeNull();
  },
);

it.each(["javascript:alert(1)", "not a URL"])(
  "does not render an unsafe verification URL: %s",
  async (verification_url) => {
    login = { ...login, verification_url };
    mount();
    await screen.findByText("ABCD-1234");
    expect(screen.queryByRole("link")).toBeNull();
  },
);

it("selects a Copilot source explicitly and confirms shared logout even when expired", async () => {
  let status = {
    provider: "copilot",
    availability: "available",
    source: "file",
    usable: false,
    expiry: "expired",
    required_action: "reauthenticate",
    account_id: "test-user",
    source_id: "copilot_cli_file:/synthetic/config.json",
    shared_with_cli: true,
  };
  const selected = vi.fn();
  const removed = vi.fn();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/auth/logins") return json(null);
      if (path.endsWith("/sources"))
        return json([
          {
            selection: { source: "native", account_id: "other-user" },
            label: "other-user - Host login",
            selected: false,
          },
        ]);
      if (path.endsWith("/selection")) {
        selected(await request.json());
        status = {
          ...status,
          account_id: "other-user",
          source_id: "native:/synthetic/copilot.json",
          shared_with_cli: false,
        };
        return json(status);
      }
      if (request.method === "DELETE") {
        removed();
        return json(true);
      }
      return json(status);
    }),
  );
  mount({
    provider: "copilot",
    label: "GitHub Copilot",
    login_methods: ["device"],
    source_selection: true,
  });
  const logout = await screen.findByRole("button", { name: "Log out account" });
  expect(selected).not.toHaveBeenCalled();
  expect(screen.queryByRole("combobox", { name: "Login method" })).toBeNull();
  fireEvent.click(logout);
  await screen.findByText(/including the official CLI and other servers/);
  expect(removed).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  fireEvent.click(screen.getByText("Account source"));
  fireEvent.click(
    await screen.findByRole("button", { name: "other-user - Host login" }),
  );
  await waitFor(() =>
    expect(selected).toHaveBeenCalledWith({
      source: "native",
      account_id: "other-user",
    }),
  );
  await screen.findByText("Account: other-user - Host account");
});

it.each(["chatgpt", "example-cloud"])(
  "uses %s connection metadata to post a private browser fallback",
  async (provider) => {
    login = {
      ...login,
      provider,
      account_id: `acct-${provider}-default`,
      method: "browser",
      user_code: null,
    };
    const completed = vi.fn();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (request: Request) => {
        const path = new URL(request.url).pathname;
        if (
          path.startsWith("/api/auth/accounts/") ||
          path.startsWith("/api/subscriptions/accounts/")
        )
          return json({ usable: false, required_action: "login" });
        if (path.endsWith("/callback")) {
          completed(await request.json());
          return json(login);
        }
        if (
          path === "/api/auth/logins" ||
          path === "/api/auth/logins/login-test"
        )
          return json(login);
        throw new Error(`Unexpected request: ${path}`);
      }),
    );
    mount({
      provider,
      label: "Provider",
      managed_accounts: provider !== "chatgpt",
      login_methods: ["browser", "manual_callback"],
    });
    expect(
      (await screen.findByRole("combobox", { name: "Login method" }))
        .textContent,
    ).toContain("Browser callback");
    fireEvent.click(
      await screen.findByText("Callback can't reach this server?"),
    );
    const input = screen.getByLabelText("Complete callback URL");
    expect(input.getAttribute("type")).toBe("password");
    fireEvent.change(input, {
      target: { value: "http://127.0.0.1:1456/auth/callback?code=synthetic" },
    });
    expect(fireEvent.keyDown(input, { key: "Enter" })).toBe(false);
    await waitFor(() =>
      expect(completed).toHaveBeenCalledWith({
        callback_url: "http://127.0.0.1:1456/auth/callback?code=synthetic",
      }),
    );
    await waitFor(() => expect(input).toHaveProperty("value", ""));
  },
);

it.each(["browser", "manual_callback"] as const)(
  "localizes real ChatGPT %s guidance and preserves the callback draft when switching language",
  async (method) => {
    login = {
      ...login,
      provider: "chatgpt",
      method,
      user_code: null,
      message:
        method === "browser"
          ? "If the automatic callback cannot reach this Host, paste the complete callback URL from the browser address bar. Never share that URL."
          : "After sign-in, paste the complete callback URL from the browser address bar, even if the loopback page cannot be reached. Never share that URL.",
    };
    await i18n.changeLanguage("zh-CN");
    mount({
      provider: "chatgpt",
      label: "ChatGPT",
      login_methods: ["browser", "manual_callback"],
    });
    const guidance = await screen.findByText(i18n.t(login.message!));
    expect(guidance.textContent).toContain("切勿分享此 URL");
    expect(screen.queryByText(login.message!)).toBeNull();
    const input = screen.getByLabelText(i18n.t("Complete callback URL"));
    fireEvent.change(input, {
      target: { value: "http://127.0.0.1/callback?code=private-test" },
    });
    const requests = vi.mocked(fetch).mock.calls.length;
    await act(() => i18n.changeLanguage("en"));
    await screen.findByText(login.message!);
    expect(input).toHaveProperty(
      "value",
      "http://127.0.0.1/callback?code=private-test",
    );
    expect(vi.mocked(fetch).mock.calls).toHaveLength(requests);
  },
);

it("adds, replaces and clears a Google OAuth client without reading back its secret", async () => {
  const writes: unknown[] = [];
  let client = { source: "deployment", client_id: "fixture-deployment" };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/auth/google-ai-plan/client") {
        if (request.method === "PUT") {
          const body = await request.json();
          writes.push(body);
          client = { source: "stored", client_id: body.client_id };
        } else if (request.method === "DELETE") {
          client = { source: "deployment", client_id: "fixture-deployment" };
        }
        return json(client);
      }
      if (path === "/api/auth/logins") return json(null);
      if (path.startsWith("/api/subscriptions/accounts/"))
        return json({ usable: false, required_action: "login" });
      throw new Error(`Unexpected request: ${path}`);
    }),
  );
  mount({
    provider: "google-ai-plan",
    label: "Google AI Plan",
    managed_accounts: true,
    login_methods: ["manual_callback"],
  });
  fireEvent.click(await screen.findByRole("button", { name: "Add client" }));
  const id = screen.getByLabelText("Client ID") as HTMLInputElement;
  const secret = screen.getByLabelText("Client secret") as HTMLInputElement;
  expect(secret.type).toBe("password");
  fireEvent.change(id, { target: { value: "fixture-stored" } });
  fireEvent.change(secret, { target: { value: "fixture-write-only" } });
  fireEvent.click(screen.getByRole("button", { name: "Save client" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Replace client" }),
  );
  expect(
    (screen.getByLabelText("Client secret") as HTMLInputElement).value,
  ).toBe("");
  expect(writes).toEqual([
    { client_id: "fixture-stored", client_secret: "fixture-write-only" },
  ]);
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  fireEvent.click(screen.getByRole("button", { name: "Clear saved client" }));
  expect(await screen.findByText("Using the deployment client")).toBeTruthy();
});

it("saves Google request identity and extra headers separately from OAuth credentials", async () => {
  const writes: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/auth/google-ai-plan/client")
        return json({ source: "unconfigured" });
      if (path === "/api/auth/google-ai-plan/inference") {
        if (request.method === "PUT") {
          const body = await request.json();
          writes.push(body);
          return json({
            saved: true,
            user_agent: body.user_agent,
            header_names: ["x-request-tag"],
          });
        }
        return json({ saved: false, header_names: [] });
      }
      if (path === "/api/auth/logins") return json(null);
      if (path.startsWith("/api/subscriptions/accounts/"))
        return json({ usable: false, required_action: "login" });
      throw new Error(`Unexpected request: ${path}`);
    }),
  );
  mount({
    provider: "google-ai-plan",
    label: "Google AI Plan",
    managed_accounts: true,
    login_methods: ["manual_callback"],
  });
  fireEvent.click(
    await screen.findByRole("button", { name: "Inference settings" }),
  );
  const ua = (await screen.findByLabelText(
    "Inference User-Agent",
  )) as HTMLInputElement;
  const extra = screen.getByLabelText(
    "Extra inference headers",
  ) as HTMLTextAreaElement;
  fireEvent.change(ua, { target: { value: "my-org-agent/1.0" } });
  fireEvent.change(extra, { target: { value: "[]" } });
  fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
  expect(
    await screen.findByText(
      "Enter a JSON object with header names and string values.",
    ),
  ).toBeTruthy();
  expect(writes).toEqual([]);
  fireEvent.change(extra, {
    target: { value: '{"X-Request-Tag":"fixture-only"}' },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
  expect(
    await screen.findByText("Saved header names: x-request-tag"),
  ).toBeTruthy();
  expect(writes).toEqual([
    {
      user_agent: "my-org-agent/1.0",
      extra_headers: { "X-Request-Tag": "fixture-only" },
    },
  ]);
  expect(extra.value).toBe("");
});
