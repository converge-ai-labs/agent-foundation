import { publishedUrl } from "@/lib/source";
import Link from "next/link";
import type { ReactNode } from "react";
import { brands } from "a13n-ui/brand/brands";
import { markGeometry } from "a13n-ui/brand/mark";
import { type Locale } from "@/lib/i18n";
import styles from "./provider-map.module.css";

type Box = readonly [x: number, y: number, width: number, height: number];
type Entry = readonly [label: string, brand: string, href?: string];
type RegionName = "models" | "connections" | "environments" | "web";
type Region = {
  name: RegionName;
  href: string;
  box: Box;
  columns: number;
  path: string;
  ports: readonly (readonly [number, number])[];
  entries: readonly Entry[];
};

const modelGuide = "/a13n-service/model-providers#model-providers";
const connectionGuide = "/a13n-service/tools#connections";
const environmentGuide = "/environments/providers";
const webGuide = "/a13n-service/tools#web-search-and-scrape";
const repository = "https://github.com/converge-ai-labs/agent-foundation";

const copy: Record<
  Locale,
  {
    hint: string;
    headline: string;
    subtitle: string;
    selfHost: string;
    yourCloud: string;
    caption: string;
    githubRepository: string;
    regions: Record<RegionName, { label: string; more: string }>;
  }
