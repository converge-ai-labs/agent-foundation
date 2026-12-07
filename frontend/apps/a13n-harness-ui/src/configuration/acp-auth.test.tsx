// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { AcpAuth } from "./acp-auth";

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock("../transport/context", () => ({
  useTransport: () => ({ client: { POST: post, GET: vi.fn() } }),
}));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

function mount(availability: "installed" | "npx_fallback") {
  const onReady = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <AcpAuth
          candidate={{ preset: "claude_code" }}
          preset={{ id: "claude_code", name: "Claude Code", availability }}
          onReady={onReady}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return onReady;
}

it("does not launch npx before an explicit check and aborts that check", async () => {
  let signal: AbortSignal | undefined;
  post.mockImplementation((_path, options) => {
    signal = options.signal;
    return new Promise(() => {});
  });
  mount("npx_fallback");
  expect(screen.getByText(/download the adapter with npx/)).toBeTruthy();
  expect(post).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Check connection" }));
  fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
  expect(signal?.aborted).toBe(true);
  expect(screen.getByText(/Stopped waiting/)).toBeTruthy();
  expect(post).toHaveBeenCalledTimes(1);
  expect(post.mock.calls[0][1].body).toMatchObject({ installed_only: false });
});

it("does not allow continuing with a previously ready result after a failed recheck", async () => {
  post
    .mockResolvedValueOnce({ data: { state: "ready" } })
    .mockRejectedValue(new Error("Launch failed"));
  const onReady = mount("installed");
  await screen.findByText("Ready");
  expect(post.mock.calls[0][1].body).toMatchObject({ installed_only: true });
  expect(onReady).toHaveBeenLastCalledWith(true, false);
  fireEvent.click(screen.getByRole("button", { name: "Check again" }));
  await screen.findByText("Launch failed");
  expect(onReady).toHaveBeenLastCalledWith(false, false);
  expect(screen.queryByText("Ready")).toBeNull();
});

it("aborts a pending login and does not automatically run a new check", async () => {
  let signal: AbortSignal | undefined;
  post.mockResolvedValueOnce({
    data: {
      state: "auth_required",
      methods: [{ id: "agent", name: "Sign-in", kind: "agent" }],
    },
  });
  post.mockImplementation((_path, options) => {
    signal = options.signal;
    return new Promise((_resolve, reject) => {
      signal!.addEventListener("abort", () =>
        reject(new DOMException("Aborted", "AbortError")),
      );
    });
  });
  const onReady = mount("installed");
  fireEvent.click(await screen.findByRole("button", { name: "Log in" }));
  fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
  expect(signal?.aborted).toBe(true);
  await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(false, false));
  expect(post).toHaveBeenCalledTimes(2);
});

it("does not reuse Ready after cancelling a re-authentication and reopening Settings", async () => {
  const queries = new QueryClient();
  const optionsKey = ["acp-agent-options", "settings", "claude", "revision"];
  queries.setQueryData(optionsKey, { options: [] });
  post.mockResolvedValueOnce({
    data: {
      state: "ready",
      methods: [{ id: "agent", name: "Sign-in", kind: "agent" }],
    },
  });
  post.mockImplementationOnce(
    (_path, options) =>
      new Promise((_resolve, reject) => {
        options.signal.addEventListener("abort", () =>
          reject(new DOMException("Aborted", "AbortError")),
        );
      }),
  );
  const open = () =>
    render(
      <QueryClientProvider client={queries}>
        <MemoryRouter>
          <AcpAuth
            agentId="claude"
            preset={{
              id: "claude_code",
              name: "Claude Code",
              availability: "npx_fallback",
            }}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
  const view = open();
  fireEvent.click(screen.getByRole("button", { name: "Check connection" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Re-authenticate" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
  fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
  await waitFor(() =>
    expect(queries.getQueryState(optionsKey)?.isInvalidated).toBe(true),
  );
  view.unmount();
  open();
  expect(screen.queryByText("Ready")).toBeNull();
  expect(screen.getByRole("button", { name: "Check connection" })).toBeTruthy();
  expect(post).toHaveBeenCalledTimes(2);
});
