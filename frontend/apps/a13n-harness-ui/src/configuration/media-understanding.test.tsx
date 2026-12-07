// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { parse } from "yaml";
import { ModelsPage } from "./models";
import { i18n } from "../i18n";
import { DraftContext, DraftStore, type SourceDraft } from "./drafts";

vi.mock("./editor", () => ({ SourceEditor: () => null }));
const state = vi.hoisted(() => ({
  content: "",
  selection: {} as Record<string, string>,
  put: vi.fn(),
  digest: "one",
}));
vi.mock("../transport/context", () => ({
  useSources: () => ({
    data: {
      sources: [
        {
          resource_kind: "root",
          relative_path: "custom.yaml",
          writable: true,
          resource_ids: [],
        },
        {
          resource_kind: "model",
          relative_path: "models/vision.yaml",
          writable: true,
          content_available: true,
          resource_ids: ["model-vision"],
        },
      ],
    },
  }),
  useSelectors: () => ({
    data: {
      agents: [],
      media_understanding: state.selection,
      media_understanding_environment: ["video"],
      models: [
        {
          model_id: "model-vision",
          name: "Vision",
          route: "test:vision",
          media_capabilities: ["image", "document"],
        },
        {
          model_id: "model-text",
          name: "Text",
          route: "test:text",
          media_capabilities: [],
        },
      ],
    },
  }),
  useTransport: () => ({
    client: {
      GET: async () => ({
        data: {
          content: state.content,
          writable: true,
          content_available: true,
          source_digest: state.digest,
          resource_kind: "root",
        },
      }),
      PUT: async (...args: unknown[]) => state.put(...args),
    },
  }),
}));
afterEach(async () => {
  cleanup();
  await i18n.changeLanguage("en");
  vi.clearAllMocks();
});
function setup(dirty = false, entry = "/settings/models?tab=defaults") {
  state.content = 'schema_version: "1"\nmax_goal_iterations: 17\n';
  state.selection = {};
  state.digest = "one";
  state.put.mockImplementation(async (_url, { body }) => {
    state.content = body.content;
    state.selection = parse(state.content).media_understanding ?? {};
    state.digest = "two";
    return { data: { source_digest: state.digest } };
  });
  const drafts = new DraftStore();
  if (dirty)
    drafts.set("custom.yaml", {
      content: state.content + "display: {theme: dark}\n",
      base: state.content,
      digest: "one",
      replacement: false,
    });
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <DraftContext value={drafts}>
        <MemoryRouter initialEntries={[entry]}>
          <ModelsPage />
        </MemoryRouter>
      </DraftContext>
    </QueryClientProvider>,
  );
  return { user: userEvent.setup(), drafts };
}

it("selects compatible defaults including document, preserves root fields, saves and clears", async () => {
  const { user } = setup();
  const image = await screen.findByRole("combobox", {
    name: "Image understanding",
  });
  const doc = screen.getByRole("combobox", { name: "Document understanding" });
  expect(
    screen.getByRole("combobox", { name: "Video understanding" }).textContent,
  ).toContain("Environment");
  expect(
    screen.getByRole("combobox", { name: "Audio understanding" }).textContent,
  ).toContain("Not configured");
  expect(doc.textContent).toContain("Not configured");
  await user.click(image);
  expect(screen.queryByRole("option", { name: "Text" })).toBeNull();
  await user.click(await screen.findByRole("option", { name: "Vision" }));
  await user.click(doc);
  await user.click(await screen.findByRole("option", { name: "Vision" }));
  expect(state.put).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "Check settings" })).toBeNull();
  const actions = screen.getByRole("region", {
    name: "Configuration actions",
  });
  await user.click(within(actions).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(state.put).toHaveBeenCalledTimes(1));
  expect(parse(state.content)).toEqual({
    schema_version: "1",
    max_goal_iterations: 17,
    media_understanding: { image: "model-vision", document: "model-vision" },
  });
  await user.click(image);
  await user.click(
    await screen.findByRole("option", { name: "Not configured" }),
  );
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(state.put).toHaveBeenCalledTimes(2));
  expect(parse(state.content).media_understanding.image).toBeNull();
  expect(parse(state.content).media_understanding.document).toBe(
    "model-vision",
  );
});

