import { matchingLocale, type Locale } from "./locales";

interface DemoCopy {
  copy: string;
  copied: string;
  stack: [string, string, string, string, string];
  hint: string;
  offline: (worker: string, count: string) => string;
  replaced: (worker: string) => string;
  sessions: (count: string) => string;
}

const demo = {
  en: {
    copy: "Copy",
    copied: "Copied",
    stack: [
      "Models",
      "Sandboxes",
      "Web data",
      "Connections",
      "and any remote MCP server",
    ],
    hint: "Select a worker to take it offline.",
    offline: (id, n) => `${id} offline · ${n} moved`,
    replaced: (id) => `${id} replaced`,
    sessions: (n) => `${n} sessions`,
  },
  "zh-CN": {
    copy: "复制",
    copied: "已复制",
    stack: ["模型", "沙箱", "网页数据", "连接", "以及任意远程 MCP 服务"],
    hint: "选择一台 worker，让它下线。",
    offline: (id, n) => `${id} 已下线 · ${n} 个会话已转移`,
    replaced: (id) => `${id} 已替换`,
    sessions: (n) => `${n} 个会话`,
  },
  ja: {
    copy: "コピー",
    copied: "コピーしました",
    stack: [
      "モデル",
      "サンドボックス",
      "Web データ",
      "接続先",
      "任意のリモート MCP サーバーにも対応",
    ],
    hint: "ワーカーを選ぶと停止できます。",
    offline: (id, n) => `${id} が停止 · ${n} セッションを移行`,
    replaced: (id) => `${id} を入れ替えました`,
    sessions: (n) => `${n} セッション`,
  },
  ko: {
    copy: "복사",
    copied: "복사했습니다",
    stack: [
      "모델",
      "샌드박스",
      "웹 데이터",
      "연결",
      "원격 MCP 서버도 연결 가능",
    ],
    hint: "워커를 선택하면 오프라인으로 전환됩니다.",
    offline: (id, n) => `${id} 오프라인 · 세션 ${n}개 이동`,
    replaced: (id) => `${id} 교체 완료`,
    sessions: (n) => `세션 ${n}개`,
  },
  es: {
    copy: "Copiar",
    copied: "Copiado",
    stack: [
      "Modelos",
      "Sandboxes",
      "Datos web",
      "Conexiones",
      "y cualquier servidor MCP remoto",
    ],
    hint: "Selecciona un worker para desconectarlo.",
    offline: (id, n) => `${id} sin conexión · ${n} en otro worker`,
    replaced: (id) => `${id} reemplazado`,
    sessions: (n) => `${n} sesiones`,
  },
  "pt-BR": {
    copy: "Copiar",
    copied: "Copiado",
    stack: [
      "Modelos",
      "Sandboxes",
      "Dados da web",
      "Conexões",
      "e qualquer servidor MCP remoto",
    ],
    hint: "Selecione um worker para colocá-lo offline.",
    offline: (id, n) => `${id} offline · ${n} sessões realocadas`,
    replaced: (id) => `${id} substituído`,
    sessions: (n) => `${n} sessões`,
  },
  de: {
    copy: "Kopieren",
    copied: "Kopiert",
    stack: [
      "Modelle",
      "Sandboxes",
      "Webdaten",
      "Verbindungen",
      "und beliebige Remote-MCP-Server",
    ],
    hint: "Wähle einen Worker, um ihn offline zu schalten.",
    offline: (id, n) => `${id} offline · ${n} Sitzungen übernommen`,
    replaced: (id) => `${id} ersetzt`,
    sessions: (n) => `${n} Sitzungen`,
  },
  fr: {
    copy: "Copier",
    copied: "Copié",
    stack: [
      "Modèles",
      "Sandboxes",
      "Données web",
      "Connexions",
      "et tout serveur MCP distant",
    ],
    hint: "Sélectionnez un worker pour le mettre hors ligne.",
    offline: (id, n) => `${id} hors ligne · ${n} transferts`,
    replaced: (id) => `${id} remplacé`,
    sessions: (n) => `${n} sessions`,
  },
} satisfies Record<Locale, DemoCopy>;

export function landingUi(lang = document.documentElement.lang) {
  const locale = matchingLocale(lang) ?? "en";
  return { locale, copy: demo[locale] };
}
