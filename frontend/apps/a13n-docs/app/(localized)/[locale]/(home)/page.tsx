import { pageMetadata } from "@/components/documentation-page";
import { HomePage } from "@/components/home-page";
import { activeLocales, defaultLocale, isLocale } from "@/lib/i18n";
import { source } from "@/lib/source";
import { notFound } from "next/navigation";

export const dynamicParams = false;
export function generateStaticParams() {
  return activeLocales
    .filter((locale) => locale !== defaultLocale && source.getPage([], locale))
    .map((locale) => ({ locale }));
}

export async function generateMetadata({ params }: PageProps<"/[locale]">) {
  const { locale } = await params;
  if (!isLocale(locale)) notFound();
  return pageMetadata([], locale);
}

export default async function Page({ params }: PageProps<"/[locale]">) {
  const { locale } = await params;
  if (!isLocale(locale)) notFound();
  return <HomePage locale={locale} />;
}
