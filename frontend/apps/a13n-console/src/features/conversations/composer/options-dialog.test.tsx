import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { expect, it, vi } from "vitest";
import { RunOptions } from "./option-chips";
import { useRunOptions } from "./options-dialog";

const http = vi.hoisted(() => ({ GET: vi.fn() }));
vi.mock("../../../auth/context", () => ({
  useClient: () => ({ http, workspace: () => http }),
}));
vi.mock("../../../layout/workspace", () => ({
  useWorkspace: () => ({
    organization: { id: "org_test" },
    workspace: { id: "ws_test" },
    basePath: "/workspace/design",
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, string>) =>
      Object.entries(values ?? {}).reduce(
        (text, [name, value]) => text.replaceAll(`{{${name}}}`, value),
        key,
      ),
  }),
}));

const vision = {
  key: "model-0123456789abcdef0123",
  name: "Vision",
  enabled: true,
  provider_id: "provider",
  config: {
    model_name: "claude-vision",
    characteristics: { capabilities: ["image_understanding"] },
  },
};

function mount(
  submit: (options: unknown) => void,
  newThread = true,
  realtime = false,
) {
  function Editor() {
    const options = useRunOptions();
    return (
      <>
        <RunOptions
          options={options}
          newThread={newThread}
          realtime={realtime}
        />
        <button onClick={() => submit(options.build({ realtime }))}>
          Submit
        </button>
      </>
    );
  }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <Editor />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

it("distinguishes new allocation from reuse and submits the selected identity", async () => {
  http.GET.mockImplementation(async (path: string) => ({
    response: new Response(null),
    data: {
      items: path.includes("environment-templates")
        ? [
            { id: "envt_test", name: "Research", enabled: true },
            {
              id: "envt_disabled",
              name: "Unavailable sandbox",
              enabled: false,
            },
          ]
        : path.endsWith("/environments")
          ? [
              { id: "env_first", name: "Research", status: "ready" },
              { id: "env_second", name: "Research", status: "stopped" },
              { id: "env_gone", name: "Research", status: "deleted" },
            ]
          : [],
      next_cursor: null,
    },
  }));
  const submit = vi.fn();
  mount(submit);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Run options" }));
  await user.click(screen.getByRole("button", { name: "Conversation setup" }));
  await user.click(screen.getByRole("combobox", { name: "Environment" }));
  expect(
    (
      await screen.findByRole("option", {
        name: /Unavailable sandbox.*Disabled/,
      })
    ).getAttribute("aria-disabled"),
  ).toBe("true");
  // Conversation setup inherits the Agent default. Only the Run may skip the primary.
  expect(screen.queryByRole("option", { name: "No environment" })).toBeNull();
  await user.click(
    await screen.findByRole("option", {
      name: /^Research.*Create from template$/,
    }),
  );
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(
    screen.getByRole("button", {
      name: "Environment: Research",
    }),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Submit" }));
  expect(submit).toHaveBeenLastCalledWith(
    expect.objectContaining({ environment: { template_id: "envt_test" } }),
  );
  await user.click(screen.getByRole("button", { name: "Run options" }));
  await user.click(screen.getByRole("button", { name: "Conversation setup" }));
  await user.click(screen.getByRole("combobox", { name: "Environment" }));
  expect(
    await screen.findByRole("option", {
      name: /^Research.*Reuse existing · env_first$/,
    }),
  ).toBeTruthy();
  // A deleted environment is never mounted again.
  expect(
    screen.queryByRole("option", {
      name: /^Research.*Reuse existing · env_gone$/,
    }),
  ).toBeNull();
  await user.click(
    screen.getByRole("option", {
      name: /^Research.*Reuse existing · env_second$/,
    }),
  );
  await user.click(screen.getByRole("button", { name: "Apply" }));
  await user.click(screen.getByRole("button", { name: "Submit" }));
  expect(submit).toHaveBeenLastCalledWith(
    expect.objectContaining({ environment: { environment_id: "env_second" } }),
  );
});

it.each([null, "envt_managed"])(
  "mounts an existing target (%s) at a directory and clears it when switching targets",
  async (templateId) => {
    http.GET.mockImplementation(async (path: string) => ({
      response: new Response(null),
      data: {
        items: path.endsWith("/environments")
          ? [
              {
                id: "env_device",
                name: "Device",
                status: "ready",
                template_id: templateId,
                device_id: templateId ? null : "native-device",
              },
            ]
          : [],
        next_cursor: null,
      },
    }));
    const submit = vi.fn();
    mount(submit);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Run options" }));
    await user.click(
      screen.getByRole("button", { name: "Conversation setup" }),
    );
    await user.click(screen.getByRole("combobox", { name: "Environment" }));
    await user.click(
      await screen.findByRole("option", {
        name: /^Device.*Reuse existing · env_device$/,
      }),
    );
    await user.type(
      await screen.findByRole("textbox", { name: "Working directory" }),
      "/work/repo",
    );
    await user.click(screen.getByRole("button", { name: "Apply" }));
    await user.click(screen.getByRole("button", { name: "Submit" }));
    expect(submit).toHaveBeenLastCalledWith(
      expect.objectContaining({
        environment: {
          environment_id: "env_device",
          working_directory: "/work/repo",
        },
      }),
    );
    await user.click(screen.getByRole("button", { name: "Run options" }));
    await user.click(
      screen.getByRole("button", { name: "Conversation setup" }),
    );
    await user.click(screen.getByRole("combobox", { name: "Environment" }));
    await user.click(await screen.findByRole("option", { name: "Inherit" }));
    expect(
      screen.queryByRole("textbox", { name: "Working directory" }),
    ).toBeNull();
    await user.click(screen.getByRole("button", { name: "Apply" }));
    await user.click(screen.getByRole("button", { name: "Submit" }));
    expect(submit.mock.lastCall?.[0].environment).toBeUndefined();
  },
);

it("overrides media understanding per kind inside advanced settings", async () => {
  http.GET.mockImplementation(async (path: string) => ({
    response: new Response(null),
    data: path.endsWith("/media-understanding-defaults")
      ? {
          id: "ws_test",
          version: 0,
          image: "model-0123456789abcdef0123",
          video: null,
          audio: null,
        }
      : {
          items: path.endsWith("/model-providers")
            ? [{ id: "provider", name: "Local", enabled: true }]
            : path.endsWith("/models")
              ? [vision]
              : [],
          next_cursor: null,
        },
  }));
  const submit = vi.fn();
  mount(submit);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Run options" }));
  await user.click(screen.getByRole("button", { name: "Advanced overrides" }));
  await user.click(
    await screen.findByRole("button", { name: /Media understanding/ }),
  );
  const image = await screen.findByRole("combobox", {
    name: "Image understanding",
  });
  await waitFor(() => expect(image.hasAttribute("disabled")).toBe(false));
  await user.click(image);
  // The inherited option names the workspace default the run would fall back to.
  expect(
    (await screen.findByRole("option", { name: /^Inherit/ })).textContent,
  ).toContain("Vision");
  await user.click(await screen.findByRole("option", { name: /^Vision/ }));
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(screen.getByRole("img", { name: "Settings modified" })).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Submit" }));
  expect(submit.mock.lastCall?.[0].options).toEqual({
    overrides: {
      media_understanding: {
        image: "model-0123456789abcdef0123",
        video: null,
        audio: null,
      },
    },
  });
  // Reopening keeps infrequent choices collapsed, with the selection in the summary.
  await user.click(screen.getByRole("button", { name: "Run options" }));
  await user.click(screen.getByRole("button", { name: "Advanced overrides" }));
  await screen.findByRole("button", {
    name: /Media understanding Image · Vision, others inherited/,
  });
  expect(
    screen.queryByRole("combobox", { name: "Image understanding" }),
  ).toBeNull();
  await user.click(screen.getByRole("button", { name: /Media understanding/ }));
  await user.click(
    await screen.findByRole("combobox", { name: "Image understanding" }),
  );
  await user.click(await screen.findByRole("option", { name: /^Inherit/ }));
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(screen.queryByRole("button", { name: /^Image:/ })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Submit" }));
  expect(submit.mock.lastCall?.[0].options).toBeUndefined();
});

it("sends the chosen model and instructions as the run's overrides", async () => {
  http.GET.mockImplementation(async (path: string) => ({
    response: new Response(null),
    data: {
      items: path.endsWith("/model-providers")
        ? [{ id: "provider", name: "Local", enabled: true }]
        : path.endsWith("/models")
          ? [vision]
          : [],
      next_cursor: null,
    },
  }));
  const submit = vi.fn();
  mount(submit);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Run options" }));
  await user.click(await screen.findByRole("combobox", { name: "Model" }));
  await user.click(await screen.findByRole("option", { name: /^Vision/ }));
  await user.click(
    screen.getByRole("switch", { name: "Override instructions" }),
  );
  await user.type(
    screen.getByRole("textbox", { name: "Instructions override" }),
    "Answer briefly.",
  );
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(screen.getByRole("img", { name: "Settings modified" })).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Submit" }));
  expect(submit.mock.lastCall?.[0]).toEqual({
    options: {
      overrides: {
        model: "model-0123456789abcdef0123",
        instructions: "Answer briefly.",
      },
    },
  });
});

it("validates, applies, cancels and restores the next Run's host policy", async () => {
  http.GET.mockResolvedValue({
    response: new Response(),
    data: { items: [], next_cursor: null },
  });
  const submit = vi.fn();
  mount(submit);
  const user = userEvent.setup();
  const click = (name: string) =>
    user.click(screen.getByRole("button", { name }));
  async function choose(name: string) {
    await user.click(screen.getByRole("combobox", { name: "Allowed hosts" }));
    await user.click(await screen.findByRole("option", { name }));
  }
  await click("Run options");
  expect(screen.queryByRole("combobox", { name: "Allowed hosts" })).toBeNull();
  await click("Run configuration");
  expect(
    screen.getByRole("combobox", { name: "Allowed hosts" }).textContent,
  ).toContain("Unrestricted");
  await choose("Deny all");
  await click("Apply");
  expect(screen.getByRole("img", { name: "Settings modified" })).toBeTruthy();
  await click("Submit");
  expect(submit).toHaveBeenLastCalledWith({
    options: { configuration: { allowed_hosts: [] } },
  });

  await click("Run options");
  expect(
    screen.getByRole("combobox", { name: "Allowed hosts" }).textContent,
  ).toContain("Deny all");
  await choose("Allow specific hosts");
  await click("Run configuration");
  await click("Apply");
  const rules = screen.getByRole("textbox", { name: "Host rules" });
  expect(rules.getAttribute("aria-invalid")).toBe("true");
  expect(document.activeElement).toBe(rules);
  expect(screen.getByText(/Enter at least one host rule/)).toBeTruthy();
  await choose("Unrestricted");
  expect(
    screen
      .getByRole("button", { name: "Run configuration" })
      .getAttribute("aria-expanded"),
  ).toBe("true");
  await choose("Allow specific hosts");
  expect(screen.queryByText(/Enter at least one host rule/)).toBeNull();
  await click("Apply");
  fireEvent.change(screen.getByRole("textbox", { name: "Host rules" }), {
    target: { value: "example.com\nhttps://example.net" },
  });
  expect(screen.getByText(/Line 2: Enter an exact DNS hostname/)).toBeTruthy();
  const pattern = String.raw`regex:Region[0-9]{1,3}\.example\.net`;
  fireEvent.change(screen.getByRole("textbox", { name: "Host rules" }), {
    target: { value: `example.com\n${pattern}` },
  });
  await click("Apply");
  await click("Submit");
  expect(submit).toHaveBeenLastCalledWith({
    options: { configuration: { allowed_hosts: ["example.com", pattern] } },
  });

  await click("Run options");
  await click("Restore defaults");
  await click("Cancel");
  await click("Submit");
  expect(submit).toHaveBeenLastCalledWith({
    options: { configuration: { allowed_hosts: ["example.com", pattern] } },
  });
  await click("Run options");
  await click("Restore defaults");
  await click("Apply");
  expect(screen.queryByRole("img", { name: "Settings modified" })).toBeNull();
  await click("Submit");
  expect(submit.mock.lastCall?.[0].options).toBeUndefined();
});

it("explains that realtime voice calls cannot set host rules", async () => {
  http.GET.mockResolvedValue({
    response: new Response(),
    data: { items: [], next_cursor: null },
  });
  mount(vi.fn(), true, true);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Run options" }));
  await user.click(screen.getByRole("button", { name: "Run configuration" }));
  expect(
    screen.getByText("Host rules are unavailable for realtime voice calls."),
  ).toBeTruthy();
  expect(screen.queryByRole("combobox", { name: "Allowed hosts" })).toBeNull();
});

it("omits the host draft when building options for realtime, even if it is invalid", () => {
  const { result } = renderHook(() => useRunOptions());
  act(() => {
    result.current.setAllowedHosts({ mode: "specific", text: "" });
    result.current.setRequestLimit("20");
  });
  expect(() => result.current.build()).toThrow("Enter at least one host rule");
  expect(result.current.build({ realtime: true }).options).toEqual({
    max_usage: { requests: 20 },
  });
});

it("validates and sends the request limit only for realtime models", () => {
  const { result } = renderHook(() => useRunOptions());
  act(() => result.current.setRequestLimit("20"));
  expect(result.current.build({ realtime: true }).options?.max_usage).toEqual({
    requests: 20,
  });
  act(() => result.current.setModel(vision.key));
  expect(result.current.build().options).toEqual({
    overrides: { model: vision.key },
  });

  act(() => result.current.setRequestLimit("0"));
  expect(() => result.current.build({ realtime: true })).toThrow(
    "Enter a model request limit",
  );
  expect(result.current.build().options).toEqual({
    overrides: { model: vision.key },
  });
});

it("accepts model settings in advanced JSON and rejects duplicate dedicated fields", () => {
  const { result } = renderHook(() => useRunOptions());
  act(() => {
    result.current.setAdvanced(
      '{"skills": [], "model_settings": {"temperature": 0.2}}',
    );
  });
  expect(result.current.build()).toEqual({
    options: {
      overrides: { skills: [], model_settings: { temperature: 0.2 } },
    },
  });
  act(() => result.current.setAdvanced('{"model": "duplicate"}'));
  expect(() => result.current.build()).toThrow(
    "The model field cannot be edited in advanced run configuration.",
  );
});

it("mounts initial memories on the new thread and changes their access before sending", async () => {
  http.GET.mockImplementation(async (path: string) => ({
    response: new Response(null),
    data: {
      items: path.endsWith("/memories")
        ? [
            { id: "mem_prefs", name: "Preferences" },
            { id: "mem_book", name: "Handbook" },
          ]
        : [],
      next_cursor: null,
    },
  }));
  const submit = vi.fn();
  mount(submit);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Run options" }));
  await user.click(screen.getByRole("button", { name: "Conversation setup" }));
  await user.click(await screen.findByRole("button", { name: /Memories/ }));
  await user.click(screen.getByRole("combobox", { name: "Memory" }));
  await user.click(
    await screen.findByRole("option", { name: "Preferences (mem_prefs)" }),
  );
  // The mount name follows the memory's key until it is edited.
  expect(
    (screen.getByRole("textbox", { name: "Mount name" }) as HTMLInputElement)
      .value,
  ).toBe("preferences");
  await user.click(screen.getByRole("button", { name: "Add memory" }));
  await user.click(
    await screen.findByRole("combobox", { name: "Access for preferences" }),
  );
  await user.click(await screen.findByRole("option", { name: "Read" }));
  // A memory already mounted is not offered again.
  await user.click(screen.getByRole("combobox", { name: "Memory" }));
  await screen.findByRole("option", { name: "Handbook (mem_book)" });
  expect(
    screen.queryByRole("option", { name: "Preferences (mem_prefs)" }),
  ).toBeNull();
  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(
    screen.getByRole("button", { name: "Memories: preferences" }),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Submit" }));
  expect(submit).toHaveBeenLastCalledWith(
    expect.objectContaining({
      memories: [
        { name: "preferences", memory_id: "mem_prefs", access: "read" },
      ],
    }),
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("combines sparse execution choices with overrides without turning them into thread defaults", () => {
  const { result } = renderHook(() => useRunOptions());
  act(() => {
    result.current.setModel("model-test");
    result.current.setExecution({
      tools: { mode: "inline", foreground_wait_seconds: 0 },
      steering: "boundary",
      environment: { APP_MODE: "run", EMPTY: "" },
    });
  });
  expect(result.current.build()).toMatchObject({
    options: {
      overrides: { model: "model-test" },
      execution: {
        tools: { mode: "inline", foreground_wait_seconds: 0 },
        steering: "boundary",
        environment: { APP_MODE: "run", EMPTY: "" },
      },
    },
  });
  expect(result.current.build()).not.toHaveProperty("execution");
  act(() =>
    result.current.setExecution({
      tools: { mode: null, foreground_wait_seconds: null },
      steering: null,
    }),
  );
  expect(result.current.build().options).toEqual({
    overrides: { model: "model-test" },
  });
  act(() =>
    result.current.setExecution({ tools: { foreground_wait_seconds: 301 } }),
  );
  expect(() => result.current.build()).toThrow(
    "Foreground wait must be between 0 and 300 seconds.",
  );
});

it("restores execution choices with the other options when edits are cancelled", () => {
  const { result } = renderHook(() => useRunOptions());
  act(() => result.current.setExecution({ steering: "boundary" }));
  const saved = result.current.values;
  act(() => {
    result.current.setExecution({
      tools: { mode: "auto", foreground_wait_seconds: 1 },
    });
    result.current.setModel("model-test");
  });
  act(() => result.current.restore(saved));
  expect(result.current.build().options).toEqual({
    execution: { steering: "boundary" },
  });
});

it("keeps thinking and advanced JSON in sync, validates Apply, and cancels or resets the draft", async () => {
  http.GET.mockImplementation(async (path: string) => ({
    response: new Response(null),
    data: {
      items: path.endsWith("/models")
        ? [
            {
              ...vision,
              config: { ...vision.config, model_api: "openai.responses" },
            },
          ]
        : path.includes("provider-types")
          ? [
              {
                settings_schemas: {
                  "openai.responses": {
                    properties: {
                      thinking: {
                        anyOf: [{ type: "boolean" }, { enum: ["low", "high"] }],
                      },
                    },
                  },
                },
              },
            ]
          : [],
      next_cursor: null,
    },
  }));
  const submit = vi.fn();
  mount(submit);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Run options" }));
  await user.click(await screen.findByRole("combobox", { name: "Model" }));
  await user.click(await screen.findByRole("option", { name: /^Vision/ }));
  await user.click(screen.getByRole("button", { name: "Advanced overrides" }));
  const json = screen.getByRole("textbox", { name: "Overrides (JSON)" });
  // Changing thinking retains native parameters and unrelated overrides.
  fireEvent.change(json, {
    target: { value: '{"model_settings":{"temperature":0.2},"skills":[]}' },
  });
  await user.click(screen.getByRole("combobox", { name: "Thinking effort" }));
  await user.click(await screen.findByRole("option", { name: "High" }));
  expect(JSON.parse((json as HTMLTextAreaElement).value)).toEqual({
    model_settings: { temperature: 0.2, thinking: "high" },
    skills: [],
  });
  await user.click(screen.getByRole("button", { name: "Apply" }));
  await user.click(screen.getByRole("button", { name: "Run options" }));
  await user.click(screen.getByRole("button", { name: "Restore defaults" }));
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await user.click(screen.getByRole("button", { name: "Submit" }));
  expect(submit.mock.lastCall?.[0].options.overrides).toMatchObject({
    model: vision.key,
    model_settings: { thinking: "high", temperature: 0.2 },
    skills: [],
  });
  await user.click(screen.getByRole("button", { name: "Run options" }));
  await user.click(screen.getByRole("button", { name: "Advanced overrides" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Overrides (JSON)" }), {
    target: { value: '{"skills": "invalid"}' },
  });
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(screen.getByRole("dialog")).toBeTruthy();
  expect(screen.getByRole("alert")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Restore defaults" }));
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(screen.queryByRole("img", { name: "Settings modified" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Submit" }));
  expect(submit.mock.lastCall?.[0].options).toBeUndefined();
});

it("keeps run-scoped environment choices separate from persistent setup and restores drafts", () => {
  const { result } = renderHook(() => useRunOptions());
  act(() => {
    result.current.setEnvironment("instance:env_thread");
    result.current.setRunEnvironment("template:envt_kubernetes");
  });
  expect(result.current.build()).toMatchObject({
    environment: { environment_id: "env_thread" },
    options: { environment: { mode: "fresh", template_id: "envt_kubernetes" } },
  });
  const saved = result.current.values;
  act(() => result.current.setRunEnvironment("instance:env_exact"));
  act(() => result.current.setRunWorkingDirectory("/workspace/project"));
  expect(result.current.build().options?.environment).toEqual({
    mode: "existing",
    environment_id: "env_exact",
    working_directory: "/workspace/project",
  });
  act(() => result.current.setRunEnvironment("instance:env_other"));
  expect(result.current.runWorkingDirectory).toBe("");
  act(() => result.current.restore(saved));
  expect(result.current.build().options?.environment).toEqual({
    mode: "fresh",
    template_id: "envt_kubernetes",
  });
  act(() => result.current.reset());
  expect(result.current.build().options).toBeUndefined();
  expect(result.current.modified).toBe(false);
});

it("offers fresh allocation on an existing conversation without editing its mounts", async () => {
  http.GET.mockImplementation(async (path: string) => ({
    response: new Response(),
    data: {
      items: path.includes("environment-templates")
        ? [{ id: "envt_kubernetes", name: "Kubernetes", enabled: true }]
        : [],
      next_cursor: null,
    },
  }));
  const submit = vi.fn();
  mount(submit, false);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Run options" }));
  expect(
    screen.queryByRole("button", { name: "Conversation setup" }),
  ).toBeNull();
  await user.click(screen.getByRole("button", { name: "Run environment" }));
  await user.click(
    screen.getByRole("combobox", { name: "Primary environment for this run" }),
  );
  await user.click(
    await screen.findByRole("option", {
      name: /Kubernetes.*Create from template/,
    }),
  );
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(
    screen.getByRole("button", { name: "Run environment: Kubernetes" }),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Submit" }));
  expect(submit.mock.lastCall?.[0].environment).toBeUndefined();
  expect(submit.mock.lastCall?.[0].options).toEqual({
    environment: { mode: "fresh", template_id: "envt_kubernetes" },
  });
  await user.click(
    screen.getByRole("button", { name: "Run environment: Kubernetes" }),
  );
  await user.click(
    screen.getByRole("combobox", { name: "Primary environment for this run" }),
  );
  await user.click(
    await screen.findByRole("option", { name: "No primary environment" }),
  );
  await user.click(screen.getByRole("button", { name: "Apply" }));
  await user.click(screen.getByRole("button", { name: "Submit" }));
  expect(submit.mock.lastCall?.[0].options).toEqual({
    environment: { mode: "none" },
  });
});
