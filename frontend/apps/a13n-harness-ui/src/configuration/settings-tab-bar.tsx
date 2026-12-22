import { Link, useLocation } from "react-router";
import { useTranslation } from "../i18n";
import { resolveSettingsTab, type SettingsTabSection } from "./settings-tabs";
import layout from "./settings.module.css";

export function useSettingsTab(section: SettingsTabSection) {
  return resolveSettingsTab(section, useLocation());
}

export function SettingsTabBar({
  section,
  activeTab,
  className = layout.tabs,
}: {
  section: SettingsTabSection;
  activeTab: string;
  className?: string;
}) {
  const { t } = useTranslation();
  return (
    <nav
      className={`${layout.pageTabs} ${className} a13n-scrollbar`}
      aria-label={t(section.label)}
    >
      {section.tabs.map(({ key, label, to }) => (
        <Link
          key={key}
          to={to}
          aria-current={activeTab === key ? "page" : undefined}
        >
          {t(label)}
        </Link>
      ))}
    </nav>
  );
}
