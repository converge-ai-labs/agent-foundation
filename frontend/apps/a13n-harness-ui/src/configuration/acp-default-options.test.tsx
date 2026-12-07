// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { parse } from "yaml";
import type { Schema } from "../transport/client";
import {
  AcpDefaultOptions,
  type AcpOptionsSource,
} from "./acp-default-options";

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock("../transport/context", () => ({
  useTransport: () => ({ client: { GET: get, POST: post } }),
}));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const header =
  'schema_version: "1"\nkind: acp_agent\nid: acp-demo\npreset: codex\n';
const model = {
  id: "provider-model",
  category: "model",
  name: "Model",
  value: "a",
  choices: [
    { value: "a", name: "GPT A" },
    { value: "b", name: "GPT B" },
  ],
};
const thinking = {
  id: "reasoning_effort",
  name: "Thinking",
  value: "low",
  choices: [{ value: "low", name: "Low" }],
};
const mode = {
  id: "mode",
  name: "Mode",
  value: "chat",
  choices: [
    { value: "chat", name: "Chat" },
    { value: "plan", name: "Plan", description: "Plan before acting" },
  ],
};
const toggle = { id: "streaming", name: "Streaming", value: false };
const catalog: Schema<"AcpOptionsPreview"> = {
  scope: "scope",
  peer_model: model.choices[0],
  options: [toggle, mode, thinking, model],
};
const saved: AcpOptionsSource = {
  agentId: "acp-demo",
  revision: "saved",
  content: header,
  status: "ready",
  executableDirty: false,
};

function editor(content = header, target: AcpOptionsSource | null = saved) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  function Form({ resource }: { resource: AcpOptionsSource | null }) {
    const [source, setSource] = useState(content);
    return (
      <>
        <AcpDefaultOptions
          source={source}
          saved={resource ?? undefined}
          preset="codex"
          onChange={setSource}
        />
        <output aria-label="Draft YAML">{source}</output>
      </>
    );
  }
  const element = (resource: AcpOptionsSource | null) => (
    <QueryClientProvider client={client}>
      <Form resource={resource} />
    </QueryClientProvider>
  );
  const view = render(element(target));
  return {
    updateStatus: (resource: AcpOptionsSource) =>
      view.rerender(element(resource)),
  };
}

async function choose(
  user: ReturnType<typeof userEvent.setup>,
  field: string,
  option: string,
) {
  await user.click(await screen.findByRole("combobox", { name: field }));
  await user.click(await screen.findByRole("option", { name: option }));
}

function yaml() {
  return parse(
    screen.getByRole("status", { name: "Draft YAML" }).textContent ?? "",
  );
}

