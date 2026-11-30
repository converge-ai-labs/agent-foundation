// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { parse, parseDocument } from "yaml";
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
  [undefined, "all"],
  [true, "all"],
  [false, "off"],
  ["all", "all"],
  ["anthropic", "anthropic"],
  ["off", "off"],
])("renders authored caching mode %s as %s", (value, expected) => {
  expect(readAutoPromptCache(value)).toBe(expected);
});

it("reads boolean YAML and saves canonical cache modes without rewriting other fields", async () => {
  const user = userEvent.setup();
  mount(
    "# Keep root comment\nauto_prompt_cache: false\nauto_chat_title: false\n",
  );
  const select = await screen.findByRole("combobox", {
    name: "Automatic prompt caching",
  });
  await waitFor(() => expect(select.textContent).toBe("Off"));
  await user.click(select);
  await user.click(
    await screen.findByRole("option", { name: "Anthropic routes only" }),
  );
  await waitFor(() => expect(select.textContent).toBe("Anthropic routes only"));
  expect(parse(mocks.content)).toEqual({
    auto_prompt_cache: "anthropic",
    auto_chat_title: false,
  });
  expect(mocks.content).toContain("# Keep root comment");
  await user.click(select);
  await user.click(await screen.findByRole("option", { name: "Off" }));
  await waitFor(() => expect(select.textContent).toBe("Off"));
  expect(
    parseDocument(mocks.content, { version: "1.1" }).get("auto_prompt_cache"),
  ).toBe("off");
  await user.click(select);
  await user.click(
    await screen.findByRole("option", {
      name: "All supported models (default)",
    }),
  );
  await waitFor(() =>
    expect(select.textContent).toBe("All supported models (default)"),
  );
  expect(parse(mocks.content)).toEqual({ auto_chat_title: false });
});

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
    name: "Automatic prompt caching",
  });
  await waitFor(() =>
    expect(select.textContent).toBe("All supported models (default)"),
  );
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
