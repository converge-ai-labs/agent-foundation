import { matchingLocale } from "./locales.ts";

const preferenceKey = "a13n:blog-locale";

export function mountBlogLocale(browser: Window) {
  const switcher =
    browser.document.querySelector<HTMLDetailsElement>(".locale-switch");
  if (!switcher) return;
  const links = Array.from(
    switcher.querySelectorAll<HTMLAnchorElement>("[data-blog-locale]"),
  );
  const { location, navigator } = browser;

  for (const link of links) {
    const alternate = link.getAttribute("href")!;
    const keepPosition = () =>
      (link.href = alternate + location.search + location.hash);
    keepPosition();
    browser.addEventListener("hashchange", keepPosition);
    link.addEventListener("click", () => {
      keepPosition();
      try {
        browser.localStorage.setItem(preferenceKey, link.dataset.blogLocale!);
      } catch {
        // Storage can be disabled; the link still navigates normally.
      }
    });
  }

  if (browser.document.documentElement.lang !== "en" || navigator.webdriver)
    return;
  const preferred = navigator.languages?.[0] || navigator.language;
  const edition =
    matchingLocale(preferred) ??
    matchingLocale(preferred.split("-")[0]) ??
    (/^zh\b/i.test(preferred)
      ? "zh-CN"
      : /^pt\b/i.test(preferred)
        ? "pt-BR"
        : undefined);
  const link = links.find((link) => link.dataset.blogLocale === edition);
  if (!link) return;
  try {
    if (browser.localStorage.getItem(preferenceKey) === null)
      location.replace(link.href);
  } catch {
    // With storage disabled, leave the current edition open.
  }
}
