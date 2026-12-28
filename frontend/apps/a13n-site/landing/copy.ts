import type { Locale } from "../src/locales.ts";

interface LandingCopy {
  headline: string;
  description: string;
  disclosure: string;
  slogan: string;
  readDocs: string;
  build: [string, string];
  fields: [string, string, string, string, string, string];
  call: [string, string];
  threads: string;
  deploy: [string, string, string];
  run: [string, string];
  stats: [string, string, string, string];
  fleetAlt: string;
  fleetKey: [string, string, string];
  stack: [string, string];
  close: string;
  resourceGroups: [string, string, string];
  useCases: [string, string, string, string];
  resources: [string, string, string, string, string];
  articles: [string, string, string];
}

export const landingCopy = {
  en: {
    headline: "Open-source foundation for self-hosted AI agents",
    description:
      "Build, run, and manage AI agents at scale on your own infrastructure. Open source, with a built-in harness, durable execution, and a management console.",
    disclosure: "Expand or fold the Agent Foundation wordmark",
    slogan:
      "Build, run, and manage AI agents at scale on your own infrastructure.",
    readDocs: "Read the docs",
    build: [
      "Build an agent in minutes.",
      "Instructions, model, skills, connections, and a sandbox. Swap any part at any time.",
    ],
    fields: [
      "Agent",
      "Instructions",
      "Model",
      "Skills",
      "Connections",
      "Sandbox",
    ],
    call: [
      "Call it from anywhere.",
      "Deploy Service on your own cloud, then start your agents from an SDK or plain HTTP.",
    ],
    threads: "Threads",
    deploy: ["Deploy", "One machine, or a fleet of workers.", "Service docs"],
    run: [
      "Run it at cloud scale.",
      "Run as many sessions as you need in your own cloud. Each session saves checkpoints and can resume on another worker.",
    ],
    stats: [
      "sessions running",
      "workers online",
      "sessions completed",
      "sessions lost",
    ],
    fleetAlt:
      "Agent sessions run across many workers. If a worker goes offline, its sessions continue on other workers.",
    fleetKey: ["Running", "Waiting for input", "Moved to another worker"],
    stack: [
      "Bring your own stack.",
      "Pick the model, sandbox, web data, and connections for each agent, with your own keys.",
    ],
    close: "Start with the docs, or read the source.",
    useCases: [
      "Use cases",
      "Track a managed agent task",
      "Verify a sandboxed build on a desktop",
      "Review a coding agent’s changes",
    ],
    resourceGroups: [
      "Explore a13n",
      "Documentation",
      "From the engineering blog",
    ],
    resources: [
      "a13n Harness",
      "a13n Service",
      "Execution environments",
      "a13n Harness UI",
      "Choose your path",
    ],
    articles: [
      "Agent Skills and just-in-time skill injection",
      "Terminal-Bench 4.0: benchmarking a13n Harness",
      "How agent sandboxes control outbound network access",
    ],
  },
  "zh-CN": {
    headline: "自托管 AI agent 的开源底座",
    description:
      "在自己的基础设施上构建、运行和规模化管理 AI agent。a13n 完全开源，内置 Agent Harness，支持持久化执行，并提供管理控制台。",
    disclosure: "展开或折叠 Agent Foundation 字标",
    slogan: "在自己的基础设施上构建、运行和规模化管理 AI agent。",
    readDocs: "阅读文档",
    build: [
      "几分钟内搭建 AI agent。",
      "配置指令、模型、Skill、连接和沙箱，每一项都可以独立替换。",
    ],
    fields: ["AI agent", "指令", "模型", "Skill", "连接", "沙箱"],
    call: [
      "从任何地方调用。",
      "把 Service 部署到自己的云上，再通过 SDK 或直接用 HTTP 启动 AI agent。",
    ],
    threads: "线程",
    deploy: ["部署", "单机运行，也能扩展到多台 worker。", "Service 文档"],
    run: [
      "按需扩展执行规模。",
      "在自己的云上运行任意数量的会话。会话会保存检查点，worker 下线后可在其他 worker 上继续执行。",
    ],
    stats: ["执行中", "在线 worker", "已完成", "丢失会话"],
    fleetAlt:
      "会话分布在多台 worker 上。一台 worker 下线后，其会话会转移到其他 worker 继续执行。",
    fleetKey: ["执行中", "等待输入", "已转移"],
    stack: [
      "按需搭配技术栈。",
      "用自己的密钥，为每个 AI agent 选择模型、沙箱、网页数据源和连接。",
    ],
    close: "从文档入手，或直接查看源码。",
    useCases: [
      "使用场景",
      "跟踪托管智能体任务",
      "在桌面验证沙箱产物",
      "审查编程智能体的变更",
    ],
    resourceGroups: ["探索 a13n", "文档", "工程博客精选"],
    resources: [
      "a13n Harness",
      "a13n Service",
      "执行环境",
      "a13n Harness UI",
      "选择适合你的使用方式",
    ],
    articles: [
      "Agent Skills 与按需技能注入",
      "Terminal-Bench 4.0：a13n Harness 基准评测",
      "Agent 沙箱如何控制出站网络访问",
    ],
  },
  ja: {
    headline: "セルフホスト型 AIエージェントのためのオープンソース基盤",
    description:
      "自社のインフラで AIエージェントを構築・実行し、大規模に管理できます。エージェントハーネスを内蔵し、永続実行と管理コンソールを備えたオープンソース基盤です。",
    disclosure: "Agent Foundation のロゴタイプを展開・折りたたみ",
    slogan:
      "自社のインフラで AIエージェントを構築・実行し、大規模に管理できます。",
    readDocs: "ドキュメントを読む",
    build: [
      "数分で AIエージェントを構築できます。",
      "指示、モデル、スキル、接続先、サンドボックスは個別に差し替えられます。",
    ],
    fields: [
      "AIエージェント",
      "指示",
      "モデル",
      "スキル",
      "接続先",
      "サンドボックス",
    ],
    call: [
      "どこからでも呼び出せます。",
      "自社のクラウドに Service をデプロイし、SDK または HTTP でエージェントを起動します。",
    ],
    threads: "スレッド",
    deploy: [
      "デプロイ",
      "1台から複数のワーカーまで対応します。",
      "Service のドキュメント",
    ],
    run: [
      "必要な規模で実行できます。",
      "自社のクラウドで必要な数のセッションを実行します。チェックポイントを保存するため、別のワーカーでも処理を再開できます。",
    ],
    stats: ["実行中", "稼働中のワーカー", "完了", "消失したセッション"],
    fleetAlt:
      "複数のワーカーでセッションを実行します。ワーカーが停止すると、別のワーカーがセッションを引き継ぎます。",
    fleetKey: ["実行中", "入力待ち", "移行済み"],
    stack: [
      "使い慣れた構成を選べます。",
      "エージェントごとにモデル、サンドボックス、Web データ、接続先を選び、自分のキーで利用できます。",
    ],
    close: "ドキュメントやソースコードから始められます。",
    useCases: [
      "ユースケース",
      "マネージドエージェントのタスクを追跡する",
      "サンドボックスの成果物をデスクトップで検証する",
      "コーディングエージェントの変更をレビューする",
    ],
    resourceGroups: ["a13n を知る", "ドキュメント", "技術ブログの注目記事"],
    resources: [
      "a13n Harness",
      "a13n Service",
      "実行環境",
      "a13n Harness UI",
      "用途に合った始め方",
    ],
    articles: [
      "Agent Skills と必要なときにスキルを注入する仕組み",
      "Terminal-Bench 4.0 で a13n Harness を評価",
      "エージェントのサンドボックスでアウトバウンド通信を制御する仕組み",
    ],
  },
  ko: {
    headline: "셀프 호스팅 AI 에이전트를 위한 오픈소스 기반",
    description:
      "자체 인프라에서 AI 에이전트를 만들고 실행하며 대규모로 관리합니다. 에이전트 하네스가 내장되어 있으며 내구성 있는 실행과 관리 콘솔을 제공합니다.",
    disclosure: "Agent Foundation 워드마크 펼치기 또는 접기",
    slogan:
      "자체 인프라에서 AI 에이전트를 만들고 실행하며 대규모로 관리합니다.",
    readDocs: "문서 읽기",
    build: [
      "몇 분이면 AI 에이전트를 만들 수 있습니다.",
      "지침, 모델, 스킬, 연결, 샌드박스를 각각 바꿀 수 있습니다.",
    ],
    fields: ["AI 에이전트", "지침", "모델", "스킬", "연결", "샌드박스"],
    call: [
      "어디에서든 호출할 수 있습니다.",
      "자체 클라우드에 Service를 배포하고 SDK나 HTTP로 에이전트를 실행합니다.",
    ],
    threads: "스레드",
    deploy: [
      "배포",
      "서버 한 대로 시작해 여러 워커로 확장할 수 있습니다.",
      "Service 문서",
    ],
    run: [
      "필요한 규모로 실행합니다.",
      "자체 클라우드에서 필요한 만큼 세션을 실행합니다. 세션은 체크포인트를 저장해 다른 워커에서도 이어서 실행할 수 있습니다.",
    ],
    stats: ["실행 중", "온라인 워커", "완료", "유실된 세션"],
    fleetAlt:
      "세션은 여러 워커에서 실행됩니다. 워커가 오프라인이 되면 해당 세션을 다른 워커에서 이어서 실행합니다.",
    fleetKey: ["실행 중", "입력 대기", "이동 완료"],
    stack: [
      "원하는 기술 스택을 사용합니다.",
      "에이전트마다 모델, 샌드박스, 웹 데이터, 연결을 선택하고 자체 키를 사용합니다.",
    ],
    close: "문서나 소스 코드부터 살펴볼 수 있습니다.",
    useCases: [
      "활용 사례",
      "관리형 에이전트의 작업 추적",
      "데스크톱에서 샌드박스 빌드 검증",
      "코딩 에이전트의 변경 사항 검토",
    ],
    resourceGroups: ["a13n 둘러보기", "문서", "블로그 추천 글"],
    resources: [
      "a13n Harness",
      "a13n Service",
      "실행 환경",
      "a13n Harness UI",
      "용도에 맞게 시작하기",
    ],
    articles: [
      "Agent Skills와 필요한 시점에 스킬을 주입하는 방법",
      "Terminal-Bench 4.0으로 평가한 a13n Harness",
      "에이전트 샌드박스의 아웃바운드 네트워크 제어",
    ],
  },
  es: {
    headline: "Base de código abierto para agentes de IA autohospedados",
    description:
      "Crea, ejecuta y administra agentes de IA a escala en tu propia infraestructura. Con un agent harness integrado, ejecución duradera y una consola de administración.",
    disclosure: "Expandir o contraer la marca Agent Foundation",
    slogan:
      "Crea, ejecuta y administra agentes de IA a escala en tu propia infraestructura.",
    readDocs: "Leer la documentación",
    build: [
      "Crea un agente en minutos.",
      "Configura las instrucciones, el modelo, las habilidades, las conexiones y el sandbox. Puedes cambiar cada pieza por separado.",
    ],
    fields: [
      "Agente",
      "Instrucciones",
      "Modelo",
      "Habilidades",
      "Conexiones",
      "Sandbox",
    ],
    call: [
      "Invócalo desde cualquier lugar.",
      "Despliega Service en tu propia nube e inicia tus agentes con un SDK o directamente por HTTP.",
    ],
    threads: "Hilos",
    deploy: [
      "Desplegar",
      "Desde un solo equipo hasta un conjunto de workers.",
      "Documentación de Service",
    ],
    run: [
      "Ejecuta a la escala que necesites.",
      "Abre tantas sesiones como necesites en tu propia nube. Cada sesión guarda checkpoints y puede reanudarse en otro worker.",
    ],
    stats: [
      "sesiones activas",
      "workers en línea",
      "sesiones completadas",
      "sesiones perdidas",
    ],
    fleetAlt:
      "Las sesiones se ejecutan en distintos workers. Si uno se desconecta, sus sesiones continúan en otros workers.",
    fleetKey: ["En ejecución", "En espera", "Sesión reasignada"],
    stack: [
      "Usa tu propia pila tecnológica.",
      "Elige el modelo, el sandbox, los datos web y las conexiones de cada agente, con tus propias claves.",
    ],
    close: "Empieza con la documentación o consulta el código fuente.",
    useCases: [
      "Casos de uso",
      "Seguir una tarea de un agente gestionado",
      "Verificar una compilación aislada en un escritorio",
      "Revisar los cambios de un agente de programación",
    ],
    resourceGroups: ["Explora a13n", "Documentación", "Del blog de ingeniería"],
    resources: [
      "a13n Harness",
      "a13n Service",
      "Entornos de ejecución",
      "a13n Harness UI",
      "Elige cómo empezar",
    ],
    articles: [
      "Agent Skills e inyección de habilidades bajo demanda",
      "Terminal-Bench 4.0: evaluación de a13n Harness",
      "Cómo los sandbox de agentes controlan el tráfico saliente",
    ],
  },
  "pt-BR": {
    headline: "Base de código aberto para agentes de IA auto-hospedados",
    description:
      "Crie, execute e gerencie agentes de IA em escala na sua própria infraestrutura, com agent harness integrado, execução durável e console de gerenciamento.",
    disclosure: "Expandir ou recolher a marca Agent Foundation",
    slogan:
      "Crie, execute e gerencie agentes de IA em escala na sua própria infraestrutura.",
    readDocs: "Ler a documentação",
    build: [
      "Crie um agente em minutos.",
      "Defina instruções, modelo, skills, conexões e sandbox. Dá para trocar cada parte separadamente.",
    ],
    fields: ["Agente", "Instruções", "Modelo", "Skills", "Conexões", "Sandbox"],
    call: [
      "Chame seus agentes de qualquer lugar.",
      "Implante o Service na sua própria nuvem e inicie os agentes com um SDK ou diretamente via HTTP.",
    ],
    threads: "Threads",
    deploy: [
      "Implantar",
      "De uma única máquina a um conjunto de workers.",
      "Documentação do Service",
    ],
    run: [
      "Execute na escala de que você precisa.",
      "Rode quantas sessões precisar na sua nuvem. Cada sessão salva checkpoints e pode continuar em outro worker.",
    ],
    stats: [
      "sessões ativas",
      "workers online",
      "sessões concluídas",
      "sessões perdidas",
    ],
    fleetAlt:
      "As sessões rodam em vários workers. Quando um deles fica offline, suas sessões continuam em outros workers.",
    fleetKey: ["Em execução", "Aguardando entrada", "Sessão realocada"],
    stack: [
      "Use a sua própria stack.",
      "Escolha o modelo, o sandbox, os dados da web e as conexões de cada agente usando suas próprias chaves.",
    ],
    close: "Comece pela documentação ou explore o código-fonte.",
    useCases: [
      "Casos de uso",
      "Acompanhar uma tarefa de agente gerenciado",
      "Verificar um build isolado no desktop",
      "Revisar alterações de um agente de programação",
    ],
    resourceGroups: [
      "Explore o a13n",
      "Documentação",
      "Destaques do blog técnico",
    ],
    resources: [
      "a13n Harness",
      "a13n Service",
      "Ambientes de execução",
      "a13n Harness UI",
      "Escolha como começar",
    ],
    articles: [
      "Agent Skills e injeção de skills sob demanda",
      "Terminal-Bench 4.0: avaliação do a13n Harness",
      "Como os sandboxes de agentes controlam a rede de saída",
    ],
  },
  de: {
    headline: "Open-Source-Grundlage für selbst gehostete KI-Agenten",
    description:
      "Entwickle, betreibe und verwalte KI-Agenten auf deiner eigenen Infrastruktur – mit integriertem Agent-Harness, ausfallsicherer Ausführung und einer Verwaltungskonsole.",
    disclosure: "Wortmarke von Agent Foundation ein- oder ausklappen",
    slogan:
      "Entwickle, betreibe und verwalte KI-Agenten auf deiner eigenen Infrastruktur. Skaliere nach Bedarf.",
    readDocs: "Zur Dokumentation",
    build: [
      "In Minuten zum eigenen Agenten.",
      "Anweisungen, Modell, Skills, Verbindungen und Sandbox lassen sich einzeln austauschen.",
    ],
    fields: [
      "Agent",
      "Anweisungen",
      "Modell",
      "Skills",
      "Verbindungen",
      "Sandbox",
    ],
    call: [
      "Ruf deine Agenten von überall auf.",
      "Stelle Service in deiner eigenen Cloud bereit und starte deine Agenten per SDK oder direkt per HTTP.",
    ],
    threads: "Threads",
    deploy: [
      "Bereitstellen",
      "Auf einem Rechner oder mit mehreren Workern.",
      "Service-Doku",
    ],
    run: [
      "Ausführen und nach Bedarf skalieren.",
      "Starte so viele Sitzungen wie nötig in deiner eigenen Cloud. Checkpoints halten den Stand fest, damit ein anderer Worker übernehmen kann.",
    ],
    stats: [
      "Sitzungen aktiv",
      "Worker online",
      "Sitzungen beendet",
      "Sitzungen verloren",
    ],
    fleetAlt:
      "Sitzungen laufen auf mehreren Workern. Fällt ein Worker aus, übernehmen andere seine Sitzungen.",
    fleetKey: ["Läuft", "Wartet auf Eingabe", "Übernommen"],
    stack: [
      "Dein eigener Tech-Stack.",
      "Wähle Modell, Sandbox, Webdaten und Verbindungen für jeden Agenten und verwende deine eigenen Schlüssel.",
    ],
    close: "Starte mit der Dokumentation oder schau in den Quellcode.",
    useCases: [
      "Anwendungsfälle",
      "Aufgabe eines verwalteten Agenten verfolgen",
      "Einen isolierten Build am Desktop prüfen",
      "Änderungen eines Coding-Agenten prüfen",
    ],
    resourceGroups: [
      "a13n entdecken",
      "Dokumentation",
      "Aus dem Engineering-Blog",
    ],
    resources: [
      "a13n Harness",
      "a13n Service",
      "Ausführungsumgebungen",
      "a13n Harness UI",
      "Passenden Einstieg finden",
    ],
    articles: [
      "Agent Skills bei Bedarf laden",
      "Terminal-Bench 4.0: a13n Harness im Test",
      "Wie Agent-Sandboxes ausgehenden Netzwerkzugriff steuern",
    ],
  },
  fr: {
    headline: "Socle open source pour agents IA auto-hébergés",
    description:
      "Créez, exécutez et gérez des agents IA à grande échelle sur votre propre infrastructure, avec un harness d’agent intégré, une exécution durable et une console de gestion.",
    disclosure: "Déplier ou replier le logotype Agent Foundation",
    slogan:
      "Créez, exécutez et gérez des agents IA à grande échelle sur votre propre infrastructure.",
    readDocs: "Lire la documentation",
    build: [
      "Créez un agent en quelques minutes.",
      "Instructions, modèle, compétences, connexions et sandbox : chaque élément se remplace séparément.",
    ],
    fields: [
      "Agent",
      "Instructions",
      "Modèle",
      "Compétences",
      "Connexions",
      "Sandbox",
    ],
    call: [
      "Appelez vos agents de n’importe où.",
      "Déployez Service dans votre propre cloud, puis lancez vos agents via un SDK ou directement en HTTP.",
    ],
    threads: "Fils",
    deploy: [
      "Déployer",
      "D’une seule machine à un parc de workers.",
      "Documentation de Service",
    ],
    run: [
      "Exécutez à l’échelle de vos besoins.",
      "Lancez autant de sessions que nécessaire dans votre cloud. Chaque session enregistre des checkpoints pour reprendre sur un autre worker.",
    ],
    stats: [
      "sessions actives",
      "workers en ligne",
      "sessions terminées",
      "sessions perdues",
    ],
    fleetAlt:
      "Les sessions sont réparties entre plusieurs workers. Quand un worker se déconnecte, d’autres reprennent ses sessions.",
    fleetKey: ["En cours", "En attente", "Session transférée"],
    stack: [
      "Gardez votre propre stack.",
      "Choisissez le modèle, le sandbox, les données web et les connexions de chaque agent avec vos propres clés.",
    ],
    close: "Commencez par la documentation ou explorez le code source.",
    useCases: [
      "Cas d’usage",
      "Suivre une tâche d’agent géré",
      "Vérifier un build isolé sur un bureau",
      "Examiner les modifications d’un agent de développement",
    ],
    resourceGroups: [
      "Découvrir a13n",
      "Documentation",
      "À lire sur le blog technique",
    ],
    resources: [
      "a13n Harness",
      "a13n Service",
      "Environnements d’exécution",
      "a13n Harness UI",
      "Choisir son point de départ",
    ],
    articles: [
      "Agent Skills et injection de compétences à la demande",
      "Terminal-Bench 4.0 : évaluation d’a13n Harness",
      "Comment les sandboxes d’agents contrôlent le trafic sortant",
    ],
  },
} satisfies Record<Locale, LandingCopy>;
