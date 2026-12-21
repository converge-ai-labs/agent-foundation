// @vitest-environment jsdom
import { readFileSync } from "node:fs";
import { URL as NodeURL } from "node:url";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { parse, parseDocument } from "yaml";
import type { Transport } from "../transport/client";
import { TransportContext } from "../transport/context";
import { ProjectFields } from "./project-fields";

const multiDirectory = readFileSync(
  new NodeURL(
    "../../../../../packages/a13n-harness-ui/tests/fixtures/project-multi-directory.yaml",
    import.meta.url,
  ),
  "utf8",
);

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
              : path === "/api/devices"
                ? [
                    {
                      id: "device-build",
                      name: "Build machine",
                      transport: "http",
                    },
                  ]
                : path === "/api/devices/{device_id}"
                  ? {
                      id: "device-build",
                      available: true,
                      directory_discovery: false,
                    }
                  : {},
    }),
  );
  const post = vi.fn();
  let updated = initial;
  let replaceSource!: (text: string) => void;
  function Project() {
    const [text, setText] = useState(initial);
    replaceSource = setText;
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
  return {
    current: () => updated,
    replaceSource,
    get,
    post,
    user: userEvent.setup(),
  };
}

it("moves whole YAML folder nodes and keeps the selected default by identity", async () => {
  const { current, user } = mountProject();
  const move = screen.getByRole("button", {
    name: "Move directory 2 to first",
  });
  move.focus();
  await user.tab();
  expect(document.activeElement).toBe(
    screen.getByRole("button", { name: "Edit directory 2" }),
  );
  await user.tab();
  expect(document.activeElement).toBe(
    screen.getByRole("button", { name: "Remove directory 2" }),
  );
  await user.click(move);
  expect(parse(current())).toMatchObject({
    roots: [
      { path: "/work/scratch", keep: true },
      { path: "/work/main", access: "read-only" },
    ],
    defaults: { default_environment: "main" },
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
  expect(parse(current()).defaults.default_environment).toBe("changed");
});

it("resolves a legacy default and keeps the same directory selected after reordering", async () => {
  const { current, user } = mountProject(
    `${source}defaults:\n  default_environment: workspace-2\n`,
  );
  expect(
    screen.getByRole("combobox", { name: "Default directory" }).textContent,
  ).toContain("/work/scratch");
  await user.click(
    screen.getByRole("button", { name: "Move directory 2 to first" }),
  );
  expect(parse(current()).defaults.default_environment).toBe("scratch");
});

it("writes backend-loadable YAML when adding a directory after a Project source reparse", async () => {
  const firstDirectory = parseDocument(multiDirectory);
  firstDirectory.deleteIn(["defaults", "environment_bindings", 1]);
  const initial = firstDirectory.toString();
  const { current, replaceSource, user } = mountProject(initial);
  await user.click(
    await screen.findByRole("button", {
      name: "Add directory to Build machine",
    }),
  );
  // An independent YAML edit reparses the Project and replaces every binding object.
  act(() => replaceSource(`${initial}# Project source was refreshed\n`));
  await user.type(
    screen.getByRole("textbox", { name: "Working directory 2" }),
    "/work/agent-runtime",
  );
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(screen.queryByRole("dialog", { name: "Edit environment" })).toBeNull();
  expect(current()).toContain("# Project source was refreshed");
  expect(current()).not.toMatch(/[&*]a\d/);
  expect(parse(current())).toEqual(parse(multiDirectory));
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
  await screen.findByText("Directory access was not checked: /work/scratch");
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
  expect(screen.queryByText("Old result")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Dismiss" }));
  expect(screen.queryByText("New result")).toBeNull();
});
