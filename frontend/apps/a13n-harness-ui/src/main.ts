import "a13n-ui/styles.css";
import "./shell/disclosure.css";
import "./shell/compact-controls.css";
import "./shell/theme.css";
import "a13n-ui/skins.css";
import { a13nLogoUrl } from "a13n-ui";
import { createElement } from "react";
import { createRoot } from "react-dom/client";
import { i18n, initI18n } from "./i18n";
import { BrowserApp } from "./app";
import { InstallProvider } from "./shell/install";
import { appearanceStore } from "./appearance/store";
import { applyDesktopChrome } from "./platform";

// Apply the same theme to startup and authenticated content, before first paint.
appearanceStore().start();

applyDesktopChrome(document.documentElement);

document.querySelector<HTMLLinkElement>("#a13n-favicon")!.href = a13nLogoUrl;

await initI18n();
document.documentElement.lang = i18n.resolvedLanguage ?? "en";

const root = document.querySelector<HTMLElement>("#app");
if (root === null) throw new Error("Harness UI WebUI root element is missing");
createRoot(root).render(
  createElement(InstallProvider, { children: createElement(BrowserApp) }),
);
