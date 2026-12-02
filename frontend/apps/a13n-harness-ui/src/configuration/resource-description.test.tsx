// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { parse } from "yaml";
import { ApiError } from "../transport/client";
import { DraftContext, type SourceDraft } from "./drafts";
import { ResourceDescriptionDialog } from "./resource-description";

const { get, put } = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }));
vi.mock("../transport/context", () => ({
  useTransport: () => ({ client: { GET: get, PUT: put } }),
}));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const draft = {
  base: "agent_creation: {}\n",
  content: "agent_creation: {allowed_models: [model-first]}\n",
  digest: "root-digest",
  replacement: false,
};
const path = "models/first.yaml";
const rootPath = "a13n-harness-ui.yaml";

function source(id: string, digest: string, description: string, comment = "") {
  return {
    data: {
      resource_kind: "model",
      resource_ids: [id],
      content: `${comment}id: ${id}\nname: Chosen model\ndescription: ${description}\n`,
      source_digest: digest,
      writable: true,
    },
  };
}

async function openDialog() {
  const drafts = new Map<string, SourceDraft>([[rootPath, draft]]);
  const close = vi.fn();
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <DraftContext.Provider value={drafts}>
        <ResourceDescriptionDialog
          target={{
            id: "model-first",
            kind: "model",
            path,
            name: "Chosen model",
          }}
          onClose={close}
        />
      </DraftContext.Provider>
    </QueryClientProvider>,
  );
  const user = userEvent.setup();
  const field = await screen.findByRole("textbox", { name: "When to use" });
  await user.clear(field);
  await user.type(field, "Review changes");
  const save = screen.getByRole<HTMLButtonElement>("button", { name: "Save" });
  await user.click(save);
  const reload = await screen.findByRole("button", { name: "Reload source" });
  await user.click(reload);
  return { drafts, close, user, save };
}

it("reloads the same resource after a conflict without altering the root draft", async () => {
  get.mockResolvedValueOnce(source("model-first", "first", "Explore code"));
  get.mockResolvedValue(
    source("model-first", "next", "External edit", "# Keep this comment\n"),
  );
  put.mockRejectedValueOnce(new ApiError("Changed", 409));
  put.mockResolvedValue({ data: { source_digest: "published" } });
  const { drafts, close, user, save } = await openDialog();
  await waitFor(() => expect(save.disabled).toBe(false));
  await user.click(save);
  await waitFor(() => expect(close).toHaveBeenCalledOnce());
  const body = put.mock.calls[1][1].body;
  expect(body.expected_source_digest).toBe("next");
  expect(body.content).toContain("# Keep this comment");
  expect(parse(body.content).description).toBe("Review changes");
  expect(drafts.get(rootPath)).toBe(draft);
});

it("refuses to apply a retained draft when the source path is reused for another resource", async () => {
  get.mockResolvedValueOnce(source("model-first", "first", "Explore code"));
  get.mockResolvedValue(source("model-other", "other", "A different resource"));
  put.mockRejectedValueOnce(new ApiError("Changed", 409));
  const { save } = await openDialog();
  expect(
    await screen.findByText(/no longer contains the selected resource/),
  ).toBeTruthy();
  expect(save.disabled).toBe(true);
  expect(screen.queryByRole("textbox", { name: "When to use" })).toBeNull();
  expect(put).toHaveBeenCalledOnce();
});