> = {
  en: {
    hint: "Scroll horizontally to explore. Select a component to open its docs.",
    headline: "Bring your own stack",
    subtitle: "Build agents. Run reliably at scale on your cloud.",
    selfHost: "Self-host a13n",
    yourCloud: "Your Cloud",
    caption: "Open source & Self-hosted",
    githubRepository: "GitHub repository",
    regions: {
      models: { label: "Models", more: "More models" },
      connections: { label: "Connections", more: "More connections" },
      environments: { label: "Environments", more: "More environments" },
      web: { label: "Web Data", more: "More web tools" },
    },
  },
  "zh-CN": {
    hint: "左右滑动查看，点击组件打开对应文档。",
    headline: "自由选择你的技术栈",
    subtitle: "构建 agent，在自己的云上稳定运行并扩展规模。",
    selfHost: "自行部署 a13n",
    yourCloud: "你的云环境",
    caption: "开源 · 自行部署",
    githubRepository: "GitHub 仓库",
    regions: {
      models: { label: "模型", more: "更多模型" },
      connections: { label: "应用连接", more: "更多应用连接" },
      environments: { label: "执行环境", more: "更多执行环境" },
      web: { label: "网页搜索与抓取", more: "更多网页工具" },
    },
  },
  ja: {
    hint: "横にスクロールして確認し、各コンポーネントを選択するとドキュメントが開きます。",
    headline: "好みのスタックで構成",
    subtitle: "エージェントを開発し、自社のクラウドで安定運用・拡張できます。",
    selfHost: "a13n をセルフホスト",
    yourCloud: "自社クラウド",
    caption: "オープンソース · セルフホスト",
    githubRepository: "GitHub リポジトリ",
    regions: {
      models: { label: "モデル", more: "モデル一覧" },
      connections: { label: "アプリ連携", more: "連携一覧" },
      environments: { label: "実行環境", more: "実行環境一覧" },
      web: { label: "Web データ", more: "Web ツール一覧" },
    },
  },
  ko: {
    hint: "가로로 스크롤해 살펴보고, 구성 요소를 선택하면 해당 문서가 열립니다.",
    headline: "원하는 스택을 자유롭게 연결",
    subtitle: "에이전트를 구축하고 자체 클라우드에서 안정적으로 확장하세요.",
    selfHost: "a13n 셀프 호스팅",
    yourCloud: "자체 클라우드",
    caption: "오픈 소스 · 셀프 호스팅",
    githubRepository: "GitHub 저장소",
    regions: {
      models: { label: "모델", more: "더 많은 모델" },
      connections: { label: "연동", more: "더 많은 연동" },
      environments: { label: "실행 환경", more: "더 많은 실행 환경" },
      web: { label: "웹 데이터", more: "더 많은 웹 도구" },
    },
  },
  es: {
    hint: "Desplázate horizontalmente para explorar. Selecciona un componente para abrir su documentación.",
    headline: "Usa tu propio stack",
    subtitle: "Crea agentes y ejecútalos de forma fiable a escala en tu nube.",
    selfHost: "Autoalojar a13n",
    yourCloud: "Tu nube",
    caption: "Código abierto · Autoalojado",
    githubRepository: "Repositorio de GitHub",
    regions: {
      models: { label: "Modelos", more: "Más modelos" },
      connections: { label: "Conexiones", more: "Más conexiones" },
      environments: { label: "Entornos", more: "Más entornos" },
      web: { label: "Datos web", more: "Más herramientas web" },
    },
  },
  "pt-BR": {
    hint: "Role na horizontal para explorar. Selecione um componente para abrir a documentação.",
    headline: "Use sua própria stack",
    subtitle:
      "Crie agentes e execute com confiabilidade em escala na sua nuvem.",
    selfHost: "Auto-hospedar a13n",
    yourCloud: "Sua nuvem",
    caption: "Código aberto · Auto-hospedado",
    githubRepository: "Repositório GitHub",
    regions: {
      models: { label: "Modelos", more: "Mais modelos" },
      connections: { label: "Conexões", more: "Mais conexões" },
      environments: { label: "Ambientes", more: "Mais ambientes" },
      web: { label: "Dados web", more: "Mais ferramentas web" },
    },
  },
  de: {
    hint: "Horizontal scrollen zum Erkunden. Komponente wählen, um die Dokumentation zu öffnen.",
    headline: "Mit deinem eigenen Stack",
    subtitle:
      "Baue Agenten und betreibe sie zuverlässig und skalierbar in deiner Cloud.",
    selfHost: "a13n selbst hosten",
    yourCloud: "Deine Cloud",
    caption: "Open Source · Selbst gehostet",
    githubRepository: "GitHub-Repository",
    regions: {
      models: { label: "Modelle", more: "Weitere Modelle" },
      connections: { label: "Verbindungen", more: "Weitere Verbindungen" },
      environments: { label: "Umgebungen", more: "Weitere Umgebungen" },
      web: { label: "Web-Daten", more: "Weitere Web-Tools" },
    },
  },
  fr: {
    hint: "Faites défiler horizontalement pour explorer. Sélectionnez un composant pour ouvrir sa documentation.",
    headline: "Apportez votre propre stack",
    subtitle:
      "Concevez des agents et exécutez-les de façon fiable à grande échelle sur votre cloud.",
    selfHost: "Auto-héberger a13n",
    yourCloud: "Votre cloud",
    caption: "Open source · Auto-hébergé",
    githubRepository: "Dépôt GitHub",
    regions: {
      models: { label: "Modèles", more: "Plus de modèles" },
      connections: { label: "Connexions", more: "Plus de connexions" },
      environments: { label: "Environnements", more: "Plus d’environnements" },
      web: { label: "Données web", more: "Plus d’outils web" },
    },
  },
};
const t = (locale: Locale) => copy[locale] ?? copy.en;

