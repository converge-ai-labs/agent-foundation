---
title: Navegadores
description: Vincule navegadores Chromium gerenciados na nuvem ou em contêineres a agentes do Service, acompanhe o navegador ao vivo no Console e assuma o controle para fazer login.
---

Disponibilize `browser` ao agente quando a tarefa exigir navegar em sites, renderizar JavaScript, preencher formulários, capturar telas ou passar o controle a uma pessoa para fazer login. O Service gerencia os navegadores separadamente dos [ambientes](environments.md).

## Escolher um backend de navegador

| Opção                                                                    | Parada e reinício com perfil preservado | Visualização ao vivo e controle manual no Console | Upload e download de arquivos |
| ------------------------------------------------------------------------ | --------------------------------------- | ------------------------------------------------- | ----------------------------- |
| **Kubernetes** (`ghcr.io/converge-ai-labs/a13n-browser`)                 | Sim (o PVC é preservado ao parar)       | Sim                                               | Não                           |
| **Docker** / **Native** (host Linux do Service)                          | Sim                                     | Sim                                               | Sim (`browser_files`)         |
| **Nuvem** (`browserbase`, `kernel`, `browser_use`, `cloudflare`)         | Não (sessão efêmera)                    | Não                                               | Não                           |
| **CDP externo** (endpoint `ws://` ou `wss://` do depurador do navegador) | Gerenciado externamente                 | Não                                               | Não                           |

## Início rápido no Console

1. Na revisão do agente, habilite o conjunto de ferramentas `browser` e defina as [permissões das ferramentas](agent-configuration.md#tool-permissions).
2. Adicione um provedor em **Providers → Browser providers** (nuvem, Docker, Kubernetes ou Native) e crie um navegador em **Browsers**. Para usar CDP externo, vincule a URL diretamente em **Browsers**.
3. Abra o painel **Browser** da thread, selecione o navegador, escolha o escopo das abas (`thread` para as abas desta thread, `global` para abas existentes ou compartilhadas) e salve.
4. Em navegadores Kubernetes, Docker ou Native, clique em **Take control** a qualquer momento para fazer login ou executar etapas manualmente na visualização ao vivo. Ao terminar, clique em **Return control** (**Hand back to agent**).

Quando a visualização permitir redimensionamento, assuma o controle e abra **Display** para ajustar a tela ao painel, definir a resolução do desktop ou alterar o viewport CSS da página selecionada. O zoom da visualização é local. Se a opção selecionada exceder os limites nativos do Chromium, a visualização mostra as dimensões efetivamente aplicadas. Navegadores Docker com perfil persistente criados a partir de imagens antigas mantêm um desktop de tamanho fixo.

## Configurar provedores auto-hospedados e na nuvem

### Kubernetes

[Habilite os navegadores Kubernetes no Helm](configuration.md#kubernetes-browsers) e crie um provedor de navegadores Kubernetes no Console (`cluster: "in-cluster"`, com o namespace exibido pelo Helm). Mantenha CDP e VNC acessíveis apenas dentro do cluster e restrinja o tráfego de saída com `NetworkPolicy`. Defina `width` e `height` na receita do navegador para escolher as dimensões iniciais do desktop.

### Docker e Native

Configure `service.toml` em um host Linux onde `control` e `worker` compartilhem o diretório raiz dos navegadores e o Docker Engine (se o Service estiver em um contêiner, use a rede do host):

```toml
[browsers]
root = "/var/lib/a13n/browsers"
docker_host = "unix:///var/run/docker.sock"
```

Crie um provedor via `POST /api/v1/browser-providers` (`type: "docker"`, `browserbase`, `kernel`, `browser_use` ou `cloudflare`, com `config` e `credential.api_key` correspondentes).

## Reservar, anexar e vincular pela API

1. **Crie um navegador gerenciado:** envie `POST /api/v1/browsers` com `{"provider_id": "...", "name": "Ops browser", "recipe": {}}`. Para anexar um depurador `ws(s)://` no nível do navegador, envie `POST /api/v1/browsers/attach` com `{"name": "...", "cdp_url": "...", "headers": {}}`.
2. **Vincule a uma thread:** para uma nova thread, passe um array ordenado `browser_bindings` em `POST /api/v1/threads`. Para uma thread existente, consulte `GET /api/v1/threads/{thread_id}/browsers` e envie `PUT` ao mesmo caminho com a `ETag` retornada em `If-Match`. O primeiro item é o padrão. Substitua `items` por `[]` para limpar os vínculos.

```json
{
  "items": [
    {
      "browser_id": "browser_0123456789abcdef01234567",
      "tab_access": "thread",
      "preparation": "first_use"
    }
  ]
}
```

Um vínculo CDP externo aponta para uma instância estável de navegador ativo. A URL do endpoint e os cabeçalhos são segredos. Envie a URL WebSocket completa do depurador no nível do navegador, incluindo o caminho e os parâmetros de consulta, pela API de anexação. Uma mesma URL pode apontar para outra instância: a [documentação de conexão do Cloudbrowser](https://cloudbrowser.tv/docs/connections), por exemplo, descreve como reconectar à mesma URL após pausar e retomar o navegador, mas a retomada pode expor novos IDs de alvos CDP. Se o responsável pelo navegador externo substituir a instância, registre uma nova identidade de navegador e refaça o vínculo explicitamente. Não restaure a seleção de abas por URL ou título. Ao liberar um vínculo externo, o Service perde o acesso, mas o navegador externo continua em execução.

- **Ciclo de vida (exige `If-Match`):** `POST /api/v1/browsers/{id}/prepare`, `/stop` (pausa o runtime auto-hospedado e mantém o perfil) e `/release` (destrói o navegador gerenciado e seu perfil ou remove o registro do CDP externo). Defina `stop_after_seconds` / `delete_after_seconds` (auto-hospedado) ou `idle_seconds` (nuvem, padrão `1800`).
- **Controle via API:** `POST /api/v1/browsers/{id}/takeover` → `/viewer` → `/renew` → `/handback` (os limites de duração do controle são definidos em `[control] browser_control_*` no `service.toml`).
