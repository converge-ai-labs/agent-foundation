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