const regions: Region[] = [
  {
    name: "models",
    href: modelGuide,
    box: [32, 132, 400, 330],
    columns: 3,
    path: "M432 252h16l12 12v78l12 12h6",
    ports: [
      [432, 252],
      [478, 354],
    ],
    entries: [
      ["OpenAI", "openai"],
      [
        "ChatGPT",
        "openai",
        "/a13n-service/model-providers#chatgpt-subscription-provider",
      ],
      ["Anthropic", "anthropic"],
      ["Gemini", "google_gemini"],
      ["Vertex AI", "google_vertex"],
      ["Azure OpenAI", "azure_openai"],
      ["AWS Bedrock", "aws_bedrock"],
      ["OpenRouter", "openrouter"],
      ["Fireworks AI", "fireworks"],
      ["Together AI", "together"],
      ["Cerebras", "cerebras"],
      ["SambaNova", "sambanova"],
      ["Vercel AI Gateway", "vercel"],
      ["xAI / Grok", "xai"],
      ["Ollama", "ollama"],
      ["Alibaba Cloud", "alibaba_model_studio"],
      ["DeepSeek", "deepseek"],
      ["Moonshot / Kimi", "kimi"],
      ["MiniMax", "minimax"],
      ["Zhipu / GLM", "zhipu"],
      ["TypeSafe", "typesafe"],
    ],
  },
  {
    name: "connections",
    href: connectionGuide,
    box: [32, 488, 400, 138],
    columns: 3,
    path: "M432 570h16l12-12V420l12-12h6",
    ports: [
      [432, 570],
      [478, 408],
    ],
    entries: [
      ["GitHub", "github"],
      ["Notion", "notion"],
      ["Linear", "linear"],
      ["Sentry", "sentry"],
      ["Stripe", "stripe"],
      ["Cloudflare", "cloudflare"],
    ],
  },
  {
    name: "environments",
    href: environmentGuide,
    box: [784, 132, 384, 181],
    columns: 3,
    path: "M734 354h10l12-12V258l12-12h16",
    ports: [
      [734, 354],
      [784, 246],
    ],
    entries: [
      ["E2B", "e2b", "/environments/cloud-providers#e2b-runtime"],
      ["Daytona", "daytona", "/environments/cloud-providers#daytona"],
      ["boxd", "boxd", "/environments/cloud-providers#boxd"],
      ["Docker", "docker", "/environments/providers#docker-runtime"],
      ["Modal", "modal", "/environments/cloud-providers#modal"],
      ["Vercel", "vercel", "/environments/cloud-providers#vercel-sandbox"],
      [
        "Fly.io Sprites",
        "flyio",
        "/environments/cloud-providers#flyio-sprites",
      ],
      ["Local", "local", "/environments/providers#local-envd-runtime"],
      ["Envd", "envd", "/environments/remote-envd"],
    ],
  },
  {
    name: "web",
    href: webGuide,
    box: [784, 338, 384, 288],
    columns: 2,
    path: "M734 408h10l12 12v86l12 12h16",
    ports: [
      [734, 408],
      [784, 518],
    ],
    entries: [
      ["Exa", "exa"],
      ["Tavily", "tavily"],
      ["Firecrawl", "firecrawl"],
      ["Jina", "jina"],
      ["Parallel", "parallel"],
      ["TinyFish", "tinyfish"],
      ["Brave Search", "brave"],
      ["Perplexity", "perplexity"],
      ["SerpApi", "serpapi"],
      ["DuckDuckGo", "duckduckgo"],
      ["DeepSeek", "deepseek"],
    ],
  },
];

function Target({
  href,
  name,
  locale,
  box,
  children,
}: {
  href: string;
  name: string;
  locale: Locale;
  box: Box;
  children: ReactNode;
}) {
  const [x, y, width, height] = box;
  return (
    <Link
      href={publishedUrl(href, locale)}
      aria-label={name}
      className={styles.link}
    >
      <title>{name}</title>
      <rect
        x={x}
        y={y}
        width={width}
        height={height}
        rx="4"
        className={styles.hit}
      />
      {children}
    </Link>
  );
}

function Frame({ box }: { box: Box }) {
  const [x, y, width, height] = box;
  return (
    <path
      d={`M${x} ${y}h${width - 14}l14 14v${height - 14}h-${width}z`}
      className={styles.frame}
    />
  );
}

