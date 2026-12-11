import { afterEach, expect, it, vi } from "vitest";
import { useSignOut } from "./sign-out";

const { logout, navigate } = vi.hoisted(() => ({
  logout:
    vi.fn<(onEnded?: (url?: string) => void) => Promise<string | undefined>>(),
  navigate: vi.fn(),
}));
vi.mock("./context", () => ({ useAuth: () => ({ logout }) }));
vi.mock("react-router", () => ({ useNavigate: () => navigate }));
vi.mock("@tanstack/react-query", () => ({
  useMutation: ({ mutationFn }: { mutationFn: () => Promise<unknown> }) => ({
    mutateAsync: mutationFn,
  }),
}));
afterEach(() => {
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

it.each([
  { url: undefined, callsOnEnded: true },
  { url: "https://identity.example.test/logout", callsOnEnded: true },
  { url: undefined, callsOnEnded: false },
  { url: "https://identity.example.test/logout", callsOnEnded: false },
])(
  "opens the logout destination once ($url, callback: $callsOnEnded)",
  async ({ url, callsOnEnded }) => {
    const assign = vi.fn();
    vi.stubGlobal("window", { location: { assign } });
    logout.mockImplementation(async (onEnded) => {
      if (callsOnEnded) {
        onEnded?.(url);
        expect(url ? assign : navigate).toHaveBeenCalledOnce();
      }
      return url;
    });
    await useSignOut().mutateAsync();
    if (url) {
      expect(assign).toHaveBeenCalledExactlyOnceWith(url);
      expect(navigate).not.toHaveBeenCalled();
    } else {
      expect(assign).not.toHaveBeenCalled();
      expect(navigate).toHaveBeenCalledExactlyOnceWith("/login", {
        replace: true,
      });
    }
  },
);

it("does not navigate when sign-out fails", async () => {
  const assign = vi.fn();
  vi.stubGlobal("window", { location: { assign } });
  logout.mockRejectedValue(new Error("offline"));
  await expect(useSignOut().mutateAsync()).rejects.toThrow("offline");
  expect(assign).not.toHaveBeenCalled();
  expect(navigate).not.toHaveBeenCalled();
});
