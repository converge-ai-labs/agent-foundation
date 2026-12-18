import { createFromSource } from "fumadocs-core/search/server";
import { activeLocales, isLocale } from "@/lib/i18n";
import { source } from "@/lib/source";
import { notFound } from "next/navigation";

export const dynamicParams = false;
export const revalidate = false;

export function generateStaticParams() {
  return activeLocales
    .filter((locale) => source.getPages(locale).length > 0)
    .map((locale) => ({ locale }));
}

export async function GET(
  _request: Request,
  { params }: RouteContext<"/api/search/[locale]">,
) {
  const { locale } = await params;
  if (!isLocale(locale) || !activeLocales.includes(locale)) notFound();
  const search = createFromSource(
    {
      ...source,
      _i18n: undefined,
      getPages: () => source.getPages(locale),
    },
    { sort: { enabled: false } },
  );
  return search.staticGET();
}
