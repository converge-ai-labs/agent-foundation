import {
  DocumentationPage,
  pageMetadata,
  pageParams,
} from "@/components/documentation-page";
import { activeLocales, defaultLocale, isLocale } from "@/lib/i18n";
import { notFound } from "next/navigation";

export const dynamicParams = false;
export function generateStaticParams() {
  return activeLocales
    .filter((locale) => locale !== defaultLocale)
    .flatMap((locale) =>
      pageParams(locale).map(({ slug }) => ({ locale, slug })),
    );
}

export async function generateMetadata({
  params,
}: PageProps<"/[locale]/[...slug]">) {
  const { locale, slug } = await params;
  if (!isLocale(locale)) notFound();
  return pageMetadata(slug, locale);
}

export default async function Page({
  params,
}: PageProps<"/[locale]/[...slug]">) {
  const { locale, slug } = await params;
  if (!isLocale(locale)) notFound();
  return <DocumentationPage locale={locale} slug={slug} />;
}
