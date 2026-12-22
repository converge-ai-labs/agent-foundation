// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Link, MemoryRouter, Route, Routes } from "react-router";
import { parse } from "yaml";
import { ModelsPage } from "./models";
import { ApiError } from "../transport/client";
import { i18n } from "../i18n";
import { DraftContext, DraftStore } from "./drafts";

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
  state.put.mockReset();
});
function setup() {
  const entry = "/settings/models?tab=defaults";
  state.content = 'schema_version: "1"\nmax_goal_iterations: 17\n';
  state.selection = {};
  state.digest = "one";
  state.put.mockImplementation(async (_url, { body }) => {
    state.content = body.content;
    state.selection = parse(state.content).media_understanding ?? {};
    state.digest = state.digest === "one" ? "two" : "three";
    return { data: { source_digest: state.digest } };
  });
  const drafts = new DraftStore();
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={queries}>
      <DraftContext value={drafts}>
        <MemoryRouter initialEntries={[entry]}>
          <Routes>
            <Route
              path="/settings/models"
              element={
                <>
                  <Link to="/new">New chat</Link>
                  <ModelsPage />
                </>
              }
            />
            <Route
              path="/new"
              element={<Link to={entry}>Return to settings</Link>}
            />
          </Routes>
        </MemoryRouter>
      </DraftContext>
    </QueryClientProvider>,
  );
  return { user: userEvent.setup(), drafts, queries };
}

function holdPublication() {
  const publish = state.put.getMockImplementation()!;
  let accept!: () => void;
  state.put.mockImplementationOnce(async (...args) => {
    await new Promise<void>((resolve) => {
      accept = resolve;
    });
    return publish(...args);
  });
  return () => accept();
}

async function queueChoicesAndLeave() {
  const { user, drafts, queries } = setup();
  const acceptFirst = holdPublication();
  for (const name of ["Image understanding", "Document understanding"]) {
    await user.click(await screen.findByRole("combobox", { name }));
    await user.click(await screen.findByRole("option", { name: "Vision" }));
    await screen.findByText("Saving…");
  }
  await user.click(screen.getByRole("link", { name: "New chat" }));
  expect(screen.queryByRole("combobox")).toBeNull();
  expect(state.put).toHaveBeenCalledOnce();
  return { user, drafts, queries, acceptFirst };
}

it("publishes queued choices against the accepted revision after leaving Settings", async () => {
  const { user, drafts, queries, acceptFirst } = await queueChoicesAndLeave();
  const acceptSecond = holdPublication();
  acceptFirst();
  await waitFor(() => expect(state.put).toHaveBeenCalledTimes(2));
  const path = "custom.yaml";
  const second = state.put.mock.calls[1][1].body;
  expect(second.expected_source_digest).toBe("two");
  expect(parse(second.content).media_understanding).toEqual({
    image: "model-vision",
    document: "model-vision",
  });
  expect(drafts.getPublishState(path)).toMatchObject({
    pending: true,
    notice: "",
  });
  expect(queries.getQueryData(["source", path])).toMatchObject({
    content: state.content,
    source_digest: "two",
  });
  acceptSecond();
  await waitFor(() =>
    expect(drafts.getPublishState(path)).toMatchObject({
      pending: false,
      notice: "Saved",
      error: null,
    }),
  );
  expect(drafts.get(path)).toMatchObject({
    base: second.content,
    content: second.content,
    digest: "three",
    autoSave: false,
  });
  expect(queries.getQueryData(["source", path])).toMatchObject({
    content: second.content,
    source_digest: "three",
  });
  await user.click(screen.getByRole("link", { name: "Return to settings" }));
  await screen.findByText("Saved");
  expect(state.put).toHaveBeenCalledTimes(2);
});

it("preserves a manual draft that supersedes the queued choice", async () => {
  const { drafts, acceptFirst } = await queueChoicesAndLeave();
  const path = "custom.yaml";
  const queued = drafts.get(path)!;
  const content = queued.content + "auto_chat_title: false\n";
  drafts.set(path, { ...queued, content, autoSave: false });
  acceptFirst();
  await waitFor(() => expect(drafts.getPublishState(path).pending).toBe(false));
  expect(state.put).toHaveBeenCalledOnce();
  expect(drafts.get(path)).toMatchObject({
    base: state.content,
    content,
    digest: "two",
  });
});