function CategoryIcon({ name }: { name: string }) {
  const paths: Record<string, ReactNode> = {
    models: <path d="m2 8 10-5 10 5-10 5Zm1 5 9 4.5 9-4.5m-18 4 9 4.5 9-4.5" />,
    connections: (
      <path d="m9 15 6-6m-6 9-2 2a4 4 0 0 1-6-6l5-5a4 4 0 0 1 6 0m0 6a4 4 0 0 0 6 0l5-5a4 4 0 0 0-6-6l-2 2" />
    ),
    environments: <path d="m3 6 9-4 9 4v12l-9 4-9-4Zm0 0 9 5 9-5m-9 5v11" />,
    web: (
      <>
        <ellipse cx="12" cy="5" rx="9" ry="3" />
        <path d="M3 5v14c0 4 18 4 18 0V5M3 10c0 4 18 4 18 0M3 15c0 4 18 4 18 0" />
      </>
    ),
  };
  return (
    <svg
      width="24"
      height="24"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinejoin="round"
      aria-hidden
    >
      {paths[name]}
    </svg>
  );
}

function ProviderIcon({
  brand,
  x,
  y,
}: {
  brand: string;
  x: number;
  y: number;
}) {
  if (brand === "local" || brand === "envd") {
    return (
      <svg
        x={x}
        y={y}
        width="22"
        height="22"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        aria-hidden
      >
        <rect x="2" y="3" width="20" height="15" rx="1" />
        <path
          d={brand === "local" ? "M12 18v4m-6 0h12" : "m6 7 4 4-4 4m7 0h5"}
        />
      </svg>
    );
  }
  // Next imports local SVGs as static images; the shared registry also serves Vite.
  const { icon, darkIcon, invertInDark } = brands[brand];
  const src = typeof icon === "string" ? icon : (icon as { src: string }).src;
  return (
    <g aria-hidden>
      <image
        href={src}
        x={x}
        y={y}
        width="22"
        height="22"
        className={
          darkIcon
            ? styles.lightIcon
            : invertInDark
              ? styles.invertIcon
              : undefined
        }
      />
      {darkIcon && (
        <image
          href={darkIcon}
          x={x}
          y={y}
          width="22"
          height="22"
          className={styles.darkIcon}
        />
      )}
    </g>
  );
}

function ProviderRegion({
  region,
  locale,
}: {
  region: Region;
  locale: Locale;
}) {
  const [x, y, width] = region.box;
  const cellWidth = (width - 24) / region.columns;
  const labels = t(locale).regions[region.name];
  return (
    <g className={`${styles.region} ${styles[region.name]}`}>
      <Frame box={region.box} />
      <path
        d={`M${x + 16} ${y + 43}h${width - 32}`}
        className={styles.divider}
      />
      <Target
        href={region.href}
        name={labels.label}
        locale={locale}
        box={[x + 10, y + 8, width - 50, 30]}
      >
        <g transform={`translate(${x + 18} ${y + 12})`}>
          <CategoryIcon name={region.name} />
        </g>
        <text x={x + 52} y={y + 31} className={styles.category}>
          {labels.label}
        </text>
      </Target>
      <Target
        href={region.href}
        name={labels.more}
        locale={locale}
        box={[x + width - 40, y + 8, 30, 30]}
      >
        <text
          x={x + width - 25}
          y={y + 29}
          textAnchor="middle"
          className={styles.more}
        >
          …
        </text>
      </Target>
      {region.entries.map(([label, brand, href], index) => {
        const left = x + 12 + (index % region.columns) * cellWidth;
        const top = y + 54 + Math.floor(index / region.columns) * 36;
        const subtitle =
          label === "Vercel AI Gateway"
            ? "AI Gateway"
            : label === "Alibaba Cloud"
              ? "Model Studio / Qwen"
              : undefined;
        return (
          <foreignObject
            key={label}
            x={left}
            y={top}
            width={cellWidth + 4}
            height="34"
          >
            <Link
              href={publishedUrl(href ?? region.href, locale)}
              aria-label={label}
              title={label}
              className={styles.providerLink}
            >
              <svg width="22" height="22" aria-hidden>
                <ProviderIcon brand={brand} x={0} y={0} />
              </svg>
              <span>
                {label === "Vercel AI Gateway" ? "Vercel" : label}
                {subtitle && <span className={styles.detail}>{subtitle}</span>}
              </span>
            </Link>
          </foreignObject>
        );
      })}
      <g className={styles.connection} aria-hidden>
        <path d={region.path} />
        {region.ports.map(([px, py]) => (
          <rect
            key={`${px}-${py}`}
            x={px - 3}
            y={py - 3}
            width="6"
            height="6"
          />
        ))}
      </g>
    </g>
  );
}

