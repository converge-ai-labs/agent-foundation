// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { parse } from "yaml";
import type { Transport } from "../transport/client";
import { TransportContext } from "../transport/context";
import { ProjectFields } from "./project-fields";

const source = `kind: project
id: project-one
name: Example
roots:
  # Main working folder
  - path: /work/main # path comment
    access: read-only
  # Scratch working folder
  - path: /work/scratch
    keep: true
`;

afterEach(cleanup);

function mountProject(initial = source, globalAgent = "agent-native") {
  const get = vi.fn(
    async (
      path: string,
      args?: { params: { path: { relative_path: string } } },
    ) => ({
      data:
        path === "/api/configuration/sources"
          ? {
              sources: [
                {
                  relative_path: "root.yaml",
                  resource_kind: "root",
                  content_available: true,
                },
              ],
            }
          : path === "/api/selectors"
            ? {
                agents: [
                  {
                    agent_id: "agent-native",
                    name: "Native",
                    kind: "agent",
                    source_path: "agents/native.yaml",
                  },
                  {
                    agent_id: "acp-demo",
                    name: "ACP demo",
                    kind: "acp_agent",
                    default_options: {
                      model: "gemini-4-neon",
                      thought_level: "high",
                    },
                    source_path: "acp_agents/demo.yaml",
                  },
                ],
                environments: [],
                mcp_servers: [
                  { resource_id: "mcp-root", name: "Root MCP" },
                  { resource_id: "mcp-acp", name: "ACP MCP" },
                ],
                harness_plugins: [
                  { resource_id: "plugin-root", name: "Root plugin" },
                  { resource_id: "plugin-native", name: "Native plugin" },
                ],
                environment_run_extensions: [
                  { resource_id: "extension-root", name: "Root extension" },
                ],
              }
            : path === "/api/configuration/sources/{relative_path}"
              ? {
                  content: {
                    "root.yaml": `defaults:\n${globalAgent ? `  agent: ${globalAgent}\n` : ""}  mcp_servers: [mcp-root]\n  harness_plugins: [plugin-root]\n  environment_run_extensions: [extension-root]\n`,
                    "agents/native.yaml":
                      "kind: agent\nid: agent-native\nmcp_servers: []\nharness_plugins: [plugin-native]\n",
                    "acp_agents/demo.yaml":
                      "kind: acp_agent\nid: acp-demo\nmcp_servers: [mcp-acp]\n",
                  }[args?.params.path.relative_path ?? ""],
                }
              : {},
    }),
  );
  const post = vi.fn();
  let updated = initial;
  function Project() {
    const [text, setText] = useState(initial);
    return (
      <ProjectFields
        source={text}
        onChange={(next) => {
          updated = next;
          setText(next);
        }}
      />
    );
  }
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
          <Project />
        </MemoryRouter>
      </TransportContext>
    </QueryClientProvider>,
  );
  return { current: () => updated, get, post, user: userEvent.setup() };
}

it("moves whole YAML folder nodes and keeps the selected default by identity", async () => {
  const { current, user } = mountProject();
  await user.click(
    screen.getByRole("button", { name: "Move directory 2 to first" }),
  );
  expect(parse(current())).toMatchObject({
    roots: [
      { path: "/work/scratch", keep: true },
      { path: "/work/main", access: "read-only" },
    ],
    defaults: { default_environment: "workspace-2" },
  });
  expect(current()).toMatch(
    /# Main working folder\n\s+- path: \/work\/main # path comment/,
  );
  expect(current()).toMatch(
    /# Scratch working folder\n\s+- path: \/work\/scratch/,
  );
  await user.click(screen.getByRole("button", { name: "Edit directory 2" }));
  const input = screen.getByRole("textbox", {
    name: "Additional server directory 1",
  });
  await user.clear(input);
  await user.type(input, "/work/never-saved{Escape}");
  expect(current()).not.toContain("never-saved");
  await user.click(screen.getByRole("button", { name: "Edit directory 2" }));
  const edit = screen.getByRole("textbox", {
    name: "Additional server directory 1",
  });
  await user.clear(edit);
  await user.type(edit, "/work/changed{Enter}");
  expect(current()).toMatch(
    /# Main working folder\n\s+- path: \/work\/changed # path comment/,
  );
  expect(parse(current()).defaults.default_environment).toBe("workspace-2");
});

