import { $ } from "./dom";
import { mountMarks } from "./mark";
import { mountStars } from "./stars";

export function mountGuideChrome() {
  mountMarks();
  mountStars();
  document.addEventListener("click", async (event) => {
    const button = event.target;
    if (
      !(button instanceof HTMLButtonElement) ||
      !button.matches(".snippet .copy")
    )
      return;
    const snippet = button.closest(".snippet")!;
    const format = snippet.querySelector<HTMLInputElement>("input:checked");
    const code = $(
      format ? `[data-format="${format.value}"] code` : "code",
      snippet,
    );
    button.disabled = true;
    try {
      await navigator.clipboard.writeText(code.textContent!);
      button.textContent = "Copied";
    } catch {
      window.getSelection()?.selectAllChildren(code);
      button.textContent = "Selected";
    }
    // A newly selected format has not been copied yet.
    const reset = () => {
      clearTimeout(timeout);
      snippet.removeEventListener("change", reset);
      button.textContent = "Copy";
      button.disabled = false;
    };
    const timeout = setTimeout(reset, 1500);
    if (format && !format.checked) reset();
    else if (format) snippet.addEventListener("change", reset);
  });
}
