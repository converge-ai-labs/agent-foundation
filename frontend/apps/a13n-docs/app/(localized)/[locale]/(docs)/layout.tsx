import { DocsShell } from "@/components/docs-shell";
import { isLocale } from "@/lib/i18n";
import { notFound } from "next/navigation";

export default async function Layout({
  children,
  params,
}: LayoutProps<"/[locale]">) {
  const { locale } = await params;
  if (!isLocale(locale)) notFound();
  return <DocsShell locale={locale}>{children}</DocsShell>;
}
