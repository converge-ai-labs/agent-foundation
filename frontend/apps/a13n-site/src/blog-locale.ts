const preferenceKey = "a13n:blog-locale";

export function mountBlogLocale(browser: Window) {
  const switcher =
    browser.document.querySelector<HTMLAnchorElement>("[data-blog-locale]");
  if (!switcher) return;
  const alternate = switcher.getAttribute("href")!;
  const { location, navigator } = browser;
  const destination = () => alternate + location.search + location.hash;
  const keepPosition = () => (switcher.href = destination());
  keepPosition();
  browser.addEventListener("hashchange", keepPosition);
  switcher.addEventListener("click", () => {
    keepPosition();
    try {
      browser.localStorage.setItem(preferenceKey, switcher.dataset.blogLocale!);
    } catch {
      // Storage can be disabled; the link still navigates normally.
    }
  });

  if (switcher.dataset.blogLocale !== "zh-CN" || navigator.webdriver) return;
  const preferred = navigator.languages?.[0] || navigator.language;
  if (!/^zh\b/i.test(preferred)) return;
  try {
    if (browser.localStorage.getItem(preferenceKey) !== null) return;
  } catch {
    return;
  }
  location.replace(destination());
}