export function ProviderMap({
  alt,
  locale = "en",
}: {
  alt: string;
  locale?: Locale;
}) {
  const labels = t(locale);
  return (
    <figure className={styles.overview}>
      <figcaption className={styles.hint}>{labels.hint}</figcaption>
      <div
        className={styles.scroll}
        role="region"
        aria-label={alt}
        tabIndex={0}
      >
        <svg
          viewBox="0 0 1200 704"
          className={styles.canvas}
          role="group"
          aria-label={alt}
        >
          <defs>
            <pattern
              id="provider-grid"
              width="12"
              height="12"
              patternUnits="userSpaceOnUse"
            >
              <circle cx="1" cy="1" r="0.7" fill="var(--dots)" />
            </pattern>
            <radialGradient id="provider-grid-fade">
              <stop stopColor="white" />
              <stop offset="1" stopColor="white" stopOpacity="0" />
            </radialGradient>
            <mask id="provider-grid-mask">
              <rect
                x="438"
                y="140"
                width="340"
                height="480"
                fill="url(#provider-grid-fade)"
              />
            </mask>
          </defs>
          <text x="36" y="64" className={styles.headline}>
            {labels.headline}
            <tspan fill="var(--signal)">.</tspan>
          </text>
          <text x="36" y="96" className={styles.subtitle}>
            {labels.subtitle}
          </text>
          <rect
            x="438"
            y="140"
            width="340"
            height="480"
            fill="url(#provider-grid)"
            mask="url(#provider-grid-mask)"
            aria-hidden
          />
          <Frame box={[478, 280, 256, 185]} />
          <Target
            href="/a13n-service/get-started"
            name={labels.selfHost}
            locale={locale}
            box={[484, 286, 244, 173]}
          >
            <text x="496" y="307" className={styles.cloud}>
              {labels.yourCloud}
            </text>
            <path d="M496 326h200l20 20v65H496z" className={styles.processor} />
            <svg
              x="513"
              y="346"
              width="49"
              height="49"
              viewBox={markGeometry.viewBox}
              aria-hidden
            >
              <g transform="translate(54 46)">
                {markGeometry.angles.map((angle) => (
                  <rect
                    key={angle}
                    {...markGeometry.bar}
                    transform={`rotate(${angle} 512 512)`}
                    className={styles.markUnderlay}
                  />
                ))}
              </g>
              {markGeometry.angles.map((angle) => (
                <rect
                  key={angle}
                  {...markGeometry.bar}
                  transform={`rotate(${angle} 512 512)`}
                  fill="white"
                />
              ))}
              {markGeometry.angles.map((angle) => (
                <rect
                  key={angle}
                  {...markGeometry.cutout}
                  transform={`rotate(${angle} 512 512)`}
                  className={styles.processor}
                />
              ))}
            </svg>
            <text x="570" y="388" className={styles.wordmark}>
              a13n
            </text>
            <text
              x="606"
              y="440"
              textAnchor="middle"
              className={styles.caption}
            >
              {labels.caption}
            </text>
          </Target>
          {regions.map((region) => (
            <ProviderRegion key={region.name} region={region} locale={locale} />
          ))}
          <path d="M32 660h1136" className={styles.divider} />
          <Target
            href={repository}
            name={labels.githubRepository}
            locale={locale}
            box={[820, 667, 348, 30]}
          >
            <ProviderIcon brand="github" x={830} y={671} />
            <text x="862" y="687" className={styles.footer}>
              converge-ai-labs/agent-foundation
            </text>
          </Target>
        </svg>
      </div>
    </figure>
  );
}
