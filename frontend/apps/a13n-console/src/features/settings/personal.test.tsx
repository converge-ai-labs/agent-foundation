// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  MemoryRouter,
  Route,
  Routes,
  useLocation,
  useNavigationType,
} from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { PersonalSettings } from "./personal";

const mocks = vi.hoisted(() => ({
  GET: vi.fn(),
  DELETE: vi.fn(),
  forgetSession: vi.fn(),
}));
vi.mock("../../auth/context", () => ({
  useClient: () => ({ http: mocks }),
  useAuth: () => ({ forgetSession: mocks.forgetSession }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { resolvedLanguage: "en" },
  }),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

function SignInDestination() {
  const { pathname, state } = useLocation();
  return (
    <h1>{`${pathname} ${useNavigationType()} ${JSON.stringify(state)}`}</h1>
  );
}

it.each([true, false])(
  "revokes a browser session (current: %s)",
  async (current) => {
    mocks.GET.mockResolvedValueOnce({
      data: {
        items: [
          {
            id: "tok_test",
            current,
            created_at: "2026-09-24T10:00:00Z",
            expires_at: "2026-09-25T10:00:00Z",
          },
        ],
      },
    }).mockResolvedValue({ data: { items: [] } });
    mocks.DELETE.mockResolvedValue({
      response: new Response(null, { status: 204 }),
    });
    const cache = new QueryClient();
    cache.setQueryData(["unrelated"], "keep");
    render(
      <QueryClientProvider client={cache}>
        <MemoryRouter initialEntries={["/settings/sessions"]}>
          <Routes>
            <Route path="/settings/:section" element={<PersonalSettings />} />
            <Route path="/login" element={<SignInDestination />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const user = userEvent.setup();
    await user.click(
      await screen.findByRole("button", { name: "Session actions" }),
    );
    await user.click(await screen.findByRole("menuitem", { name: "Revoke" }));
    await user.click(
      await screen.findByRole("button", { name: "Revoke session" }),
    );
    await waitFor(() => expect(mocks.DELETE).toHaveBeenCalledOnce());
    if (current) {
      expect(
        await screen.findByRole("heading", { name: "/login REPLACE null" }),
      ).toBeTruthy();
      expect(mocks.forgetSession).toHaveBeenCalledOnce();
      expect(mocks.GET).toHaveBeenCalledOnce();
    } else {
      expect(await screen.findByText("No active sessions")).toBeTruthy();
      expect(mocks.forgetSession).not.toHaveBeenCalled();
      expect(mocks.GET).toHaveBeenCalledTimes(2);
    }
    expect(cache.getQueryState(["unrelated"])?.isInvalidated).toBe(false);
  },
);
