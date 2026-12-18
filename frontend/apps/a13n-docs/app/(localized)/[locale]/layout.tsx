import {
  DocumentLayout,
  baseMetadata,
  viewport,
} from "@/components/document-layout";
import { activeLocales, defaultLocale, isLocale, messages } from "@/lib/i18n";
import { notFound } from "next/navigation";

export { viewport };
export const dynamicParams = false;

function requireLocale(value: string) {
  if (
    !isLocale(value) ||
    value === defaultLocale ||
    !activeLocales.includes(value)
  )
    notFound();
  return value;
}

export async function generateMetadata({ params }: LayoutProps<"/[locale]">) {
  const locale = requireLocale((await params).locale);
  return { ...baseMetadata, description: messages[locale].description };
}

export default async function Layout({
  children,
  params,
}: LayoutProps<"/[locale]">) {
  const locale = requireLocale((await params).locale);
  return <DocumentLayout locale={locale}>{children}</DocumentLayout>;
}
