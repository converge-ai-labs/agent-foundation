// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { LanguageChoice, LanguageProvider } from "../i18n/language";
import { i18n } from "../i18n";
import { ToolCall } from "./tool-call";
import type { ToolView } from "./tool-presentation";

beforeEach(() => {
  vi.spyOn(navigator, "languages", "get").mockReturnValue(["en-US"]);
});
afterEach(async () => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
  await i18n.changeLanguage("en");
});

async function language(name: string) {
  await userEvent.click(screen.getByRole("combobox"));
  await userEvent.click(await screen.findByRole("option", { name }));
}

function show(children: React.ReactNode) {
  render(
    <LanguageProvider>
      <LanguageChoice />
      <MemoryRouter>{children}</MemoryRouter>
    </LanguageProvider>,
  );
}

const completed = (
  id: string,
  name: string,
  input: unknown,
  result: unknown,
): ToolView => ({
  id,
  name,
  input,
  result,
  inputComplete: true,
  stopped: true,
});

it("translates a tool call and its details while keeping paths and recorded content", async () => {
  show(
    <ToolCall
      tool={completed(
        "read",
        "view",
        { file_path: "src/app.tsx" },
        {
          content: "export default null;\n",
        },
      )}
    />,
  );
  const disclosure = screen.getByRole("button", { name: "Read src/app.tsx" });
  fireEvent.click(disclosure);
  expect(screen.getByLabelText("Read content")).toBeTruthy();
  expect(screen.getByText("Input & result")).toBeTruthy();
  await language("简体中文");
  expect(await screen.findByRole("button", { name: "读取 src/app.tsx" })).toBe(
    disclosure,
  );
  expect(disclosure.getAttribute("aria-expanded")).toBe("true");
  expect(screen.getByText("src/app.tsx")).toBeTruthy();
  const content = screen.getByLabelText("读取的内容");
  expect(content.textContent).toContain("export default null;");
  expect(screen.getByRole("button", { name: "复制读取的内容" })).toBeTruthy();
  expect(screen.getByText("输入与结果")).toBeTruthy();
});
