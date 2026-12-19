---
title: Imagem de sandbox
description: Execute as imagens oficiais de contêiner do a13n-envd nas variantes padrão, slim, desktop e VM, com volumes persistentes e execução sem root.
---

`ghcr.io/converge-ai-labs/a13n-sandbox` empacota `a13n-envd` em três variantes de contêiner (`X.Y.Z` / `latest`, `-slim` e `-desktop`; `dev*` para builds de main):

| Variante   | Conteúdo                                                                                           | Uso comum                                                                    |
| ---------- | -------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| `standard` | Envd, Python 3.13, uv, Node 24, pnpm, Git, ferramentas C/C++, Chromium, `agent-browser` e skills   | Sandbox padrão de programação e navegador (`sandbox` 1000:1000)              |
| `desktop`  | Ferramentas padrão mais Xvfb e Openbox supervisionados                                             | Computer Use com interface gráfica (`execution="envd_http"`, `desktop=true`) |
| `slim`     | Envd, shell e utilitários mínimos, certificados de CA e tini (sem Python, Node, sudo ou navegador) | Daemon leve para arquivos e comandos ou base de imagem personalizada         |

Para compilar e rodar um teste básico local, execute `make image-sandbox` (`-slim`, `-desktop`) e `make image-check-sandbox` na raiz do repositório.

## Execute de forma independente ou com Harness UI

- **Stdio gerenciado pelo Host (mantenha `-i` e omita `-t`):**

```bash
docker volume create agent-workspace
docker run --rm -i \
  --mount type=volume,source=agent-workspace,target=/workspace \
  ghcr.io/converge-ai-labs/a13n-sandbox:latest
```

- **Conexão de saída para o Harness UI:**

```bash
docker volume create agent-envd-state
docker volume create agent-workspace
docker run --rm --name agent-sandbox \
  --mount type=volume,source=agent-envd-state,target=/var/lib/a13n-envd \
  --mount type=volume,source=agent-workspace,target=/workspace \
  ghcr.io/converge-ai-labs/a13n-sandbox:latest \
  a13n-envd connect https://host.example.com --host work
```

Veja [Conecte-se ao Harness UI](configuration.md#connect-to-harness-ui) para parear ou [Registre um destino HTTP externo](../environments/remote-envd.md#connect-to-the-service) para usar o Service.

## Desktop Docker gerenciado no Service

Compile `a13n-sandbox:local-desktop` ou use uma tag `-desktop` publicada com `execution="envd_http"` e `desktop=true` (veja [Computer Use no Service](../a13n-service/computer-use.md#create-a-docker-desktop)).

- A imagem grava um token bearer privado em `/var/lib/a13n-envd/http-token` (`0600`) e supervisiona Xvfb, Openbox e o Envd, que atende na porta `8888` do contêiner.
- Para permitir que alguém assuma o controle do desktop ao vivo (`desktop_assistance: true`), encaminhe uma `desktop_viewer_url` acessível pelo navegador à porta `6081` do contêiner (veja [Controle de desktop](../a13n-service/computer-use.md#desktop-access-prerequisites)).

## Padrões, skills e substituições

- **Identidade e sudo:** a imagem inicia como root sob `tini` e executa comandos e operações de arquivos como `sandbox` (`1000:1000`, `/workspace`). As variantes padrão e desktop permitem `sudo` sem senha no contêiner. Passe `-e A13N_ENVD_ALLOW_SUDO=false` para bloquear a elevação de privilégios (`no_new_privs`).
- **Skills do workspace:** ao iniciar, `a13n-sandbox-init` copia para `/workspace/.agents/skills` as skills empacotadas que estiverem ausentes. Para receitas do provedor Docker nativo que substituem o entrypoint, defina `init_script: a13n-sandbox-init`.
- **Saída de rede controlada:** prepare um runtime Linux com os [recursos de namespace necessários](egress.md), defina `A13N_ENVD_EGRESS_MODE=controlled` e forneça uma política `egress` em `session.open`.
