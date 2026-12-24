// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { parse, stringify } from "yaml";
import { DraftContext, DraftStore } from "../configuration/drafts";
import { MemoryRouter } from "react-router";
import { SubscriptionAccounts, AccountGroups } from "./subscriptions";
import { quotaTime } from "./subscription-usage";
import { createTransport, type Schema } from "../transport/client";
import { TransportContext } from "../transport/context";

const account = {
  id: "acct-work",
  name: "Work",
  provider: "codex",
  enabled: true,
};
const group = {
  schema_version: "1",
  kind: "subscription_group",
  id: "group-work",
  name: "Work group",
  provider: "codex",
  strategy: "ordered",
  allow_credits: false,
  accounts: [{ account: account.id, weight: 1 }],
};
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
const voucherCredits: Schema<"ResetCredit">[] = [
  { id: "undated", status: "available", reset_type: "codex_rate_limits" },
  {
    id: "later",
    status: "available",
    reset_type: "codex_rate_limits",
    title: "Later reset",
    expires_at: "2099-02-02T00:00:00Z",
  },
  {
    id: "voucher-one",
    status: "available",
    reset_type: "codex_rate_limits",
    title: "Weekly reset",
    description:
      "Thanks for using Codex! You've been granted one free rate limit reset.",
    expires_at: "2099-02-01T00:00:00Z",
  },
];
function mount({
  credits = voucherCredits,
  failResetOnce = false,
  resetGate = Promise.resolve(),
  groupConflict = false,
  missingPlugin = false,
  completeNewLogin = false,
  modelReferences = false,
  drafts = new DraftStore(),
  groups = false,
  usable = true,
  enabled = true,
  supportsUsage = true,
  requiredAction = "none" as Schema<"AccountProjection">["required_action"],
  snapshot = { usage: null } as Schema<"UsageSnapshot">,
  provider = "codex",
} = {}) {
  let savedDigest = "group-document-digest";
  const selectedAccount = { ...account, provider, enabled };
  const writes: { path: string; method: string; body: any }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = decodeURIComponent(new URL(request.url).pathname);
      if (request.method !== "GET") {
        const body = await request.text();
        writes.push({
          path,
          method: request.method,
          body: body ? JSON.parse(body) : null,
        });
        if (path.endsWith("/refresh")) {
          snapshot = {
            ...snapshot,
            observed_at: 3000,
            error: null,
            required_action: null,
          };
        }
        if (path.endsWith("/reset")) await resetGate;
        if (
          path.endsWith("custom-name.yaml") &&
          request.method === "PUT" &&
          groupConflict
        ) {
          savedDigest = "refreshed-digest";
          groupConflict = false;
          return json({ error: { message: "Stale digest" } }, 409);
        }
        if (path.endsWith("/reset") && failResetOnce) {
          failResetOnce = false;
          return new Response(JSON.stringify({ detail: "Outcome unknown" }), {
            status: 503,
            headers: { "Content-Type": "application/json" },
          });
        }
        return json(
          path.endsWith("/reset")
            ? { code: "reset", windows_reset: 1 }
            : path === "/api/subscriptions/accounts"
              ? { ...selectedAccount, id: "acct-new" }
              : {},
        );
      }
      if (path === "/api/subscriptions")
        return json({
          providers: missingPlugin
            ? [
                {
                  provider: "other",
                  managed_accounts: true,
                  label: "Other",
                  login_methods: ["device"],
                },
              ]
            : [
                {
                  provider,
                  managed_accounts: true,
                  supports_groups: true,
                  supports_usage: supportsUsage,
                  supports_allow_credits: provider === "codex",
                  supports_reset_vouchers: provider === "codex",
                  label: provider === "codex" ? "Codex" : "Example Cloud",
                  login_methods: ["device"],
                },
              ],
          accounts: [
            ...(completeNewLogin &&
            writes.some((w) => w.path === "/api/subscriptions/accounts")
              ? [
                  {
                    account: {
                      ...selectedAccount,
                      id: "acct-new",
                      name: "New account",
                    },
                    authentication: { availability: "available", usable: true },
                    usage: {},
                  },
                ]
              : []),
            {
              account: selectedAccount,
              provider_installed: !missingPlugin,
              authentication: {
                availability: "available",
                usable,
                required_action: requiredAction,
              },
              usage: snapshot,
            },
          ],
          groups: [group],
          adoption: {},
        });
      if (path === "/api/selectors") return json({ agents: [], models: [] });
      if (path === "/api/auth/logins") return json(null);
      if (path === "/api/configuration/sources")
        return json({
          sources: [
            ...(modelReferences
              ? [
                  {
                    resource_kind: "model",
                    relative_path: "models/team.yaml",
                    content_available: true,
                  },
                  {
                    resource_kind: "model",
                    relative_path: "models/hidden.yaml",
                    content_available: false,
                  },
                ]
              : []),
            {
              resource_ids: [group.id],
              resource_kind: "subscription_group",
              relative_path: "subscription_groups/custom-name.yaml",
              content_available: true,
              source_digest: "catalog-digest",
              writable: true,
            },
          ],
        });
      if (path.endsWith("models/team.yaml"))
        return json({
          content:
            "name: Team model\nauthentication: {kind: codex_subscription, group: group-work}\n",
        });
      if (path.endsWith("custom-name.yaml"))
        return json({
          content:
            "# team policy\n" +
            stringify({ ...group, name: "Authoritative group" }).replace(
              "weight: 1",
              "weight: 1 # keep member note",
            ),
          content_available: true,
          resource_kind: "subscription_group",
          resource_ids: [group.id],
          relative_path: "subscription_groups/custom-name.yaml",
          source_digest: savedDigest,
          writable: true,
        });
      if (path.endsWith("/reset-vouchers"))
        return json({
          account_id: "upstream-work",
          reset_credits: {
            available_count: credits.length,
            credits,
          },
        });
      throw new Error(`Unexpected request: ${request.method} ${path}`);
    }),
  );
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <TransportContext value={createTransport("", () => {})}>
        <DraftContext value={drafts}>
          <MemoryRouter
            initialEntries={[
              groups ? "/settings/accounts?tab=groups" : "/settings/accounts",
            ]}
          >
            {groups ? (
              <AccountGroups />
            ) : (
              <SubscriptionAccounts
                renderConnection={(connection, id) =>
                  id ? (
                    <p>Login target: {id}</p>
                  ) : (
                    <p>Connect: {connection.provider}</p>
                  )
                }
              />
            )}
          </MemoryRouter>
        </DraftContext>
      </TransportContext>
    </QueryClientProvider>,
  );
  return writes;
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("offers sign-in without empty usage details and performs no automatic writes", async () => {
  const writes = mount({ usable: false });
  fireEvent.click(await screen.findByRole("button", { name: "Sign in" }));
  expect(await screen.findByText("Login target: acct-work")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Usage for Work" })).toBeNull();
  expect(writes).toEqual([]);
});

const lastUsage: Schema<"UsageSnapshot"> = {
  observed_at: 1000,
  checked_at: 2000,
  error: "Last usage refresh failed",
  usage: {
    account_id: "upstream-work",
    plan_type: "pro",
    rate_limit: {
      allowed: true,
      limit_reached: false,
      primary_window: {
        used_percent: 86,
        limit_window_seconds: 604800,
        reset_at: 10000,
      },
    },
  },
};

it("retries only usage and clears the historical label on a successful refresh", async () => {
  const writes = mount({ snapshot: lastUsage });
  expect(await screen.findByText("Usage refresh failed")).toBeTruthy();
  expect(screen.getByText("Connected")).toBeTruthy();
  expect(
    screen.getByText(`Last known · ${quotaTime(1000_000, true)}`),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Usage for Work" }));
  expect(
    screen.getByText(`Refresh failed at ${quotaTime(2000_000)}`),
  ).toBeTruthy();
  expect(screen.getByText(`Last observed ${quotaTime(1000_000)}`)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Retry refresh" }));
  await waitFor(() =>
    expect(screen.queryByText("Usage refresh failed")).toBeNull(),
  );
  expect(screen.queryByText(/Last known/)).toBeNull();
  expect(writes.map(({ method, path }) => [method, path])).toEqual([
    ["POST", "/api/subscriptions/accounts/acct-work/refresh"],
  ]);
});

it("omits unsupported refresh actions and disables voucher mutations for paused accounts", async () => {
  const writes = mount({
    enabled: false,
    supportsUsage: false,
    snapshot: lastUsage,
  });
  fireEvent.click(
    await screen.findByRole("button", { name: "Manage account" }),
  );
  expect(
    (
      await screen.findByRole("menuitem", { name: "Reset voucher…" })
    ).getAttribute("aria-disabled"),
  ).toBe("true");
  expect(screen.queryByRole("menuitem", { name: "Refresh usage" })).toBeNull();
  expect(writes).toEqual([]);
});

it("refreshes the selected account and opens login for the newly created native identity", async () => {
  const writes = mount();
  const refresh = await screen.findByRole("button", { name: "Refresh" });
  fireEvent.click(
    await screen.findByRole("button", { name: "Usage for Work" }),
  );
  expect(screen.getByRole("button", { name: "Refresh" })).toBe(refresh);
  fireEvent.click(refresh);
  await waitFor(() =>
    expect(writes[0]?.path).toBe(
      "/api/subscriptions/accounts/acct-work/refresh",
    ),
  );
  fireEvent.click(screen.getByRole("button", { name: "Add account" }));
  expect(screen.getByDisplayValue("Codex 2")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Account name"), {
    target: { value: "Work" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Continue" }));
  await screen.findByText("Login target: acct-new");
  expect(writes[1]?.body).toEqual({ provider: "codex", name: "Work" });
});

it("saves a group to its owning source path with credits still opt-in", async () => {
  const writes = mount({ groups: true });
  fireEvent.click(await screen.findByRole("button", { name: "Manage group" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  const name = await screen.findByLabelText<HTMLInputElement>("Group name");
  expect(name.value).toBe("Authoritative group");
  fireEvent.change(name, { target: { value: "Team" } });
  await waitFor(() =>
    expect(
      (screen.getByRole("button", { name: "Save" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false),
  );
  fireEvent.keyDown(name, { key: "s", ctrlKey: true });
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0].path).toBe(
    "/api/configuration/sources/subscription_groups/custom-name.yaml",
  );
  expect(writes[0].body.expected_source_digest).toBe("group-document-digest");
  expect(writes[0].body.content).toContain("# team policy");
  expect(writes[0].body.content).toContain("# keep member note");
  expect(parse(writes[0].body.content)).toMatchObject({
    name: "Team",
    allow_credits: false,
    accounts: group.accounts,
  });
});

it("keeps the group edit and its reviewed digest when another writer saves first", async () => {
  const writes = mount({ groups: true, groupConflict: true });
  fireEvent.click(await screen.findByRole("button", { name: "Manage group" }));
  const name = await screen.findByLabelText<HTMLInputElement>("Group name");
  fireEvent.change(name, { target: { value: "My group" } });
  const save = screen.getByRole("button", { name: "Save" });
  fireEvent.click(save);
  await screen.findByText(/This file changed elsewhere/);
  expect(name.value).toBe("My group");
  expect(writes).toHaveLength(1);
  expect(writes[0].body.expected_source_digest).toBe("group-document-digest");
  const overwrite = screen.getByRole("button", {
    name: "Overwrite",
  }) as HTMLButtonElement;
  await waitFor(() => expect(overwrite.disabled).toBe(false));
  fireEvent.click(overwrite);
  await waitFor(() =>
    expect(writes[1]?.body.expected_source_digest).toBe("refreshed-digest"),
  );
});

it("can cancel group deletion and deletes only the reviewed source after confirmation", async () => {
  const writes = mount({ groups: true, modelReferences: true });
  fireEvent.click(await screen.findByRole("button", { name: "Manage group" }));
  const openDelete = async () => {
    fireEvent.click(
      await screen.findByRole("button", { name: "More configuration actions" }),
    );
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete" }));
  };
  await openDelete();
  const dialog = await screen.findByRole("dialog", {
    name: "Delete group?",
  });
  await within(dialog).findByRole("link", { name: "Team model" });
  expect(
    within(dialog).getByText("Some model references could not be verified."),
  ).toBeTruthy();
  expect(writes).toEqual([]);
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(writes).toEqual([]);
  await openDelete();
  fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0]).toEqual({
    path: "/api/configuration/sources/subscription_groups/custom-name.yaml",
    method: "DELETE",
    body: null,
  });
});

it("lists vouchers by expiry and requires confirmation after choosing Use", async () => {
  const writes = mount();
  fireEvent.click(
    await screen.findByRole("button", { name: "Manage account" }),
  );
  fireEvent.click(
    await screen.findByRole("menuitem", { name: "Reset voucher…" }),
  );
  const list = await screen.findByRole("list", {
    name: "Available reset vouchers",
  });
  const rows = within(list).getAllByRole("listitem");
  expect(rows.map((row) => row.querySelector("strong")?.textContent)).toEqual([
    "Weekly reset",
    "Later reset",
    "Reset voucher",
  ]);
  expect(
    within(rows[0]).getByText(voucherCredits[2].description!),
  ).toBeTruthy();
  fireEvent.click(within(rows[0]).getByRole("button", { name: "Use" }));
  expect(screen.getByText(/Account: Work - upstream-work/)).toBeTruthy();
  expect(writes).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(writes).toHaveLength(0);
  fireEvent.click(screen.getAllByRole("button", { name: "Use" })[0]);
  fireEvent.click(screen.getByRole("button", { name: "Use voucher" }));
  await screen.findByText(/1 windows reset/);
  expect(writes).toHaveLength(1);
  expect(writes[0]).toMatchObject({
    path: "/api/subscriptions/accounts/acct-work/reset",
    body: { account_id: "upstream-work", credit_id: "voucher-one" },
  });
  expect(writes[0].body.redeem_request_id).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Use" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Use voucher" })).toBeNull();
});

it("blocks dismissal in flight and retries the same redemption after closing an unknown result", async () => {
  let resolve!: () => void;
  const resetGate = new Promise<void>((done) => {
    resolve = done;
  });
  const writes = mount({ failResetOnce: true, resetGate });
  const open = async () => {
    fireEvent.click(
      await screen.findByRole("button", { name: "Manage account" }),
    );
    fireEvent.click(
      await screen.findByRole("menuitem", { name: "Reset voucher…" }),
    );
  };
  await open();
  fireEvent.click((await screen.findAllByRole("button", { name: "Use" }))[0]);
  fireEvent.click(screen.getByRole("button", { name: "Use voucher" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  const dialog = screen.getByRole("dialog");
  fireEvent.keyDown(dialog, { key: "Escape" });
  fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));
  expect(screen.getByRole("dialog")).toBe(dialog);
  expect(
    within(dialog).getByRole<HTMLButtonElement>("button", { name: "Cancel" })
      .disabled,
  ).toBe(true);
  await act(async () => resolve());
  await screen.findByRole("button", { name: "Retry use voucher" });
  fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await open();
  fireEvent.click(
    await screen.findByRole("button", { name: "Retry use voucher" }),
  );
  await screen.findByText(/1 windows reset/);
  expect(writes).toHaveLength(2);
  expect(writes[1]).toEqual(writes[0]);
});

it("uses managed metadata to create a plugin account and open its login", async () => {
  const writes = mount({ provider: "example-cloud" });
  await screen.findByRole("region", { name: "Example Cloud accounts" });
  fireEvent.click(screen.getByRole("button", { name: "Add account" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Account name" }), {
    target: { value: "Inference" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Continue" }));
  await screen.findByText("Login target: acct-new");
  expect(writes).toContainEqual({
    path: "/api/subscriptions/accounts",
    method: "POST",
    body: { provider: "example-cloud", name: "Inference" },
  });
});

it("keeps local management and logout for an orphaned plugin", async () => {
  const writes = mount({ provider: "example-cloud", missingPlugin: true });
  await screen.findByText("Provider not installed");
  fireEvent.click(screen.getByRole("button", { name: "Manage account" }));
  expect(
    (await screen.findByRole("menuitem", { name: "Rename" })).getAttribute(
      "aria-disabled",
    ),
  ).not.toBe("true");
  expect(screen.queryByRole("menuitem", { name: "Reconnect…" })).toBeNull();
  fireEvent.click(screen.getByRole("menuitem", { name: "Log out…" }));
  expect(writes).toEqual([]);
  fireEvent.click(await screen.findByRole("button", { name: "Log out" }));
  await waitFor(() =>
    expect(writes[0]?.path).toBe(
      "/api/subscriptions/accounts/acct-work/logout",
    ),
  );
});

it.each(["Add to group", "Retry", "Create new group", "Skip for now"])(
  "offers %s after sign-in, saving membership only on explicit request",
  async (action) => {
    const drafts = new DraftStore();
    const writes = mount({
      drafts,
      completeNewLogin: true,
      groupConflict: action === "Retry",
    });
    await screen.findByText("Work");
    fireEvent.click(screen.getByRole("button", { name: "Add account" }));
    fireEvent.change(screen.getByLabelText("Account name"), {
      target: { value: "New account" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    const prompt = await screen.findByRole("dialog", {
      name: "Add New account to a group",
    });
    const button = within(prompt).getByRole("button", {
      name: action === "Retry" ? "Add to group" : action,
    }) as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(false));
    fireEvent.click(button);
    if (action === "Retry") {
      await within(prompt).findByText(/The group changed/);
      expect(
        within(prompt).getByRole("link", { name: "Manage group" }),
      ).toBeTruthy();
      fireEvent.click(within(prompt).getByRole("button", { name: "Retry" }));
    }
    if (action === "Add to group" || action === "Retry") {
      await screen.findByText("Added New account to Work group.");
      expect(drafts.size).toBe(0);
      expect(writes.length).toBe(action === "Retry" ? 3 : 2);
      const write = writes.at(-1)!;
      expect(write.method).toBe("PUT");
      expect(write.body.expected_source_digest).toBe(
        action === "Retry" ? "refreshed-digest" : "group-document-digest",
      );
      expect(write.body.content).toContain("# keep member note");
      expect(parse(write.body.content)).toMatchObject({
        allow_credits: false,
        accounts: [...group.accounts, { account: "acct-new", weight: 1 }],
      });
    } else {
      expect(writes).toHaveLength(1);
      if (action === "Skip for now") expect(drafts.size).toBe(0);
      else {
        const [draft] = drafts.values();
        expect(parse(draft.content)).toMatchObject({
          provider: "codex",
          allow_credits: false,
          accounts: [{ account: "acct-new", weight: 1 }],
        });
      }
    }
  },
);

it("leaves a changed group only after confirming discard, keeping the secondary YAML route", async () => {
  const writes = mount({ groups: true });
  fireEvent.click(await screen.findByRole("button", { name: "Manage group" }));
  const input = await screen.findByLabelText<HTMLInputElement>("Group name");
  expect(
    screen.getByRole("link", { name: "Edit YAML" }).getAttribute("href"),
  ).toBe(
    "/settings/source?path=subscription_groups%2Fcustom-name.yaml&view=yaml",
  );
  fireEvent.change(input, { target: { value: "Draft only" } });
  fireEvent.click(screen.getByRole("link", { name: "Account groups" }));
  fireEvent.click(await screen.findByRole("button", { name: "Keep editing" }));
  expect(input.value).toBe("Draft only");
  fireEvent.click(screen.getByRole("link", { name: "Account groups" }));
  const dialog = await screen.findByRole("dialog", {
    name: "Discard this local draft?",
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "Discard" }));
  await screen.findByRole("button", { name: "Manage group" });
  expect(writes).toEqual([]);
});