it("updates media labels without losing an unsaved selection", async () => {
  const { user, drafts } = setup();
  await user.click(
    await screen.findByRole("combobox", { name: "Image understanding" }),
  );
  await user.click(await screen.findByRole("option", { name: "Vision" }));
  const draft = drafts.get("custom.yaml")?.content;
  expect(draft).toContain("model-vision");
  await act(async () => {
    await i18n.changeLanguage("zh-CN");
  });
  expect(
    screen.getByRole("combobox", { name: "图片理解" }).textContent,
  ).toContain("Vision");
  expect(
    screen.getByRole("combobox", { name: "视频理解" }).textContent,
  ).toContain("环境");
  expect(
    screen.getByRole("combobox", { name: "音频理解" }).textContent,
  ).toContain("未配置");
  expect(
    screen.getByRole("combobox", { name: "文档理解" }).textContent,
  ).toContain("未配置");
  expect(drafts.get("custom.yaml")?.content).toBe(draft);
  expect(state.put).not.toHaveBeenCalled();
  expect(screen.getByRole("heading", { name: "模型" })).toBeTruthy();
});

it("shows read-only default badges on the Models catalog tab without conflicting row quick-saves", async () => {
  const { user } = setup(false, "/settings/models");
  state.selection = { image: "model-vision", document: "model-vision" };
  cleanup();
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <DraftContext value={new DraftStore()}>
        <MemoryRouter initialEntries={["/settings/models"]}>
          <ModelsPage />
        </MemoryRouter>
      </DraftContext>
    </QueryClientProvider>,
  );
  expect(screen.getByText(/Default:.*Image, Document/)).toBeTruthy();
  expect(
    screen
      .getByRole("link", { name: "Manage caching & media" })
      .getAttribute("href"),
  ).toBe("/settings/models?tab=defaults");
  await user.click(screen.getByRole("button", { name: "Actions for Vision" }));
  expect(
    await screen.findByRole("menuitem", { name: "Clone model" }),
  ).toBeTruthy();
  expect(
    screen.queryByRole("menuitem", { name: /Default image understanding/ }),
  ).toBeNull();
});

it("supports confirmed discard when an existing root draft is open", async () => {
  const { user, drafts } = setup(true);
  await screen.findByRole("combobox", { name: "Image understanding" });
  await user.click(screen.getByRole("button", { name: "Discard" }));
  const dialog = await screen.findByRole("dialog");
  expect(state.put).not.toHaveBeenCalled();
  expect(drafts.get("custom.yaml")?.content).toContain("theme: dark");
  await user.click(within(dialog).getByRole("button", { name: "Discard" }));
  await waitFor(() =>
    expect(drafts.get("custom.yaml")?.content).toBe(state.content),
  );
});

it("retains media edits and shows save failures beside the shared actions", async () => {
  const { user, drafts } = setup();
  await user.click(
    await screen.findByRole("combobox", { name: "Image understanding" }),
  );
  await user.click(await screen.findByRole("option", { name: "Vision" }));
  let rejectSave!: (error: Error) => void;
  state.put.mockImplementationOnce(
    () =>
      new Promise((_resolve, reject) => {
        rejectSave = reject;
      }),
  );
  const actions = screen.getByRole("region", {
    name: "Configuration actions",
  });
  await user.click(within(actions).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(state.put).toHaveBeenCalledTimes(1));
  expect(
    within(actions)
      .getByRole("button", { name: "Discard" })
      .hasAttribute("disabled"),
  ).toBe(true);
  rejectSave(new Error("Model configuration is invalid."));
  expect(
    await within(actions).findByText("Model configuration is invalid."),
  ).toBeTruthy();
  expect(drafts.get("custom.yaml")?.content).toContain("model-vision");
});
