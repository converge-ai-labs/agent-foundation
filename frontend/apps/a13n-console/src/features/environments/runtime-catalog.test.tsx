import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import "../../i18n";
import styles from "./environments.module.css";
import { EnvironmentRuntimeCatalog } from "./runtime-catalog";

const definitions = [
  { type: "cloudflare", display_name: "Cloudflare Containers" },
  { type: "e2b", display_name: "E2B" },
];

it("keeps each check slot mounted as selection moves between runtimes", () => {
  const onChoose = vi.fn();
  const catalog = (selected?: string) => (
    <EnvironmentRuntimeCatalog
      definitions={definitions}
      onChoose={onChoose}
      selected={selected}
    />
  );
  const { rerender } = render(catalog(""));
  const cloudflare = screen.getByRole("button", {
    name: "Cloudflare Containers",
  });
  const e2b = screen.getByRole("button", { name: "E2B" });
  const check = (button: HTMLElement) =>
    button.querySelector(`.${styles.runtimeCheck}`);
  const cloudflareSlot = check(cloudflare);
  const e2bSlot = check(e2b);
  expect(cloudflareSlot).not.toBeNull();
  expect(e2bSlot).not.toBeNull();
  expect(cloudflare.getAttribute("aria-pressed")).toBe("false");

  rerender(catalog("cloudflare"));
  expect(cloudflare.getAttribute("aria-pressed")).toBe("true");
  expect(check(cloudflare)).toBe(cloudflareSlot);
  expect(check(e2b)).toBe(e2bSlot);

  rerender(catalog("e2b"));
  expect(cloudflare.getAttribute("aria-pressed")).toBe("false");
  expect(e2b.getAttribute("aria-pressed")).toBe("true");
  expect(check(cloudflare)).toBe(cloudflareSlot);
  expect(check(e2b)).toBe(e2bSlot);

  rerender(catalog());
  expect(cloudflare.hasAttribute("aria-pressed")).toBe(false);
  expect(check(cloudflare)).toBeNull();
  expect(check(e2b)).toBeNull();
});
