// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { parse } from "yaml";
import { ModelsPage } from "./models";
import { readAutoPromptCache } from "./prompt-cache";
import { DraftContext, DraftStore, type SourceDraft } from "./drafts";

vi.mock("./editor", () => ({ SourceEditor: () => null }));

const mocks = vi.hoisted(() => ({
  path: "a13n-harness-ui.yaml",
  content: "",
  subscription: false,
  digest: "saved",
  get: vi.fn(async (path: string) => ({
    data:
      path === "/api/subscriptions"
        ? {
            providers: [
              {
                provider: "example-cloud",
                label: "Example Cloud",
                managed_accounts: true,
                supports_groups: true,
              },
            ],
            groups: [
              {
                id: "group-team",
                provider: "example-cloud",
                name: "Team",
                accounts: [{ account: "acct-work" }],
              },
            ],
            accounts: [
              {
                account: {
                  id: "acct-work",
                  provider: "example-cloud",
                  enabled: true,
                },
                authentication: {
                  availability: "available",
                  required_action: "reauthenticate",
                  usable: false,
                },
              },
            ],
          }
        : {
            content: mocks.content,
            resource_kind: "root",
            resource_ids: [],
            content_available: true,
            writable: true,
            source_digest: mocks.digest,
          },
  })),
  put: vi.fn(async (_path: string, input: { body: { content: string } }) => {
    mocks.content = input.body.content;
    return { data: { source_digest: mocks.digest } };
  }),
}));

vi.mock("../transport/context", () => ({
  useTransport: () => ({ client: { GET: mocks.get, PUT: mocks.put } }),
  useSources: () => ({
    data: {
      sources: [
        ...(mocks.subscription
          ? [
              {
                resource_kind: "model",
                resource_ids: ["model-team"],
                relative_path: "models/team.yaml",
                content_available: true,
              },
            ]
          : []),
        {
          resource_kind: "root",
          relative_path: mocks.path,
          content_available: true,
          writable: true,
        },
      ],
    },
  }),
  useSelectors: () => ({
    data: {
      models: mocks.subscription
        ? [
            {
              name: "Cloud",
              model_id: "model-team",
              route: "example-cloud:demo",
            },
          ]
        : [],
      agents: [],
    },
  }),
}));

afterEach(() => {
  cleanup();
  mocks.subscription = false;
  vi.clearAllMocks();
});

