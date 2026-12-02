import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ModelInformation } from "./model-information";
import { characteristicsDefaults } from "./model-characteristics";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
afterEach(cleanup);

it("edits native YouTube URL support without enabling video files", () => {
  const onChange = vi.fn();
  render(<ModelInformation value={{ capabilities: [] }} onChange={onChange} />);
  fireEvent.click(screen.getByRole("switch", { name: "YouTube URLs" }));
  expect(onChange).toHaveBeenCalledWith({
    capabilities: [],
    url_input: { video: ["youtube"] },
  });
  expect(
    screen
      .getByRole("switch", { name: "Video files" })
      .getAttribute("aria-checked"),
  ).toBe("false");
});

it("lets readers opt in to PDF support without rewriting other facts", () => {
  const facts = {
    capabilities: ["image_understanding", "document_understanding"],
    context_window_tokens: 1050000,
  };
  const onChange = vi.fn();
  render(
    <ModelInformation
      value={characteristicsDefaults(facts)}
      onChange={onChange}
    />,
  );
  fireEvent.click(screen.getByRole("switch", { name: "PDF documents" }));
  expect(onChange).toHaveBeenCalledWith(facts);
});
