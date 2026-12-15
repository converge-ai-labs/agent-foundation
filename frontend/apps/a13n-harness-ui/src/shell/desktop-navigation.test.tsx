// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { BrowserRouter, Link, useLocation } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { i18n } from "../i18n";
import { DesktopNavigation } from "./desktop-navigation";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function Workbench() {
  const { pathname } = useLocation();
  return (
    <>
      <DesktopNavigation />
      <Link to="/inbox">Inbox</Link>
      <Link to="/settings">Settings</Link>
      <output>{pathname}</output>
    </>
  );
}

it("traverses workbench routes and discards the forward branch after a new visit", async () => {
  await i18n.changeLanguage("en");
  // Unit files share jsdom. Start at the end of its existing history, with a
  // matching router index so earlier files do not look like forward entries.
  window.history.pushState(null, "", "/");
  window.history.replaceState({ idx: window.history.length - 1 }, "", "/");
  render(
    <BrowserRouter>
      <Workbench />
    </BrowserRouter>,
  );
  const back = screen.getByRole("button", { name: "Back" });
  const forward = screen.getByRole("button", { name: "Forward" });
  expect(forward.hasAttribute("disabled")).toBe(true);
  fireEvent.click(screen.getByText("Inbox"));
  await screen.findByText("/inbox");
  fireEvent.click(back);
  await screen.findByText("/");
  fireEvent.click(forward);
  await screen.findByText("/inbox");
  fireEvent.click(back);
  await screen.findByText("/");
  fireEvent.click(screen.getByText("Settings"));
  await screen.findByText("/settings");
  await waitFor(() => expect(forward.hasAttribute("disabled")).toBe(true));
});

it("prefers the navigation API over joint history entries", async () => {
  await i18n.changeLanguage("en");
  vi.stubGlobal("navigation", undefined);
  const history = window.history;
  vi.spyOn(history, "length", "get").mockReturnValue(3);
  vi.spyOn(history, "state", "get").mockReturnValue({ idx: 0 });
  const controls = () => (
    <BrowserRouter>
      <DesktopNavigation />
    </BrowserRouter>
  );
  const { rerender } = render(controls());
  const back = screen.getByRole("button", { name: "Back" });
  const forward = screen.getByRole("button", { name: "Forward" });
  expect(back.hasAttribute("disabled")).toBe(true);
  expect(forward.hasAttribute("disabled")).toBe(false);
  vi.stubGlobal("navigation", { canGoBack: true, canGoForward: false });
  rerender(controls());
  expect(back.hasAttribute("disabled")).toBe(false);
  expect(forward.hasAttribute("disabled")).toBe(true);
});

it("traverses top-level routes via the navigation API past embedded iframe history", async () => {
  await i18n.changeLanguage("en");
  const nativeReplaceState = window.history.replaceState.bind(window.history);
  nativeReplaceState({ idx: 0 }, "", "/");

  type JointEntry =
    | { target: "workbench"; url: string; state: unknown }
    | { target: "embedded"; url: string };

  const jointEntries: JointEntry[] = [
    { target: "workbench", url: "/", state: { idx: 0 } },
  ];
  let jointIndex = 0;

  const workbenchPositions = () =>
    jointEntries.reduce<number[]>((positions, entry, index) => {
      if (entry.target === "workbench") positions.push(index);
      return positions;
    }, []);

  const currentWorkbenchOrder = () => {
    const positions = workbenchPositions();
    let active = 0;
    for (let i = 0; i < positions.length; i += 1) {
      if (positions[i]! <= jointIndex) active = i;
    }
    return { positions, active };
  };

  vi.spyOn(window.history, "pushState").mockImplementation(
    (state: unknown, _unused: string, url?: string | URL | null) => {
      const nextUrl = String(url ?? window.location.pathname);
      jointEntries.splice(jointIndex + 1);
      jointEntries.push({ target: "workbench", url: nextUrl, state });
      jointIndex = jointEntries.length - 1;
      nativeReplaceState(state, "", nextUrl);
    },
  );
  vi.spyOn(window.history, "replaceState").mockImplementation(
    (state: unknown, _unused: string, url?: string | URL | null) => {
      const nextUrl = String(url ?? window.location.pathname);
      const { positions, active } = currentWorkbenchOrder();
      jointEntries[positions[active]!] = {
        target: "workbench",
        url: nextUrl,
        state,
      };
      nativeReplaceState(state, "", nextUrl);
    },
  );
  const goSpy = vi.spyOn(window.history, "go").mockImplementation((delta) => {
    const step = delta ?? 0;
    const nextIndex = jointIndex + step;
    if (nextIndex < 0 || nextIndex >= jointEntries.length) return;
    jointIndex = nextIndex;
    const entry = jointEntries[jointIndex]!;
    if (entry.target === "workbench") {
      nativeReplaceState(entry.state, "", entry.url);
      window.dispatchEvent(
        new PopStateEvent("popstate", { state: entry.state }),
      );
    }
  });

  const pushEmbeddedEntry = (url: string) => {
    jointEntries.splice(jointIndex + 1);
    jointEntries.push({ target: "embedded", url });
    jointIndex = jointEntries.length - 1;
  };

  const traverseWorkbench = (step: -1 | 1) => {
    const { positions, active } = currentWorkbenchOrder();
    const targetJointIndex = positions[active + step];
    if (targetJointIndex === undefined) {
      return {
        committed: Promise.reject(new DOMException("Aborted", "AbortError")),
        finished: Promise.reject(new DOMException("Aborted", "AbortError")),
      };
    }
    jointIndex = targetJointIndex;
    const entry = jointEntries[targetJointIndex];
    if (entry?.target === "workbench") {
      nativeReplaceState(entry.state, "", entry.url);
      window.dispatchEvent(
        new PopStateEvent("popstate", { state: entry.state }),
      );
    }
    return {
      committed: Promise.resolve(),
      finished: Promise.resolve(),
    };
  };

  vi.stubGlobal("navigation", {
    get canGoBack() {
      return currentWorkbenchOrder().active > 0;
    },
    get canGoForward() {
      const { positions, active } = currentWorkbenchOrder();
      return active < positions.length - 1;
    },
    back: () => traverseWorkbench(-1),
    forward: () => traverseWorkbench(1),
  });

  render(
    <BrowserRouter>
      <Workbench />
    </BrowserRouter>,
  );
  const back = screen.getByRole("button", { name: "Back" });
  const forward = screen.getByRole("button", { name: "Forward" });
  expect(back.hasAttribute("disabled")).toBe(true);
  expect(forward.hasAttribute("disabled")).toBe(true);

  // Embedded MCP App pushes internal history on "/", then the workbench navigates to "/inbox"
  // where another embedded view pushes two internal steps. Joint history(-1/+1) would land on
  // embedded entries instead of changing the top-level workbench route.
  pushEmbeddedEntry("/embed#home-detail");
  fireEvent.click(screen.getByText("Inbox"));
  await screen.findByText("/inbox");
  pushEmbeddedEntry("/embed#inbox-1");
  pushEmbeddedEntry("/embed#inbox-2");

  expect(back.hasAttribute("disabled")).toBe(false);
  expect(forward.hasAttribute("disabled")).toBe(true);

  fireEvent.click(back);
  await screen.findByText("/");
  expect(back.hasAttribute("disabled")).toBe(true);
  expect(forward.hasAttribute("disabled")).toBe(false);

  fireEvent.click(forward);
  await screen.findByText("/inbox");
  expect(back.hasAttribute("disabled")).toBe(false);
  expect(forward.hasAttribute("disabled")).toBe(true);
  expect(goSpy).not.toHaveBeenCalled();
});