function mount(
  content: string,
  drafts: Map<string, SourceDraft> = new DraftStore(),
  entry = "/settings/models?tab=defaults",
) {
  mocks.content = content;
  render(
    <MemoryRouter initialEntries={[entry]}>
      <QueryClientProvider client={new QueryClient()}>
        <DraftContext.Provider value={drafts}>
          <ModelsPage />
        </DraftContext.Provider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

it("recognizes one-hour root caching shorthand", () => {
  expect(readAutoPromptCache("1h")).toEqual({
    default: "1h",
    anthropic: null,
    openai: null,
  });
});

it("normalizes aliases inside an authored policy", () => {
  expect(
    readAutoPromptCache({ default: "off", anthropic: "all", openai: "12h" }),
  ).toEqual({ default: false, anthropic: true, openai: "12h" });
});

async function setCaching(
  user: ReturnType<typeof userEvent.setup>,
  choice: HTMLElement,
  label: string,
) {
  await waitFor(() => expect(choice.hasAttribute("disabled")).toBe(false));
  await user.click(choice);
  await user.click(await screen.findByRole("option", { name: label }));
  await waitFor(() => expect(choice.textContent).toBe(label));
}

it("saves independent retention and compacts off and default policies through the shared root draft", async () => {
  const user = userEvent.setup();
  mount(
    "# Keep root comment\nauto_prompt_cache: false # Keep cache comment\nauto_chat_title: false\n",
  );
  const defaults = await screen.findByRole("combobox", {
    name: "Default for supported models",
  });
  const anthropic = screen.getByRole("combobox", { name: "Anthropic" });
  const openai = screen.getByRole("combobox", { name: "OpenAI" });
  await waitFor(() => expect(defaults.textContent).toBe("Off"));
  expect(anthropic.textContent).toBe("Follow default (Off)");
  expect(openai.textContent).toBe("Follow default (Off)");

  await setCaching(user, anthropic, "5 min");
  await setCaching(user, openai, "12 hours");
  expect(mocks.put).toHaveBeenCalledTimes(2);
  expect(parse(mocks.content)).toEqual({
    auto_prompt_cache: { default: false, anthropic: "5m", openai: "12h" },
    auto_chat_title: false,
  });
  await setCaching(user, defaults, "Provider default");
  expect(parse(mocks.content)).toEqual({
    auto_prompt_cache: { anthropic: "5m", openai: "12h" },
    auto_chat_title: false,
  });
  await setCaching(user, anthropic, "Follow default (5 min)");
  expect(parse(mocks.content).auto_prompt_cache).toEqual({ openai: "12h" });
  await setCaching(user, defaults, "Off");
  await setCaching(user, openai, "Follow default (Off)");
  expect(parse(mocks.content)).toEqual({
    auto_prompt_cache: false,
    auto_chat_title: false,
  });
  await setCaching(user, defaults, "Provider default");
  expect(parse(mocks.content)).toEqual({ auto_chat_title: false });
  expect(mocks.content).toContain("# Keep root comment");
  expect(mocks.content).toContain("# Keep cache comment");
});

it("preserves an authored global retention and comments while editing another slot", async () => {
  const user = userEvent.setup();
  mount(
    "auto_prompt_cache:\n  default: 1h # Keep retention\n  anthropic: 5m # Keep short Anthropic cache\nauto_chat_title: false # Keep title setting\n",
  );
  const defaults = await screen.findByRole("combobox", {
    name: "Default for supported models",
  });
  const openai = screen.getByRole("combobox", { name: "OpenAI" });
  await waitFor(() => expect(defaults.textContent).toBe("1 hour"));
  expect(openai.textContent).toBe("Follow default (30 min)");
  await setCaching(user, openai, "30 min");
  expect(parse(mocks.content).auto_prompt_cache).toEqual({
    default: "1h",
    anthropic: "5m",
    openai: "30m",
  });
  expect(mocks.content).toContain("default: 1h # Keep retention");
  expect(mocks.content).toContain("anthropic: 5m # Keep short Anthropic cache");
  expect(mocks.content).toContain(
    "auto_chat_title: false # Keep title setting",
  );
});

it("preserves the YAML-authored off default no while editing a provider", async () => {
  const user = userEvent.setup();
  mount(`auto_prompt_cache:\n  default: no\n  anthropic: 5m\n`);
  const defaults = await screen.findByRole("combobox", {
    name: "Default for supported models",
  });
  const openai = screen.getByRole("combobox", { name: "OpenAI" });
  await waitFor(() => expect(defaults.textContent).toBe("Off"));
  expect(openai.textContent).toBe("Follow default (Off)");
  await setCaching(user, openai, "12 hours");
  expect(parse(mocks.content).auto_prompt_cache).toEqual({
    default: false,
    anthropic: "5m",
    openai: "12h",
  });
});

it("stages caching edits into an existing dirty root draft and summarizes both sections", async () => {
  const user = userEvent.setup();
  const saved = "auto_prompt_cache: all\n";
  const drafts = new DraftStore([
    [
      mocks.path,
      {
        base: saved,
        content: saved + "auto_chat_title: false\n",
        digest: "saved",
        replacement: false,
      },
    ],
  ]);
  mount(saved, drafts);
  const select = await screen.findByRole("combobox", {
    name: "Default for supported models",
  });
  await waitFor(() => expect(select.textContent).toBe("Provider default"));
  await setCaching(user, select, "Off");
  expect(mocks.put).not.toHaveBeenCalled();
  expect(drafts.get(mocks.path)?.content).toContain("auto_chat_title: false");
  expect(drafts.get(mocks.path)?.content).toContain("auto_prompt_cache: false");
  expect(
    screen.getByText(
      /Unsaved: .*Caching & media.*Chats|Unsaved: .*Chats.*Caching & media/,
    ),
  ).toBeTruthy();
});

it.each([
  ["group-team", "Team · Reauthentication required", "?account=acct-work"],
  ["group-missing", "Group missing", "?tab=groups"],
])(
  "links a plugin model to its subscription status: %s",
  async (group, label, suffix) => {
    mocks.subscription = true;
    mount(
      `kind: model\nauthentication: {kind: plugin_subscription, provider: example-cloud, group: ${group}}`,
      new DraftStore(),
      "/settings/models",
    );
    const link = await screen.findByRole("link", {
      name: `Example Cloud · ${label}`,
    });
    expect(link.getAttribute("href")).toBe(`/settings/accounts${suffix}`);
  },
);
