import { render } from "@testing-library/react";
import { expect, it, vi } from "vitest";

it("keeps React's missing-key validation enabled", () => {
  const error = vi.spyOn(console, "error").mockImplementation(() => {});
  function UnkeyedTestList() {
    return (
      <ul>
        {["one", "two"].map((label) => (
          <li>{label}</li>
        ))}
      </ul>
    );
  }
  try {
    render(<UnkeyedTestList />);
    expect(error).toHaveBeenCalledWith(
      expect.stringContaining('unique "key" prop'),
      expect.anything(),
      expect.anything(),
    );
  } finally {
    error.mockRestore();
  }
});

it("includes runtime CSS and handles hidden elements without a stylesheet", () => {
  const dialog = document.createElement("dialog");
  const hidden = document.createElement("div");
  hidden.setAttribute("hidden", "");
  const element = document.createElement("div");
  element.className = "computed-style-regression";
  const style = document.createElement("style");
  style.textContent = ".computed-style-regression { visibility: hidden; }";
  document.body.append(dialog, hidden, element);
  try {
    expect(getComputedStyle(dialog).display).toBe("none");
    dialog.setAttribute("open", "");
    expect(getComputedStyle(dialog).display).not.toBe("none");
    expect(getComputedStyle(hidden).display).toBe("none");
    document.head.append(style);
    expect(getComputedStyle(element).visibility).toBe("hidden");
  } finally {
    dialog.remove();
    hidden.remove();
    element.remove();
    style.remove();
  }
});
