import { CodeIcon } from "@phosphor-icons/react";
import { Button } from "a13n-ui";
import { renderDiagram } from "a13n-ui/mermaid-render";
import { readSkinDiagramTheme } from "a13n-ui/themes";
import {
  useEffect,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { useTranslation } from "react-i18next";
import { CodeBlock } from "./forms/code-block";
import styles from "./markdown.module.css";

function subscribeTheme(onChange: () => void) {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "data-skin"],
  });
  return () => observer.disconnect();
}
const themeSnapshot = () =>
  `${document.documentElement.classList.contains("dark") ? "1" : "0"}:${document.documentElement.dataset.skin ?? ""}`;

export function MarkdownDiagram({
  source,
  children,
}: {
  source: string;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const snapshot = useSyncExternalStore(
    subscribeTheme,
    themeSnapshot,
    () => "0:",
  );
  const dark = snapshot.startsWith("1:");
  const skin = snapshot.slice(2);
  const [showSource, setShowSource] = useState(false);
  const [result, setResult] = useState<{
    source: string;
    preview: Awaited<ReturnType<typeof renderDiagram>>;
  }>();
  useEffect(() => {
    let live = true;
    const variables = skin ? readSkinDiagramTheme() : undefined;
    const request = variables
      ? renderDiagram(source, dark, variables)
      : renderDiagram(source, dark);
    void request.then((preview) => {
      if (live) setResult({ source, preview });
    });
    return () => {
      live = false;
    };
  }, [source, dark, skin]);

  // Preserve the old theme's image while recoloring, never an earlier source.
  const current = result?.source === source ? result.preview : undefined;
  const src = current?.src;
  const label = t("Mermaid diagram");
  const sourceLabel = t("Diagram source");
  return (
    <CodeBlock
      copyLabel={t("Copy diagram source")}
      sourceLabel={sourceLabel}
      hideSource={!!src && !showSource}
      actions={
        src && (
          <Button
            variant="ghost"
            size="sm"
            aria-pressed={showSource}
            onClick={() => setShowSource((shown) => !shown)}
          >
            <CodeIcon aria-hidden="true" />
            {sourceLabel}
          </Button>
        )
      }
      preview={
        src ? (
          !showSource && (
            <div
              className={`${styles.diagramCanvas} a13n-scrollbar`}
              role="region"
              aria-label={label}
              tabIndex={0}
            >
              <img src={src} alt={label} />
            </div>
          )
        ) : (
          <p className={styles.diagramStatus} role="status">
            {current?.reason ? t(current.reason) : t("Rendering diagram…")}
          </p>
        )
      }
    >
      {children}
    </CodeBlock>
  );
}
