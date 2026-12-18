---
title: Configure o provisionamento de workspaces
description: Provisione automaticamente modelos padrão de sandbox Docker ou Kubernetes e recursos pré-configurados sempre que um workspace do Service for criado.
---

Use esta configuração de implantação para criar recursos de execução padrão Local ou Docker para workspaces. O provisionamento automático funciona somente com a função `all`. Em implantações com processos de controle e workers separados, configure os recursos explicitamente. Antes de ativar o provisionamento Docker, configure o acesso ao Docker Engine. Depois de criar os recursos, valide a configuração iniciando um ambiente.

## Provisionamento de workspaces

A criação automática de provedores e modelos Local ou Docker só ocorre na função `all`. Nas configurações genéricas, os dois tipos vêm desativados. A pilha Compose fornecida com acesso ao socket ativa Docker e mantém Local desativado. Em implantações com processos de controle e workers separados, configure os recursos de execução explicitamente.

Para inicializar o Docker, dê ao processo do Service acesso ao Engine desejado via `environments.docker_host` ou pelo seu ambiente Docker. A instalação da CLI não concede esse acesso. Em seguida, ative o provisionamento:

```toml
[provisioning.docker]
enabled = true
```

O modelo padrão usa a imagem de sandbox validada pelo Service e `pull_policy = "if_missing"`. Na criação do workspace, o provisionamento registra os metadados do provedor e do modelo padrão. Ao iniciar uma instância do ambiente, o Docker baixa a imagem se for necessário e inicia o contêiner. Alterações posteriores nas configurações preservam os modelos existentes: para modificá-los, use o Console ou a API. As instâncias existentes mantêm suas imagens.

Para usar uma imagem compilada localmente a partir de uma cópia do repositório:

1. Execute `make image-sandbox` na raiz do repositório.
2. Salve este arquivo de configuração complementar como `compose.local.yaml` na raiz:

```yaml
services:
  service:
    environment:
      A13N_PROVISIONING__DOCKER: '{"enabled":true,"image":"a13n-sandbox:local","pull_policy":"never"}'
```

3. Inicie a pilha com os dois arquivos:

```sh
docker compose -f deploy/docker/compose/a13n-service.yaml -f compose.local.yaml up -d --wait
```

Para implantar diretamente com TOML, informe os mesmos campos `image` e `pull_policy` em `[provisioning.docker]`. Use `if_missing` para imagens de um registro. As variáveis de ambiente substituem o objeto JSON inteiro. O atalho antigo `A13N_DOCKER_ENVIRONMENT_IMAGE` deixou de ser lido.

Ative a execução Local somente em implantações de desenvolvimento e informe um caminho raiz absoluto:

```toml
[provisioning.local]
enabled = true
root = "/srv/a13n/environments"
```

A execução Local ocorre diretamente no host do worker, sem isolamento. A desativação preserva diretórios e recursos, mas impede novas execuções com Local. Desativar o provisionamento Docker mantém disponíveis os provedores Docker configurados manualmente. Consulte [provisionamento de workspaces](environments.md#workspace-provisioning) para saber como funcionam as novas tentativas e a atribuição de propriedade dos recursos.
