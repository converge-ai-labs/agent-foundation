// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { i18n } from "../i18n";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { TransportContext } from "../transport/context";
import { ApiError, type Transport } from "../transport/client";
import { ConversationConfiguration } from "./configuration";

vi.mock("../configuration/project-folders", () => ({
  ProjectFolders: () => null,
}));
vi.mock("../configuration/environment-bindings", () => ({
  EnvironmentBindings: () => null,
  BindingSummary: () => null,
  DefaultWorkingDirectory: () => null,
}));
afterEach(cleanup);

it("keeps previews mode-specific and requires a refreshed review after a conflict", async () => {
  const configuration = {
    version: 3,
    project_id: "project-one",
    agent_source: { id: "agent-one" },
    environment_profile_id: "environment-native",
    local_roots: ["/old"],
  };
  const preview = (version: number, digest: string, directory: string) => ({
    data: {
      expected_version: version,
      defaults_digest: digest,
      current: configuration,
      replacement: { ...configuration, local_roots: [directory] },
      patch: { local_roots: [directory] },
    },
  });
  let finishDefaults!: (value: ReturnType<typeof preview>) => void;
  let environmentRequests = 0;
  const get = vi.fn(async (path: string) => {
    if (path === "/api/threads/{thread_id}/configuration") {
      return {
        data: {
          capture_source: "none",
          captured: null,
          next_run: { configuration },
        },
      };
    }
    if (path === "/api/threads/{thread_id}/project-defaults") {
      return new Promise<ReturnType<typeof preview>>((resolve) => {
        finishDefaults = resolve;
      });
    }
    if (path === "/api/threads/{thread_id}/project-environments") {
      return ++environmentRequests === 1
        ? preview(3, "reviewed-digest", "/new")
        : preview(4, "refreshed-digest", "/refreshed");
    }
    return { data: path === "/api/projects" ? [] : {} };
  });
  const post = vi
    .fn(async () => ({ data: {} }))
    .mockRejectedValueOnce(new ApiError("Conflict", 409));
  const reconcile = vi.fn();
  const user = userEvent.setup();
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <TransportContext
        value={{ client: { GET: get, POST: post } } as unknown as Transport}
      >
        <MemoryRouter>
          <ConversationConfiguration
            threadId="thread-one"
            reconcile={reconcile}
          />
        </MemoryRouter>
      </TransportContext>
    </QueryClientProvider>,
  );
  await user.click(
    await screen.findByRole("button", { name: "Apply Project defaults" }),
  );
  await user.click(
    await screen.findByRole("button", { name: "Environments only" }),
  );
  const apply = await screen.findByRole("button", {
    name: "Apply environments",
  });
  expect(apply).toBeTruthy();
  await act(async () => {
    finishDefaults(preview(6, "wrong-mode", "/wrong-mode"));
  });
  expect(screen.queryByText("/wrong-mode")).toBeNull();
  expect(screen.getByText("/new", { exact: false })).toBeTruthy();
  expect(post).not.toHaveBeenCalled();
  expect(get).toHaveBeenCalledWith(
    "/api/threads/{thread_id}/project-environments",
    {
      params: { path: { thread_id: "thread-one" } },
      signal: expect.any(AbortSignal),
    },
  );
  await act(async () => {
    await i18n.changeLanguage("zh-CN");
  });
  expect(screen.getByText("更改前 - 版本 3")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "应用环境" }));
  await act(async () => {
    await i18n.changeLanguage("en");
  });
  await screen.findByText(/Refresh and review the preview before applying/);
  expect(reconcile).toHaveBeenCalledTimes(1);
  expect(
    screen.getByRole("button", { name: "Apply environments" }),
  ).toHaveProperty("disabled", true);
  expect(post).toHaveBeenNthCalledWith(
    1,
    "/api/threads/{thread_id}/project-environments",
    {
      params: { path: { thread_id: "thread-one" } },
      body: { expected_version: 3, defaults_digest: "reviewed-digest" },
    },
  );
  await user.click(screen.getByRole("button", { name: "Refresh preview" }));
  await screen.findByText("Before - version 4");
  expect(post).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole("button", { name: "Apply environments" }));
  await waitFor(() => expect(reconcile).toHaveBeenCalledTimes(2));
  expect(post).toHaveBeenNthCalledWith(
    2,
    "/api/threads/{thread_id}/project-environments",
    {
      params: { path: { thread_id: "thread-one" } },
      body: { expected_version: 4, defaults_digest: "refreshed-digest" },
    },
  );
});
