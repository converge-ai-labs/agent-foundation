---
title: Ferramentas nativas e provedores Web
description: Ative busca e extração no host, provedores Web de terceiros, ferramentas nativas do provedor de modelo e geração de imagens com salvamento no workspace do Harness UI.
---

Nas **Opções de Web** do agente, escolha os **Backends** de busca e extração separadamente. **Native** usa o provedor do modelo quando compatível; os backends do host servem como alternativas na ordem configurada. As operações Fetch e Download usam HTTP no host, independentemente dessas escolhas.

| Tarefa                                         | Capacidade                                     | Onde é executada                                    |
| ---------------------------------------------- | ---------------------------------------------- | --------------------------------------------------- |
| Buscar e ler páginas públicas na Web           | `web`                                          | Harness UI ou provedor do modelo                    |
| Baixar uma URL para o disco                    | Download de `web` no host                      | Armazenamento gravável do ambiente selecionado      |
| Gerar e salvar uma imagem                      | `native_image_generation`                      | Geração no provedor, salvamento em `tmp/` da thread |
| Executar código sobre arquivos do projeto      | Shell do ambiente                              | Ambiente selecionado                                |
| Executar código ou buscar arquivos no provedor | `NativeTool` (`code_execution`, `file_search`) | Ambiente do provedor do modelo                      |

Execute `a13n-harness-ui setup` (ou use **Adicionar agente** na WebUI) para seguir a configuração guiada. Para configurar diretamente pelo YAML do agente, confira as mudanças com `a13n-harness-ui config validate`.

## Capacidade Web do host: provedores integrados

Os backends Web integrados do host (`DuckDuckGoSearchProvider`, `HtmlScrapeProvider` e `HttpxWebClient`) dispensam chave de API. Para sites interativos renderizados em JavaScript, use o [Navegador do host](host-browser.md#browse-on-the-host):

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

Coloque `native` no início da lista para dar preferência ao provedor do modelo. `default` seleciona a busca via DuckDuckGo ou a extração de HTML no host; `[]` desativa a operação. As restrições por domínio exigem execução no host.

### Contas de provedores Web

Cadastre as contas de busca e extração de terceiros (`tavily`, `exa`, `firecrawl`, `brave`, `jina`, `perplexity`, `serpapi`, `keenable` etc.) em **Configurações → Conexões → Provedores Web** ou em `web_providers/*.yaml`. Depois, use o ID em `backends: [web-provider-research, default]`:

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

## Busca nativa e geração de imagens

Configure a busca nativa em `web` e a geração de imagens em `native_image_generation`. `search.native` aceita `search_context_size`, `external_web_access` (por padrão, `true`; use `false` para limitar a busca do OpenAI Responses ao cache), `user_location`, `max_uses` e `provider_settings`. `scrape.native` aceita `max_uses` e `provider_settings`.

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

As imagens geradas são salvas automaticamente em `tmp/` da thread. Copie os resultados importantes para um diretório do projeto para preservá-los. Adicione outras entradas `NativeTool` para ativar ferramentas executadas pelo provedor que o adaptador do modelo aceite:

| Capacidade ou `kind` de `NativeTool`  | Campos principais em `configuration`                                                                                               |
| ------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `native_image_generation`             | `output_format`, `provider_settings` (o Harness UI salva imagens em `tmp/` da thread)                                              |
| `NativeTool` (`kind: code_execution`) | Computação em sandbox no provedor, separada dos arquivos locais do projeto                                                         |
| `NativeTool` (`kind: x_search`)       | Busca nativa da xAI no X (por exemplo, `allowed_x_handles`)                                                                        |
| `NativeTool` (`kind: file_search`)    | `file_store_ids: [vs_your_store_id]` (IDs dos repositórios de arquivos ou vetores do provedor)                                     |
| `NativeTool` (`kind: mcp_server`)     | `id`, `url` pública, `allowed_tools`. O provedor abre a conexão; use [MCP no host](mcp.md) para servidores locais ou autenticados. |
| `NativeTool` (`kind: advisor`)        | `model` (ID do modelo consultor do provedor) e `max_tokens`                                                                        |
