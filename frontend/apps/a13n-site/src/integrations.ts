import "./styles/integrations.css";
import { $, $$ } from "./dom";
import { mountMarks } from "./mark";
import { mountStars } from "./stars";

mountMarks();
mountStars();

const search = $<HTMLInputElement>(".search input");
const controls = $(".controls");
const sources = $$("button[data-source]");
const modes = $$("button[data-auth]");
const servers = $$<HTMLDetailsElement>(".server").map((row) => ({
  row,
  text: [
    row.id,
    $("strong", row).textContent,
    $(".about span", row).textContent,
    row.dataset.host,
  ]
    .join(" ")
    .toLowerCase(),
}));
const hasCommunity = servers.some(
  ({ row }) => row.dataset.source === "community",
);
let source = "all";
let auth = "all";

function update(preserveAnchor = false) {
  const query = search.value.trim().toLowerCase();
  let shown = 0;
  const counts = new Map<string, number>();
  for (const { row, text } of servers) {
    const match =
      text.includes(query) && (auth === "all" || row.dataset.auth === auth);
    const kind = row.dataset.source!;
    if (match) {
      for (const key of ["all", kind])
        counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    row.hidden = !match || (source !== "all" && kind !== source);
    if (!row.hidden) shown++;
  }
  for (const button of sources) {
    const key = button.dataset.source!;
    button.setAttribute("aria-pressed", String(key === source));
    $("span", button).textContent = String(counts.get(key) ?? 0);
  }
  for (const button of modes)
    button.setAttribute("aria-pressed", String(button.dataset.auth === auth));
  $(".columns [role=status]").textContent =
    `${shown} server${shown === 1 ? "" : "s"}`;
  const emptyCommunity = source === "community" && !hasCommunity;
  $(".empty.community").hidden = !emptyCommunity;
  $(".no-results").hidden = shown > 0 || emptyCommunity;
  const url = new URL(location.href);
  if (query) url.searchParams.set("q", search.value.trim());
  else url.searchParams.delete("q");
  if (!preserveAnchor && document.getElementById(url.hash.slice(1))?.hidden)
    url.hash = "";
  if (url.href !== location.href) history.replaceState(null, "", url);
}

function reset() {
  source = auth = "all";
  search.value = "";
  update();
}

search.value = new URL(location.href).searchParams.get("q") ?? "";
search.addEventListener("input", () => update());
controls.addEventListener("click", (event) => {
  if (!(event.target instanceof Element)) return;
  const button = event.target.closest("button");
  if (!button) return;
  source = button.dataset.source ?? source;
  auth = button.dataset.auth ?? auth;
  update();
});
$(".no-results button").onclick = () => {
  reset();
  search.focus();
};
// On arrival the anchor wins over stale search terms. Later filters may hide the open row.
update(true);
controls.hidden = false;

function reveal() {
  const entry = document.getElementById(location.hash.slice(1));
  if (!(entry instanceof HTMLDetailsElement)) return;
  if (entry.hidden) reset();
  entry.open = true;
  entry.scrollIntoView({ block: "start" });
}
window.addEventListener("hashchange", reveal);
reveal();

const listing = $(".listing");
listing.addEventListener(
  "toggle",
  (event) => {
    const row = event.target;
    if (!(row instanceof HTMLDetailsElement)) return;
    const url = new URL(location.href);
    if (row.open) url.hash = row.id;
    else if (url.hash === `#${row.id}`) url.hash = "";
    if (url.href !== location.href) history.replaceState(null, "", url);
  },
  true,
);

listing.addEventListener("click", async (event) => {
  const button = event.target;
  if (!(button instanceof HTMLButtonElement) || !button.matches(".copy"))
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
