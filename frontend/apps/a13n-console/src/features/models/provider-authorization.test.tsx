import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { type Schema } from "../../shared/api";
import { ProviderAuthorization } from "./provider-authorization";

const state = vi.hoisted(() => ({
  GET: vi.fn(),
  POST: vi.fn(),
  DELETE: vi.fn(),
  writable: true,
}));
vi.mock("../../auth/context", () => ({
  useClient: () => ({ workspace: () => state }),
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({ can: () => state.writable }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { resolvedLanguage: "en" },
  }),
}));
const provider = {
  id: "mprov_test",
  workspace_id: "ws_test",
  type: "openai_chatgpt",
} as Schema["Provider"];
function mount(
  onSave = vi.fn(),
  method: Schema["AuthorizationStart"]["method"] = "manual_callback",
  type = provider.type,
) {
  state.GET.mockResolvedValue({
    data: { state: "disconnected", provider_id: provider.id },
  });
  state.POST.mockImplementation(async (path) => ({
    data: path.endsWith("/authorize")
      ? {
          attempt_id: "oauth_test",
          authorization_url:
            "https://auth.openai.com/api/accounts/authorize?state=synthetic",
          expires_at: "2099-01-01T00:00:00Z",
          method,
        }
      : { state: "connected" },
  }));
  render(
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: {
            queries: { retry: false },
            mutations: { retry: false },
          },
        })
      }
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          onSave();
        }}
      >
        <ProviderAuthorization provider={{ ...provider, type }} />
      </form>
    </QueryClientProvider>,
  );
}
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  state.writable = true;
});
it("starts workspace authorization, posts the full callback, clears secret input and reports local disconnection", async () => {
  mount();
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: "Continue with ChatGPT" }),
  );
  const input = await screen.findByLabelText("Complete callback URL");
  expect(input.getAttribute("type")).toBe("password");
  expect(input.getAttribute("placeholder")).toBe(
    "http://127.0.0.1:1456/auth/callback?code=…&state=…",
  );
  expect((input as HTMLInputElement).value).toBe("");
  expect(
    (
      screen.getByRole("button", {
        name: "Complete sign-in",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  expect(screen.getByText("Waiting for sign-in")).toBeTruthy();
  expect(screen.queryByText("Not connected")).toBeNull();
  expect(
    screen
      .getByRole("link", { name: "Continue authorization" })
      .getAttribute("target"),
  ).toBe("_blank");
  const url =
    "http://127.0.0.1:1456/auth/callback?state=synthetic&code=synthetic-code&client_id=issued";
  fireEvent.change(input, { target: { value: url } });
  state.GET.mockResolvedValue({
    data: {
      state: "connected",
      client_id: "issued",
      email: "test@example.test",
    },
  });
  await user.click(screen.getByRole("button", { name: "Complete sign-in" }));
  await waitFor(() =>
    expect(screen.queryByLabelText("Complete callback URL")).toBeNull(),
  );
  expect(state.POST.mock.calls[1][1].body).toEqual({
    attempt_id: "oauth_test",
    callback_url: url,
  });
  expect(sessionStorage.length).toBe(0);
  state.DELETE.mockResolvedValue({
    data: { local_tokens_cleared: true, revocation_confirmed: null },
  });
  await user.click(await screen.findByRole("button", { name: "Disconnect" }));
  await screen.findByText(
    "Local tokens were cleared. Manage remote access in ChatGPT settings.",
  );
});
it("submits callback Enter without saving provider edits and can cancel pending authorization", async () => {
  const onSave = vi.fn();
  mount(onSave);
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: "Continue with ChatGPT" }),
  );
  const input = await screen.findByLabelText("Complete callback URL");
  await user.click(input);
  await user.keyboard("{Enter}");
  expect(state.POST).toHaveBeenCalledTimes(1);
  expect(onSave).not.toHaveBeenCalled();
  fireEvent.change(input, {
    target: { value: "http://127.0.0.1:1456/auth/callback?code=synthetic" },
  });
  await user.keyboard("{Enter}");
  await waitFor(() => expect(state.POST).toHaveBeenCalledTimes(2));
  expect(onSave).not.toHaveBeenCalled();
  expect(state.POST.mock.calls[1][1].body.callback_url).toContain(
    "code=synthetic",
  );
  await user.click(
    await screen.findByRole("button", { name: "Continue with ChatGPT" }),
  );
  state.DELETE.mockResolvedValue({ data: { local_tokens_cleared: true } });
  await user.click(
    await screen.findByRole("button", { name: "Cancel authorization" }),
  );
  await waitFor(() =>
    expect(screen.queryByLabelText("Complete callback URL")).toBeNull(),
  );
  expect(screen.queryByText("Waiting for sign-in")).toBeNull();
  expect(screen.getByText("Not connected")).toBeTruthy();
});

it("leaves authorization metadata readable but refuses viewer actions", async () => {
  state.writable = false;
  mount();
  const button = await screen.findByRole("button", {
    name: "Continue with ChatGPT",
  });
  expect((button as HTMLButtonElement).disabled).toBe(true);
  expect(state.POST).not.toHaveBeenCalled();
});

it("uses provider-neutral authorization copy for Google AI Plan", async () => {
  mount(vi.fn(), "manual_callback", "google_ai_plan");
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Authorize" }));
  const callback = await screen.findByLabelText("Complete callback URL");
  expect(callback.getAttribute("placeholder")).toBeNull();
  expect(screen.queryByText(/ChatGPT/)).toBeNull();
});

it("clears the consumed Google callback and offers fresh consent after a partial grant", async () => {
  mount(vi.fn(), "manual_callback", "google_ai_plan");
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Authorize" }));
  const callback = await screen.findByLabelText("Complete callback URL");
  const status = {
    state: "reauthentication_required",
    message:
      "Google did not grant full access. Sign in again and approve the Gemini permission.",
  };
  state.POST.mockResolvedValueOnce({ data: status });
  state.GET.mockResolvedValue({ data: status });
  fireEvent.change(callback, {
    target: {
      value: "http://127.0.0.1:1457/oauth2callback?code=used&state=first",
    },
  });
  await user.click(screen.getByRole("button", { name: "Complete sign-in" }));
  expect(await screen.findByText(status.message)).toBeTruthy();
  expect(screen.queryByLabelText("Complete callback URL")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Sign in again" }));
  expect(state.POST.mock.calls[2][0]).toMatch(/\/authorize$/);
});