it("loads the ready catalog, sorts by category, and previews dependent options when the draft model changes", async () => {
  get.mockResolvedValue({ data: catalog });
  post.mockResolvedValue({
    data: {
      ...catalog,
      options: [
        toggle,
        mode,
        {
          ...thinking,
          value: "high",
          choices: [{ value: "high", name: "High" }],
        },
        { ...model, value: "b" },
      ],
    },
  });
  const user = userEvent.setup();
  const { updateStatus } = editor(header, { ...saved, status: "checking" });
  expect(get).not.toHaveBeenCalled();
  updateStatus(saved);
  expect(get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Load options" }));
  await screen.findByRole("combobox", { name: "Model" });
  const section = within(
    screen.getByRole("region", { name: "Default options" }),
  );
  expect(
    section
      .getAllByRole("combobox")
      .map((option) => option.getAttribute("aria-label")),
  ).toEqual(["Model", "Thinking", "Mode", "Streaming"]);
  expect(
    section.getByRole("combobox", { name: "Model" }).textContent,
  ).toContain("Agent default (GPT A)");
  await choose(user, "Model", "GPT B");
  expect(yaml().default_options).toEqual({ "provider-model": "b" });
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith(
      "/api/acp-agents/{agent_id}/options",
      expect.objectContaining({
        body: {
          selection: { scope: "scope", values: {} },
          change: { id: "provider-model", value: "b" },
        },
      }),
    ),
  );
  await waitFor(() =>
    expect(
      (screen.getByRole("combobox", { name: "Thinking" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false),
  );
  await choose(user, "Thinking", "High");
  expect(yaml().default_options).toEqual({
    "provider-model": "b",
    reasoning_effort: "high",
  });
  await user.click(screen.getByRole("combobox", { name: "Mode" }));
  expect(await screen.findByText("Plan before acting")).toBeTruthy();
});

it("leaves booleans unset until chosen and removes the empty YAML mapping on reset", async () => {
  get.mockResolvedValue({ data: catalog });
  const user = userEvent.setup();
  editor();
  fireEvent.click(screen.getByRole("button", { name: "Load options" }));
  const control = await screen.findByRole("combobox", { name: "Streaming" });
  expect(control.textContent).toContain("Agent default");
  expect(yaml().default_options).toBeUndefined();
  await choose(user, "Streaming", "Disabled");
  expect(yaml().default_options).toEqual({ streaming: false });
  await choose(user, "Streaming", "Enabled");
  expect(yaml().default_options).toEqual({ streaming: true });
  await choose(user, "Streaming", "Agent default");
  expect(yaml().default_options).toBeUndefined();
});

it("keeps unavailable choices and unknown defaults visible and removable", async () => {
  get.mockResolvedValue({ data: catalog });
  const user = userEvent.setup();
  editor(
    `${header}default_options:\n  reasoning_effort: obsolete\n  unsupported: false\n`,
  );
  fireEvent.click(screen.getByRole("button", { name: "Load options" }));
  expect(await screen.findByText("obsolete (unavailable)")).toBeTruthy();
  expect(
    screen.getByText(
      "This value is unavailable. New sessions use the Agent default.",
    ),
  ).toBeTruthy();
  expect(screen.getByText("Inactive defaults")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Remove unsupported" }));
  expect(yaml().default_options).toEqual({ reasoning_effort: "obsolete" });
  await choose(user, "Thinking", "Agent default");
  expect(yaml().default_options).toBeUndefined();
});

it("uses the project catalog even when the Host-level connection requests sign-in", async () => {
  get.mockResolvedValue({ data: catalog });
  editor(header, { ...saved, status: "auth_required" });
  expect(get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Load options" }));
  expect(await screen.findByRole("combobox", { name: "Model" })).toBeTruthy();
  expect(screen.queryByText("Sign in to discover session options.")).toBeNull();
});

it("still offers sign-in guidance when the project catalog fails", async () => {
  get.mockRejectedValue(new Error("Authentication required"));
  editor(header, { ...saved, status: "auth_required" });
  expect(get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Load options" }));
  expect(
    await screen.findByText("Sign in to discover session options."),
  ).toBeTruthy();
});

it.each([
  [null, "Save this Agent"],
  [{ ...saved, executableDirty: true }, "Save the executable changes"],
  [
    { ...saved, status: "executable_missing" } as const,
    "The configured executable was not found",
  ],
] as const)(
  "allows removal without live discovery (%#)",
  async (resource, reason) => {
    const user = userEvent.setup();
    editor(`${header}default_options:\n  mode: plan\n`, resource);
    expect(screen.getByText(new RegExp(reason))).toBeTruthy();
    expect(get).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Remove mode" }));
    expect(yaml().default_options).toBeUndefined();
  },
);

it("shows copied values without offering live options or probing an unpublished Agent", () => {
  const source =
    header + "default_options: {model: gemini-4-neon, mode: false}\n";
  editor(source, null);
  expect(
    screen.getByText("Save this Agent to discover its session options."),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Load options" })).toBeNull();
  expect(yaml().default_options).toEqual({
    model: "gemini-4-neon",
    mode: false,
  });
  expect(get).not.toHaveBeenCalled();
  expect(post).not.toHaveBeenCalled();
});
