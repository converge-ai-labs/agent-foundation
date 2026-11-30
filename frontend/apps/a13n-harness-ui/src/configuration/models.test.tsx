// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { parse } from "yaml";
import { ModelsPage } from "./models";
import { readAutoPromptCache } from "./prompt-cache";
import { DraftContext, type SourceDraft } from "./drafts";

const mocks = vi.hoisted(() => ({
  path: "a13n-harness-ui.yaml",
  content: "",
  get: vi.fn(async () => ({
    data: {
      content: mocks.content,
      resource_kind: "root",
      resource_ids: [],
      content_available: true,
      writable: true,
      source_digest: "saved",
    },
  })),
  put: vi.fn(async (_path: string, input: { body: { content: string } }) => {
    mocks.content = input.body.content;
    return { data: { source_digest: "saved" } };
  }),
}));

vi.mock("../transport/context", () => ({
  useTransport: () => ({ client: { GET: mocks.get, PUT: mocks.put } }),
  useSources: () => ({
    data: {
      sources: [
        {
          resource_kind: "root",
          relative_path: mocks.path,
          content_available: true,
          writable: true,
        },
      ],
    },
  }),
  useSelectors: () => ({ data: { models: [] } }),
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function mount(content: string, drafts = new Map<string, SourceDraft>()) {
  mocks.content = content;
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient()}>
        <DraftContext.Provider value={drafts}>
          <ModelsPage />
        </DraftContext.Provider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

it.each([
  [undefined, true],
  [true, true],
  [false, false],
  ["all", true],
  ["off", false],
  ["1h", "1h"],
])("normalizes root caching shorthand %s as %s", (value, expected) => {
  expect(readAutoPromptCache(value)).toEqual({
    default: expected,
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

it("saves independent retention and compacts off and default policies without touching other settings", async () => {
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

it.each(["no", "OFF"])(
  "preserves the YAML-authored off default %s while editing a provider",
  async (off) => {
    const user = userEvent.setup();
    mount(`auto_prompt_cache:\n  default: ${off}\n  anthropic: 5m\n`);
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
  },
);

it("does not overwrite a dirty global settings draft", async () => {
  const user = userEvent.setup();
  const saved = "auto_prompt_cache: all\n";
  const drafts = new Map([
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
  await user.click(select);
  await user.click(await screen.findByRole("option", { name: "Off" }));
  expect(
    await screen.findByText(
      "Save or discard your global settings changes first.",
    ),
  ).toBeTruthy();
  expect(mocks.put).not.toHaveBeenCalled();
  expect(drafts.get(mocks.path)?.content).toContain("auto_chat_title: false");
});
