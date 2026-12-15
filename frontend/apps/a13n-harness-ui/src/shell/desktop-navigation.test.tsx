// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { BrowserRouter, Link, useLocation } from "react-router";
import { afterEach, expect, it } from "vitest";
import { i18n } from "../i18n";
import { DesktopNavigation } from "./desktop-navigation";

afterEach(cleanup);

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
  render(
    <BrowserRouter>
      <Workbench />
    </BrowserRouter>,
  );
  const back = screen.getByRole("button", { name: "Back" });
  const forward = screen.getByRole("button", { name: "Forward" });
  expect(back.hasAttribute("disabled")).toBe(true);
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
