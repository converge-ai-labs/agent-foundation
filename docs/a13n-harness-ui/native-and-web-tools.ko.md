---
title: 네이티브 도구와 Web 제공업체
description: Harness UI에서 호스트 웹 검색과 스크래핑, 외부 Web 제공업체, 모델 제공업체의 네이티브 도구, 워크스페이스에 저장하는 AI 이미지 생성을 설정합니다.
---

에이전트의 **Web options**를 열고 Search와 Scrape의 **Backends**를 각각 선택합니다. **Native**는 지원되는 경우 모델 제공업체를 사용합니다. 호스트 백엔드는 지정 순서대로 대체 수단이 됩니다. Fetch와 Download는 이 설정과 별도로 호스트의 HTTP를 사용합니다.

| 작업                                 | 기능                                          | 실행 주체                                    |
| ------------------------------------ | --------------------------------------------- | -------------------------------------------- |
| 공개 웹 페이지 검색 및 읽기          | `web`                                         | Harness UI 또는 모델 제공업체                |
| URL의 콘텐츠를 디스크에 다운로드     | 호스트 `web` 다운로드                         | 선택한 실행 환경의 쓰기 가능한 스토리지      |
| 이미지 생성 및 저장                  | `native_image_generation`                     | 제공업체에서 생성하고 스레드의 `tmp/`에 저장 |
| 프로젝트 파일에 대해 코드 실행       | 실행 환경의 셸                                | 선택한 실행 환경                             |
| 제공업체 측 코드 실행 또는 파일 검색 | `NativeTool`(`code_execution`, `file_search`) | 모델 제공업체의 환경                         |

설정 안내를 받으려면 `a13n-harness-ui setup`을 실행하거나 WebUI의 **Add Agent**를 선택합니다. 에이전트 YAML을 직접 설정했다면 `a13n-harness-ui config validate`로 검증합니다.

## 내장 호스트 Web 백엔드

내장 호스트 Web 백엔드(`DuckDuckGoSearchProvider`, `HtmlScrapeProvider`, `HttpxWebClient`)에는 API 키가 필요 없습니다. JavaScript로 렌더링되는 대화형 사이트에는 [호스트 브라우저](host-browser.md#browse-on-the-host)를 사용합니다.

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

모델 제공업체를 우선하려면 `native`를 맨 앞에 둡니다. `default`는 로컬 DuckDuckGo 검색 또는 HTML 스크래핑을 선택하고, `[]`는 해당 작업을 끕니다. 도메인 제한은 호스트에서 실행할 때 적용됩니다.

### Web 제공업체 계정

**Settings → Connections → Web providers** 또는 `web_providers/*.yaml`에서 검색 및 스크래핑 계정(`tavily`, `exa`, `firecrawl`, `brave`, `jina`, `perplexity`, `serpapi`, `keenable` 등)을 등록합니다. `backends: [web-provider-research, default]`처럼 계정 ID를 참조합니다.

```yaml title="web_providers/research.yaml"
schema_version: "1"
kind: web_provider
id: web-provider-research
name: Research search
type: tavily
configuration: {}
credential:
  api_key: {env: TAVILY_API_KEY} # or {credential_ref: key-research}
```

## 네이티브 검색과 이미지 생성

네이티브 검색은 `web`에서, 이미지 생성은 `native_image_generation`에서 설정합니다. `search.native`는 `search_context_size`, `external_web_access`(기본값 `true`, OpenAI Responses에서 캐시 검색만 허용하려면 `false`), `user_location`, `max_uses`, `provider_settings`를 받습니다. `scrape.native`는 `max_uses`, `provider_settings`를 받습니다.

```yaml title="agents/creative.yaml — capabilities fragment"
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

생성된 이미지는 스레드의 `tmp/` 디렉터리에 자동 저장됩니다. 오래 보관할 결과물은 프로젝트 디렉터리로 복사합니다. 모델 어댑터가 지원하는 제공업체 실행 도구를 더 쓰려면 `NativeTool` 항목을 추가합니다.

| 기능 또는 `NativeTool`의 `kind`      | 주요 `configuration` 필드                                                                                    |
| ------------------------------------ | ------------------------------------------------------------------------------------------------------------ |
| `native_image_generation`            | `output_format`, `provider_settings`(Harness UI가 이미지를 스레드의 `tmp/`에 저장)                           |
| `NativeTool`(`kind: code_execution`) | 모델 제공업체의 샌드박스에서 연산(로컬 프로젝트 파일과 별도)                                                 |
| `NativeTool`(`kind: x_search`)       | xAI 네이티브 X 검색(예: `allowed_x_handles`)                                                                 |
| `NativeTool`(`kind: file_search`)    | `file_store_ids: [vs_your_store_id]`(제공업체의 벡터 또는 파일 저장소 ID)                                    |
| `NativeTool`(`kind: mcp_server`)     | `id`, 공개 `url`, `allowed_tools`(제공업체에서 직접 연결, 로컬 또는 인증 서버에는 [호스트 MCP](mcp.md) 사용) |
| `NativeTool`(`kind: advisor`)        | `model`(제공업체의 자문 모델 ID), `max_tokens`                                                               |
