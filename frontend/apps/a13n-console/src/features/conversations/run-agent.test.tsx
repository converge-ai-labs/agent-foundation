// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createInstance } from "i18next";
import { I18nextProvider } from "react-i18next";
import { MemoryRouter } from "react-router";
import { createClient, type Client } from "../../service-client";
import type { Schema } from "../../shared/api";
import { overriddenFields, RunAgentDialog } from "./run-agent";
import { fixtureRun, fixtureRunAgent } from "./transcript/fixture";

let client: Client;
let cache: QueryClient;
let builtin = false;
vi.mock("../../auth/context", () => ({ useClient: () => client }));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "workspace", settings: {} },
    organization: { id: "org" },
    basePath: "/workspace/design",
    can: () => true,
  }),
}));

beforeEach(() => {
  builtin = false;
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const executed = fixtureRunAgent();
  client = createClient({
    baseUrl: "https://service.example",
    auth: { type: "session" },
    fetch: async (input, init) => {
      const url = new URL(new Request(input, init).url);
      if (url.pathname.endsWith("/toolsets"))
        return Response.json({
          items: [],
          discovery_sources: [],
          discovery_defaults: {
            capabilities: ["computer", "browser"],
            connections: true,
            exclude_connections: [],
            exclude_platform: false,
          },
        } satisfies Schema["ToolsetCatalog"]);
      // The Service applies the Run's overrides; the Console shows its result.
      if (url.pathname.endsWith("/runs/run_2/agent"))
        return Response.json({
          ...executed,
          config: { ...executed.config, instructions: "Only this run." },
        });
      if (url.pathname.includes("/agents/"))
        return Response.json({
          id: "ap_test",
          name: "Agent",
          source: builtin ? "builtin" : "custom",
          preset_kind: builtin ? "composer" : null,
        });
      return Response.json({ items: [], next_cursor: null });
    },
  });
});
afterEach(() => {
  cleanup();
  cache.clear();
  client.close();
  vi.unstubAllGlobals();
});

it("names only the fields a Run's overrides change", () => {
  expect(
    overriddenFields(
      fixtureRun({
        options: { overrides: { instructions: "Only this run.", model: null } },
      }),
    ),
  ).toEqual(["instructions"]);
  expect(overriddenFields(fixtureRun())).toEqual([]);
});

it.each([false, true])(
  "shows saved configuration and overrides, with builtin guidance explained when applicable (%s)",
  async (usesBuiltin) => {
    builtin = usesBuiltin;
    const i18n = createInstance();
    await i18n.init({ lng: "en", resources: { en: { translation: {} } } });
    render(
      <I18nextProvider i18n={i18n}>
        <QueryClientProvider client={cache}>
          <MemoryRouter>
            <RunAgentDialog
              run={fixtureRun({
                options: { overrides: { instructions: "Only this run." } },
              })}
              open
              onOpenChange={() => {}}
            />
          </MemoryRouter>
        </QueryClientProvider>
      </I18nextProvider>,
    );
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("Only this run.")).toBeTruthy();
    expect(
      !!within(dialog).queryByText(
        /Built-in instructions come from the worker version/,
      ),
    ).toBe(usesBuiltin);
    expect(within(dialog).getByText("v2")).toBeTruthy();
    const instructions = within(dialog).getByRole("region", {
      name: "Instructions",
    });
    expect(within(instructions).getByText("Overridden")).toBeTruthy();
    const model = within(dialog).getByRole("region", { name: "Model" });
    expect(within(model).queryByText("Overridden")).toBeNull();
    // Nothing in it can be edited or saved.
    expect(
      within(dialog).queryByRole("textbox", { name: "System instructions" }),
    ).toBeNull();
    expect(
      within(dialog).queryByRole("button", { name: "Save changes" }),
    ).toBeNull();
  },
);