it("reorders a root with an aliased path without expanding the alias or dropping its comment", async () => {
  const initial = source
    .replace("roots:\n", "scratch: &scratch /work/scratch\nroots:\n")
    .replace(
      "  - path: /work/scratch",
      "  - path: *scratch # retain the alias",
    );
  const { current, user } = mountProject(initial);
  await user.click(
    screen.getByRole("button", { name: "Move directory 2 to first" }),
  );
  expect(current()).toMatch(
    /# Scratch working folder\n\s+- path: \*scratch # retain the alias/,
  );
  expect(parse(current())).toMatchObject({
    roots: [
      { path: "/work/scratch", keep: true },
      { path: "/work/main", access: "read-only" },
    ],
    defaults: { default_environment: "workspace-2" },
  });
});

it("resolves the Project Agent before instance defaults and treats ACP as MCP-only", async () => {
  const { current, user } = mountProject();
  await screen.findByRole("button", {
    name: "MCP servers: Inherited from Native: None",
  });
  expect(
    screen.getByRole("button", {
      name: "Plugins: Inherited from Native: Native plugin",
    }),
  ).toBeTruthy();
  expect(
    screen.getByRole("button", {
      name: "Run extensions: Global default: Root extension",
    }),
  ).toBeTruthy();
  await user.click(screen.getByRole("combobox", { name: "Default agent" }));
  await user.click(
    await screen.findByRole("option", {
      name: /ACP demo.*gemini-4-neon · high/,
    }),
  );
  await screen.findByRole("button", {
    name: "MCP servers: Inherited from ACP demo: ACP MCP",
  });
  expect(
    screen.getByRole("button", {
      name: "Plugins: Global default: Root plugin",
    }),
  ).toBeTruthy();
  expect(parse(current()).defaults).toEqual({ agent: "acp-demo" });
});

it("keeps the selected local default when dropping an explicit remote removal", async () => {
  const { current, user } = mountProject(
    `${source}defaults: {environment_bindings: [], default_environment: thread-files}\n`,
    "",
  );
  await screen.findByRole("button", {
    name: "MCP servers: Global default: Root MCP",
  });
  await user.click(
    screen.getByRole("combobox", {
      name: "Remote environments when applying Project defaults",
    }),
  );
  await user.click(
    await screen.findByRole("option", {
      name: "Keep existing remote environments",
    }),
  );
  expect(parse(current()).defaults).toEqual({
    default_environment: "thread-files",
  });
  const local = screen.getByRole("region", { name: "Local environment" });
  expect(within(local).queryByText("Default", { exact: true })).toBeNull();
});

it("ignores a local readiness response after the draft's first root has changed", async () => {
  const { post, user } = mountProject();
  let resolveOld!: (value: {
    data: { ready: boolean; message: string };
  }) => void;
  post.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        resolveOld = resolve;
      }),
  );
  post.mockResolvedValueOnce({ data: { ready: true, message: "New result" } });
  await user.click(
    await screen.findByRole("button", { name: "Check readiness" }),
  );
  expect(post).toHaveBeenCalledWith("/api/environments/preflight", {
    body: { profile_id: "environment-native", project_path: "/work/main" },
  });
  await user.click(
    screen.getByRole("button", { name: "Move directory 2 to first" }),
  );
  await user.click(screen.getByRole("button", { name: "Check readiness" }));
  resolveOld({ data: { ready: true, message: "Old result" } });
  await screen.findByText("Folder access was not checked: /work/scratch");
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
  expect(screen.queryByText("Old result")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Dismiss" }));
  expect(screen.queryByText("New result")).toBeNull();
});

it("shows configured ACP profile options on the inherited Project agent choice", async () => {
  const { user, current } = mountProject(source, "acp-demo");
  await screen.findByRole("button", {
    name: "MCP servers: Inherited from ACP demo: ACP MCP",
  });
  await user.click(screen.getByRole("combobox", { name: "Default agent" }));
  expect(
    await screen.findByRole("option", {
      name: /Use default \(ACP demo\).*gemini-4-neon · high/,
    }),
  ).toBeTruthy();
  expect(parse(current()).defaults).toBeUndefined();
});
