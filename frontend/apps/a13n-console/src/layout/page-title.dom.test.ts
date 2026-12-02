// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, renderHook } from "@testing-library/react";
import { createElement } from "react";
import { MemoryRouter } from "react-router";
import { sectionName, usePageTitle } from "./page-title";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { resolvedLanguage: "en" },
  }),
}));
afterEach(cleanup);

it("uses the most specific section in the browser tab", () => {
  renderHook(() => usePageTitle("Product lab"), {
    wrapper: ({ children }) =>
      createElement(
        MemoryRouter,
        { initialEntries: ["/workspace/design/settings/members"] },
        children,
      ),
  });
  expect(document.title).toBe("Members");
});

it("names the settings section a reader is on", () => {
  expect(sectionName("/workspace/design/settings/members")).toBe("Members");
  expect(sectionName("/settings/profile")).toBe("Profile");
  expect(sectionName("/organization/settings/workspaces")).toBe("Workspaces");
  expect(sectionName("/workspace/design/agents")).toBeUndefined();
  expect(sectionName("/workspace/design/settings/nowhere")).toBeUndefined();
});
