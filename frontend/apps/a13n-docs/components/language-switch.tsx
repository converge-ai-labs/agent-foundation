"use client";

import { CaretDown, Translate } from "@phosphor-icons/react/dist/ssr";
import {
  Menu,
  MenuPopup,
  MenuRadioGroup,
  MenuRadioItem,
  MenuTrigger,
} from "a13n-ui";
import { createContext, useContext, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import {
  defaultLocale,
  languages,
  localeUrl,
  messages,
  type Locale,
} from "@/lib/i18n";
import { useLocale } from "./provider";

type PageLanguages = {
  home: string;
  availability: { common: Locale[]; exceptions: Record<string, Locale[]> };
  homePage?: boolean;
};
const languagesContext = createContext<PageLanguages>({
  home: "/",
  availability: { common: [], exceptions: {} },
});

export function PageLanguagesProvider({
  children,
  ...value
}: PageLanguages & { children: ReactNode }) {
  return (
    <languagesContext.Provider value={value}>
      {children}
    </languagesContext.Provider>
  );
}

export function usePageLanguages() {
  return useContext(languagesContext);
}

export function LanguageSwitch() {
  const { availability, homePage } = usePageLanguages();
  const pathname = usePathname();
  const path = homePage
    ? "/"
    : localeUrl(pathname, defaultLocale).replace(/\/$/, "") || "/";
  const available = availability.exceptions[path] ?? availability.common;
  const locale = useLocale();
  const router = useRouter();
  const current = languages[locale];

  if (available.length < 2) return null;

  return (
    <Menu>
      <MenuTrigger
        aria-label={`${messages[locale].language} · ${current.label}`}
        className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2 text-[13px] text-fd-muted-foreground transition-colors duration-150 hover:bg-fd-accent hover:text-fd-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-fd-ring data-popup-open:bg-fd-accent data-popup-open:text-fd-foreground max-[360px]:w-8 max-[360px]:justify-center max-[360px]:gap-0 max-[360px]:px-0"
      >
        <Translate className="size-[18px]" aria-hidden="true" />
        <span className="max-sm:hidden">{current.label}</span>
        <span className="max-[360px]:hidden sm:hidden">{current.compact}</span>
        <CaretDown
          className="size-3 text-fd-muted-foreground max-[360px]:hidden"
          aria-hidden="true"
        />
      </MenuTrigger>
      <MenuPopup align="end" sideOffset={8} className="min-w-36">
        <MenuRadioGroup
          aria-label={messages[locale].language}
          value={locale}
          onValueChange={(value) => {
            const next = available.find((candidate) => candidate === value);
            if (!next || next === locale) return;
            const url = localeUrl(path, next);
            router.push(
              `${url}${window.location.search}${window.location.hash}`,
            );
          }}
        >
          {available.map((value) => (
            <MenuRadioItem
              key={value}
              value={value}
              closeOnClick
              className="min-h-10 cursor-pointer rounded-lg text-[13px] sm:min-h-10 sm:text-[13px] data-checked:bg-accent data-checked:font-medium"
            >
              <span lang={value}>{languages[value].label}</span>
            </MenuRadioItem>
          ))}
        </MenuRadioGroup>
      </MenuPopup>
    </Menu>
  );
}
