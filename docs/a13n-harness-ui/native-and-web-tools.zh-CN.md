---
title: 原生工具与 Web 服务提供方
description: 在 Harness UI 中启用宿主机网页搜索与抓取、第三方 Web 服务提供方、模型厂商原生工具，以及自动落盘到工作区的 AI 图像生成。
---

在智能体的 **Web 选项**中，分别为搜索和抓取设置**后端顺序**。选择**原生**时，符合条件的模型提供商优先执行；主机后端按配置的顺序回退。读取与下载独立使用主机 HTTP。

| 任务                        | 能力声明                                        | 执行位置                      |
| --------------------------- | ----------------------------------------------- | ----------------------------- |
| 搜索并阅读公开网页          | `web`                                           | Harness UI 或模型提供商       |
| 将 URL 文件下载到磁盘       | 宿主机 `web` 下载工具                           | 当前执行环境的可写存储        |
| 生成图像并保存文件          | `native_image_generation`                       | 提供商生成，保存至会话 `tmp/` |
| 针对项目代码执行命令        | 执行环境 Shell                                  | 当前选定的执行环境            |
| 提供商侧代码运行 / 文件检索 | `NativeTool`（`code_execution`、`file_search`） | 模型提供商托管环境            |

可运行 `a13n-harness-ui setup`（或在 WebUI 点击 **Add Agent**）完成向导式勾选，也可直接编辑智能体 YAML 并运行 `a13n-harness-ui config validate` 校验。

## 宿主机 Web 能力与内置后端

宿主机内置 Web 后端（`DuckDuckGoSearchProvider`、`HtmlScrapeProvider` 与 `HttpxWebClient`）无需 API 密钥即可开箱即用。对于依赖 JavaScript 动态渲染的交互式站点，请改用[宿主机浏览器](host-browser.md#browse-on-the-host)：

```yaml title="agents/web-reader.yaml"
schema_version: "1"
kind: agent
id: agent-web-reader
name: Web reader
model: model-primary
instructions: Read the requested sources and cite the URLs used.
capabilities:
  - capability: web
    configuration:
      search: {backends: [default]}
      scrape: {backends: [default]}
```

将 `native` 放在首位可优先使用模型原生工具。`default` 表示本地 DuckDuckGo 搜索或 HTML 抓取；`[]` 关闭该操作。设置域名限制后，操作使用主机后端。

### Web 服务提供方账号

在 **Settings → Connections → Web providers** 或 `web_providers/*.yaml` 中注册第三方搜索/抓取账号（支持 `tavily`、`exa`、`firecrawl`、`brave`、`jina`、`perplexity`、`serpapi`、`keenable` 等），随后通过 `backends: [web-provider-research]` 或带回退顺序的 `backends: [web-provider-research, default]` 引用：

```yaml title="web_providers/research.yaml"
schema_version: "1"
kind: web_provider
id: web-provider-research
name: Research search
type: tavily
configuration: {}
credential:
  api_key: {env: TAVILY_API_KEY} # 或 {credential_ref: key-research}
```

## 原生搜索与图像生成

在 `web` 中选择原生搜索，在 `native_image_generation` 中配置图像生成。`search.native` 支持 `search_context_size`、`external_web_access`（默认 `true`，设为 `false` 时在 OpenAI Responses 上仅使用缓存搜索）、`user_location`、`max_uses` 和 `provider_settings`；`scrape.native` 支持 `max_uses` 和 `provider_settings`。

```yaml title="agents/creative.yaml — capabilities 片段"
capabilities:
  - capability: native_image_generation
    configuration:
      output_format: png
      provider_settings:
        openai:
          quality: auto
  - capability: web
    configuration:
      search:
        backends: [native, default]
        native: {search_context_size: high}
      scrape: {backends: [default]}
```

生成的图片会自动保存到当前会话的 `tmp/` 目录下（重要产物建议复制到项目目录长期保存）。重复添加 `NativeTool` 条目即可按模型适配器支持情况启用更多厂商原生工具：

| 能力 / `NativeTool` `kind`             | 核心 `configuration` 字段说明                                                       |
| -------------------------------------- | ----------------------------------------------------------------------------------- |
| `native_image_generation`              | `output_format`、`provider_settings`（Harness UI 自动落盘至会话 `tmp/`）            |
| `NativeTool`（`kind: code_execution`） | 提供商侧沙箱计算（与本地项目文件相互独立）                                          |
| `NativeTool`（`kind: x_search`）       | xAI 原生 X 检索（如 `allowed_x_handles`）                                           |
| `NativeTool`（`kind: file_search`）    | `file_store_ids: [vs_your_store_id]`（提供商侧向量库/文件库 ID）                    |
| `NativeTool`（`kind: mcp_server`）     | `id`、公网可达 `url`、`allowed_tools`（本地或需鉴权服务请改用[宿主机 MCP](mcp.md)） |
| `NativeTool`（`kind: advisor`）        | `model`（提供商顾问模型 ID）与 `max_tokens`                                         |