it("keeps the accepted base and rejected digest when a queued PUT conflicts", async () => {
  const { drafts, acceptFirst } = await queueChoicesAndLeave();
  const error = new ApiError("Changed externally", 409);
  state.put.mockRejectedValueOnce(error);
  acceptFirst();
  const path = "custom.yaml";
  await waitFor(() =>
    expect(drafts.getPublishState(path)).toMatchObject({
      pending: false,
      error,
      rejectedDigest: "two",
    }),
  );
  expect(state.put).toHaveBeenCalledTimes(2);
  expect(drafts.get(path)).toMatchObject({
    base: state.content,
    content: state.put.mock.calls[1][1].body.content,
    digest: "two",
  });
});

it("queues compatible media choices behind the in-flight revision and preserves other root fields", async () => {
  const { user } = setup();
  const accept = holdPublication();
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
  await screen.findByText("Saving…");
  await user.click(doc);
  await user.click(await screen.findByRole("option", { name: "Vision" }));
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  expect(state.put).toHaveBeenCalledOnce();
  accept();
  await waitFor(() => expect(state.put).toHaveBeenCalledTimes(2));
  expect(state.put.mock.calls[1][1].body.expected_source_digest).toBe("two");
  expect(parse(state.content)).toEqual({
    schema_version: "1",
    max_goal_iterations: 17,
    media_understanding: { image: "model-vision", document: "model-vision" },
  });
  await user.click(image);
  await user.click(
    await screen.findByRole("option", { name: "Not configured" }),
  );
  await waitFor(() => expect(state.put).toHaveBeenCalledTimes(3));
  expect(parse(state.content).media_understanding.image).toBeNull();
  expect(parse(state.content).media_understanding.document).toBe(
    "model-vision",
  );
});

it("retains media edits and shows save failures beside the shared actions", async () => {
  const { user, drafts } = setup();
  await user.click(
    await screen.findByRole("combobox", { name: "Image understanding" }),
  );
  let rejectSave!: (error: Error) => void;
  state.put.mockImplementationOnce(
    () =>
      new Promise((_resolve, reject) => {
        rejectSave = reject;
      }),
  );
  await user.click(await screen.findByRole("option", { name: "Vision" }));
  await screen.findByText("Saving…");
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  rejectSave(new ApiError("Model configuration is invalid.", 422));
  const actions = await screen.findByRole("region", {
    name: "Configuration actions",
  });
  expect(
    within(actions).getByText("Model configuration is invalid."),
  ).toBeTruthy();
  await user.click(
    screen.getByRole("combobox", { name: "Document understanding" }),
  );
  await user.click(await screen.findByRole("option", { name: "Vision" }));
  expect(state.put).toHaveBeenCalledOnce();
  expect(drafts.get("custom.yaml")?.content).toContain("model-vision");
});

it("stops automatic publishing after a conflict and only overwrites the refreshed revision on request", async () => {
  const { user, drafts } = setup();
  state.put.mockImplementationOnce(async () => {
    state.digest = "external";
    throw new ApiError("Changed externally", 409);
  });
  await user.click(
    await screen.findByRole("combobox", { name: "Image understanding" }),
  );
  await user.click(await screen.findByRole("option", { name: "Vision" }));
  await screen.findByRole("button", { name: "Reload saved" });
  await user.click(
    screen.getByRole("combobox", { name: "Document understanding" }),
  );
  await user.click(await screen.findByRole("option", { name: "Vision" }));
  expect(state.put).toHaveBeenCalledOnce();
  expect(parse(drafts.get("custom.yaml")!.content).media_understanding).toEqual(
    { image: "model-vision", document: "model-vision" },
  );
  await user.click(await screen.findByRole("button", { name: "Overwrite" }));
  await waitFor(() => expect(state.put).toHaveBeenCalledTimes(2));
  expect(state.put.mock.calls[1][1].body.expected_source_digest).toBe(
    "external",
  );
});
