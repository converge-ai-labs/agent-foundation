---
title: Exemplos de provedores integrados
sidebarTitle: Exemplos integrados
description: Execute exemplos Python de Direct Local, sandboxes do sistema operacional com Local Envd, gerenciamento de contêineres Docker e operações de arquivos e shell.
---

Execute [`examples/environment-provider`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/environment-provider) para ver quem cria um destino, quem abre uma execução e o que permanece depois do fechamento. Comece com Direct Local para escrever e reler um arquivo offline. Os demais exemplos acrescentam um daemon local, um contêiner Docker gerenciado ou uma conexão remota. Eles usam o Harness para execução e o Service para gerenciar o Docker, sem agente nem credenciais de modelo. Para backends na nuvem, veja [Provedores de nuvem](cloud-providers.md#cloud-providers).

## Instalação

Em um checkout do repositório, com Python 3.13 ou posterior e `uv`, instale o projeto de exemplo independente:

```bash
cd examples/environment-provider
uv sync --locked
```

Execute os comandos abaixo a partir desse diretório, salvo indicação em contrário. O projeto instala `a13n-harness` para executar operações e `a13n-service` para criar e destruir contêineres Docker. Ao copiar a aplicação completa, mantenha os dois pacotes. A execução por si só precisa apenas do Harness.

## Direct Local

Escolha um diretório de workspace. O exemplo cria o diretório, se necessário, e grava `provider-example.txt`, substituindo o arquivo se ele já existir:

```bash
uv run environment-provider-example direct_local --workspace /absolute/path/to/workspace
```

Confira `read: hello from direct_local`, `state: none` e `workspace preserved: True` na saída. Depois que o comando terminar, inspecione `provider-example.txt` no workspace.

O programa cria um conector, abre uma execução, grava e lê `/provider-example.txt` e fecha a execução. O arquivo e o diretório continuam sob controle do Host. Direct Local usa a conta do Host e não oferece isolamento no nível do sistema operacional.

## Local Envd

Instale ou compile o executável nativo conforme [Operação do Envd](../a13n-envd/index.md) e passe seu caminho absoluto:

```bash
uv run environment-provider-example local_envd --executable /absolute/path/to/a13n-envd
```

Confira `read: hello from local_envd` e verifique que o workspace permaneceu no lugar. Adicione `--workspace /absolute/path/to/workspace` para escolher o diretório. O padrão é `.environment-provider-example/local-envd-workspace` dentro do diretório atual. Se omitir `--executable`, a resolução consulta `A13N_ENVD_EXECUTABLE` e depois `PATH`.

Observe os dois ciclos de vida aninhados: `LocalEnvdProviderRuntime` mantém o dispositivo local, e cada abertura do conector mantém uma sessão independente com diretório de trabalho fixo. Fechar a execução libera a sessão. Em seguida, o exemplo fecha o runtime do Host e mantém o workspace no lugar.

## Docker

Inicie um daemon Docker acessível à sua conta. A partir da raiz do repositório, compile a imagem padrão do exemplo e execute a variante do Docker:

```bash
make image-sandbox
cd examples/environment-provider
uv run environment-provider-example docker
```

A imagem é `a13n-sandbox:local`. Use `--image IMAGE` para escolher outra imagem compatível. Confira que `first read` e `re-entry read` têm o mesmo valor e que a saída termina com `target destroyed: True`.

Acompanhe o ciclo de vida no exemplo:

1. Crie um contêiner com o provedor de gerenciamento e guarde o estado retornado.
2. Construa um conector com esse estado. Abra uma execução para gravar um arquivo e outra para lê-lo.
3. Feche cada execução sem remover o contêiner.
4. Chame explicitamente `destroy()` no provedor de gerenciamento para remover o destino.

Em um Host de produção, publique o estado de gerenciamento antes de abrir a execução. Se a alocação falhar ou for cancelada, recupere a referência observada com `observed_environment_state(error, fallback)` e publique-a. A execução não grava o estado de gerenciamento, não reinicia um destino parado e não substitui um destino ausente. Veja [Ciclo de vida](lifecycle.md) para o fluxo de publicação sob responsabilidade do Host.

## Uso com o Harness

Depois que o Host preparar um conector e construir um executável do Harness, envolva o conector na implementação `PreparedSource` do [guia de ambientes do Harness](../a13n-harness/environments.md#supply-a-source). O trecho de integração pressupõe que esses objetos já existam:

```python
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

O Harness abre e fecha uma execução nova para cada montagem usada. Adicione `DynamicEnvironmentCapability` para disponibilizar ferramentas de ambiente ao modelo. Para um fluxo offline completo com agente, use o [exemplo de aplicação com agente](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app).

## Envd por HTTP e WebSocket

Com um executável nativo disponível, execute a demonstração de um dos transportes no diretório do exemplo. Ajuste o caminho do executável se o binário estiver em outro local:

```bash
uv run environment-provider-example remote_envd_demo \
  --transport http --executable ../../target/debug/a13n-envd
uv run environment-provider-example remote_envd_demo \
  --transport websocket --executable ../../target/debug/a13n-envd
```

Cada demonstração inicia seu próprio daemon temporário, grava e lê em sessões distintas do mesmo conector e informa `independent Sessions: True`. O fechamento da execução preserva o daemon. Depois, o código de operação da demonstração para o daemon e remove o workspace temporário.

Para se conectar a um daemon existente ou implementar seu próprio handler WebSocket no Host, veja [Envd remoto](remote-envd.md).

## Validação

Use o comando Direct Local acima como teste básico offline. Os exemplos Envd e Docker exigem seus respectivos runtimes. Ao alterar os projetos de exemplo independentes, execute `make examples-check-all` na raiz do repositório para rodar o lint, a checagem de tipos, os testes e as compilações.
