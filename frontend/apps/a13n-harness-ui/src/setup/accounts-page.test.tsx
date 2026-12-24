// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import userEvent from "@testing-library/user-event";
import { AccountsPage } from "./accounts";
import { createTransport } from "../transport/client";
import { TransportContext } from "../transport/context";

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  for (const client of clients.splice(0)) client.clear();
  vi.unstubAllGlobals();
});
const connections = [
  {
    provider: "codex",
    managed_accounts: true,
    supports_groups: true,
    supports_usage: true,
    supports_allow_credits: true,
    supports_reset_vouchers: true,
    label: "Codex",
    login_methods: ["device"],
  },
  {
    provider: "grok",
    managed_accounts: true,
    supports_groups: true,
    supports_usage: true,
    label: "Grok",
    login_methods: ["device"],
  },
  {
    provider: "copilot",
    label: "GitHub Copilot",
    login_methods: ["device"],
    source_selection: true,
  },
  {
    provider: "chatgpt",
    label: "ChatGPT",
    login_methods: ["browser", "manual_callback"],
    source_selection: true,
  },
];
function mount(
  connected = false,
  pending: "copilot" | "chatgpt" | false = false,
  catalog?: () => Promise<Response>,
) {
  let active: Record<string, unknown> = pending
    ? {
        session_id: "login-test",
        provider: pending,
        state: "waiting",
        method: pending === "copilot" ? "device" : "browser",
        user_code: pending === "copilot" ? "1234" : null,
      }
    : { session_id: null };
  const writes: { path: string; body: any }[] = [];
  const json = (value: unknown) =>
    new Response(JSON.stringify(value), {
      headers: { "Content-Type": "application/json" },
    });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (request.method === "POST") {
        const body = await request.json();
        writes.push({ path, body });
        active = {
          session_id: "login-test",
          provider: body.provider,
          state: "waiting",
          method: body.method,
          verification_url: "https://login.example.com/verify",
          user_code: body.method === "device" ? "1234" : null,
        };
        return json(active);
      }
      if (path === "/api/subscriptions")
        return (
          catalog?.() ??
          json({
            providers: connections,
            accounts: [],
            groups: [],
            adoption: {},
          })
        );
      if (path === "/api/auth/credentials") return json([]);
      if (path === "/api/auth/logins") return json(active);
      if (path === "/api/auth/logins/login-test") return json(active);
      if (path.endsWith("/sources")) return json([]);
      if (path.startsWith("/api/auth/accounts/"))
        return json({
          availability:
            connected && path.endsWith("/chatgpt") ? "available" : "missing",
          usable: connected && path.endsWith("/chatgpt"),
          required_action: connected ? null : "login",
          account_id:
            connected && path.endsWith("/chatgpt") ? "chatgpt-work" : null,
        });
      throw new Error(`Unexpected request: ${path}`);
    }),
  );
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(queries);
  render(
    <QueryClientProvider client={queries}>
      <TransportContext value={createTransport("", () => {})}>
        <MemoryRouter>
          <AccountsPage />
        </MemoryRouter>
      </TransportContext>
    </QueryClientProvider>,
  );
  return {
    writes,
    queries,
    completeLogin: async () => {
      connected = true;
      active = { session_id: null };
      await queries.invalidateQueries({ queryKey: ["active-login"] });
    },
  };
}

it("connects copilot through the common Add account flow", async () => {
  const { writes } = mount();
  await screen.findByText(
    "No accounts connected. Add an account to get started.",
  );
  expect(screen.queryByRole("button", { name: "Connect account" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Add account" }));
  const user = userEvent.setup();
  await user.click(screen.getByRole("combobox", { name: "Provider" }));
  const label = connections.find((item) => item.provider === "copilot")!.label;
  await user.click(await screen.findByRole("option", { name: label }));
  expect(screen.queryByLabelText("Account name")).toBeNull();
  expect(screen.queryByRole("button", { name: "Continue" })).toBeNull();
  await screen.findByText("Account source");

  fireEvent.click(
    await screen.findByRole("button", { name: "Connect account" }),
  );
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0]).toEqual({
    path: "/api/auth/logins",
    body: {
      provider: "copilot",
      method: "device",
      allow_account_switch: false,
    },
  });
});

it("resumes an in-progress login after returning to Accounts", async () => {
  const { writes } = mount(false, "copilot");
  fireEvent.click(
    await screen.findByRole("button", { name: "Continue sign-in" }),
  );
  await screen.findByText("1234");
  expect(writes).toHaveLength(0);
});

it("updates the account list when login completes after closing its dialog", async () => {
  const { completeLogin } = mount(false, "chatgpt");
  fireEvent.click(
    await screen.findByRole("button", { name: "Continue sign-in" }),
  );
  await screen.findByRole("button", { name: "Cancel login" });
  fireEvent.click(screen.getByRole("button", { name: "Done" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await completeLogin();
  await screen.findByText("chatgpt-work");
  expect(screen.queryByRole("button", { name: "Continue sign-in" })).toBeNull();
});

it("keeps subscriptions independent from model choices through loading, retry and a failed refetch", async () => {
  let resolve!: (response: Response) => void;
  const first = new Promise<Response>((done) => {
    resolve = done;
  });
  const catalog = vi
    .fn()
    .mockReturnValueOnce(first)
    .mockResolvedValueOnce(
      Response.json({
        providers: connections,
        accounts: [],
        groups: [],
        adoption: {},
      }),
    )
    .mockResolvedValueOnce(
      Response.json({ detail: "offline" }, { status: 503 }),
    );
  const { queries } = mount(false, false, catalog);
  expect(screen.getByText("Loading accounts…")).toBeTruthy();
  expect(
    (screen.getByRole("button", { name: "Add account" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  await act(async () =>
    resolve(Response.json({ detail: "offline" }, { status: 503 })),
  );
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  await screen.findByText(
    "No accounts connected. Add an account to get started.",
  );
  await act(async () => {
    await queries.invalidateQueries({ queryKey: ["subscriptions"] });
  });
  await screen.findByRole("button", { name: "Retry" });
  expect(
    screen.queryByText("No accounts connected. Add an account to get started."),
  ).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Add account" }));
  expect(
    screen.getByRole("combobox", { name: "Provider" }).textContent,
  ).toContain("Codex");
  expect(
    vi
      .mocked(fetch)
      .mock.calls.some(([request]) =>
        String((request as Request).url).endsWith("/api/models/choices"),
      ),
  ).toBe(false);
});

it.each([{ providers: [] }, { providers: connections.slice(1) }])(
  "keeps local management without mislabelling incomplete built-in metadata: %#",
  async ({ providers }) => {
    mount(false, false, async () =>
      Response.json({
        providers,
        accounts: [
          {
            account: {
              id: "acct-codex-default",
              name: "Studio",
              provider: "codex",
              enabled: true,
            },
            authentication: { availability: "available", usable: true },
            usage: {},
          },
        ],
        groups: [],
        adoption: {},
      }),
    );
    await screen.findByText("Provider details unavailable");
    expect(screen.queryByText("Provider not installed")).toBeNull();
    expect(screen.queryByText(/No accounts connected/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Manage account" }));
    await screen.findByRole("menuitem", { name: "Rename" });
  },
);
