---
title: Provedores e configuração de runtime
sidebarTitle: Provedores e runtime
description: Configure runtimes de Local Envd e Docker no Host, compartilhe daemons e separe o fechamento do runtime da destruição do destino.
---

Configure um provedor em três partes: a receita descreve o destino; os parâmetros da conta e as credenciais dão acesso ao backend; e o runtime mantém os clientes compartilhados. Comece por [Escolha um backend](index.md#choose-a-backend) e siga a configuração correspondente abaixo. Use [Plugins de provedor](provider-plugins.md) para adicionar um adaptador próprio.

## Provedores integrados

Escolha o backend e a execução nativa ou via Envd na [tabela de backends](index.md#choose-a-backend). Criação, parada, retomada e exclusão cabem ao gerenciamento do destino. Esta página cobre clientes de runtime gerenciados pelo Host. Para contas de nuvem, preparação de desktops e limites, veja [Provedores de nuvem](cloud-providers.md). Para estender o catálogo, veja [Plugins de provedor](provider-plugins.md).

Mantenha os runtimes compartilhados de dispositivos abertos até todas as execuções terminarem. Cada execução Envd abre uma sessão independente com diretório de trabalho fixo. A sessão mantém seus recursos de execução, enquanto o Host fornece a autorização do inquilino e aloca os contêineres. Antes de implantar um sandbox ou controle de saída de rede, confira os [pré-requisitos e verifique a imagem](../a13n-envd/egress.md#verify-a-sandbox-image).

## Runtime do Local Envd

Instale um binário `a13n-envd` compatível e construa o runtime do Host:

```python
from a13n_harness.providers.environment.local_envd.runtime import (
    LocalEnvdProviderRuntime,
    TemporaryLocalEnvdRuntimeAllocator,
    resolve_a13n_envd_executable,
)

runtime = LocalEnvdProviderRuntime(
    executable=resolve_a13n_envd_executable(),
    allocate_private_runtime=TemporaryLocalEnvdRuntimeAllocator(),
)
```

O resolvedor procura primeiro um caminho explícito, depois `A13N_ENVD_EXECUTABLE` e por último o executável `a13n-envd` da plataforma no `PATH`. Defina a variável no processo do Host. A biblioteca não carrega `.env`, não instala o binário e não recorre a Direct Local.

Passe `runtime` ao conector Local Envd. No primeiro uso, ele inicia um dispositivo compartilhado e verifica a compatibilidade exata entre daemon e cliente. Cada execução aberta recebe uma sessão independente. Feche as execuções após o uso e chame `await runtime.close()` ao encerrar o Host.

Selecione as configurações de sandbox e saída de rede antes de adquirir uma execução. O Envd as aplica no limite imposto pela conta do Host, pelo contêiner ou pela VM. A construção do runtime não testa o isolamento nativo. Siga o [exemplo do Local Envd](examples.md#local-envd) ou execute o provedor real com `make local-envd-test`.

## Execução no Docker

Para um destino Docker gerenciado:

1. Aponte `DockerConnectionConfiguration.docker_host` para o Engine acessível ao Host. Uma reconexão exige acesso ao mesmo Engine. A [implantação Compose do Service](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose) mostra como o processo sem root acessa o socket.
2. Escolha o modo de execução. A `DockerRecipe` usa `execution="native"` (Docker exec) por padrão. Para usar o daemon Envd da imagem, defina `execution="envd_http"`.
3. Confira a [imagem padrão](../a13n-service/environments.md#docker-image-versions). Nas versões estáveis e RC do Service, a `DockerRecipe` usa `ghcr.io/converge-ai-labs/a13n-sandbox:1.0.0` por padrão. As compilações do Service a partir do código-fonte, as versões de desenvolvimento e a `DockerEnvironmentConfiguration` do Harness usam a tag `:dev` por padrão.
4. Adicione limites de recursos e, opcionalmente, bind mounts do Host. Os caminhos `source` já devem existir na máquina do Engine. `read_only` é verdadeiro por padrão, e volumes nomeados do Docker não são aceitos. Mantenha `/workspace` e os metadados privados de comandos no sistema de arquivos do contêiner.
5. Crie o destino, salve seu estado e abra um conector. Baixar ou reconstruir uma tag de imagem não substitui um contêiner existente.

A política padrão `pull_policy="if_missing"` baixa somente imagens ausentes. `"never"` retorna `environment_image_missing` se a imagem estiver ausente. Use um digest imutável quando precisar identificar exatamente a imagem. A seleção de usuário na execução nativa testa, nesta ordem, `user` explícito na receita, `ai.a13n.environment.user` e `USER` da imagem. A imagem padrão de sandbox seleciona UID/GID 1000.

Imagens nativas personalizadas precisam de Linux, Python 3.10+, o shell configurado e permissões de escrita em `/workspace` e `/tmp/a13n`. Consultas com regras git-ignore exigem Git. `init_script` roda em contêineres novos. Se a inicialização falhar, ela não é repetida automaticamente. O timeout das requisições auxiliares difere do limite de duração do shell comum. Coloque variáveis comuns em `environment` e mantenha segredos fora da receita. `memory_gb` usa GB decimais e `cpus` mede núcleos. `disable_network=true` seleciona a rede `none` do Docker. A destruição preserva os dados externos de bind mounts.

Para EIP por HTTP, configure `envd_http` com um host acessível pelo worker e um endereço de escuta. O Service preserva o entrypoint da imagem e publica a porta `8888` do contêiner em uma porta do Host atribuída pelo Docker. Use uma imagem Envd compatível e mantenha a rede habilitada. A imagem controla as identidades de execução, por isso essa rota rejeita `user` da receita. Adicione `desktop: true` para verificar que o desktop pode ser observado e já aceita entrada. HTTP sem TLS exige loopback ou uma conexão privada explicitamente confiável. Para os passos no Console, siga [Crie um desktop Docker](../a13n-service/computer-use.md#create-a-docker-desktop).

Para Envd sem interface gráfica, selecione uma tag oficial `-slim` compatível com a implantação e configure `execution="envd_http"` com `desktop=false`. A inicialização de gerenciamento e a leitura de credenciais só dependem de shell POSIX e utilitários básicos. As operações de arquivos do Docker nativo também exigem Python no contêiner.

Para usar uma base personalizada, construa uma imagem explicitamente compatível: instale um binário Envd compatível e o `a13n-sandbox-entrypoint` comum, prepare o usuário da sessão e um workspace gravável e selecione o wrapper e o comando do daemon no Dockerfile. O Service inicia a imagem como root, usando seu entrypoint e comando declarados, e exige Envd pré-instalado. Combine a arquitetura e os requisitos do binário com o espaço de usuário da imagem. Por exemplo, use um binário glibc com um espaço de usuário glibc. Imagens de desktop precisam ainda do inicializador do desktop e de suas dependências.

Um Host que integra a biblioteca pode fornecer seu próprio cliente do Engine:

```python
import docker
from a13n_harness.providers.environment.docker.runtime import DockerProviderRuntime, DockerSDKEngine

engine = DockerSDKEngine(docker.from_env())
runtime = DockerProviderRuntime(engine=engine)
# Construct and use Environment instances with this runtime, then:
# await engine.close()
```

Mantenha o Engine emprestado aberto até que seus usuários terminem e feche-o no encerramento do Host. Autenticação no registro, gerenciadores de credenciais, espelhos e proxies seguem a configuração do cliente Docker.

A execução nativa sobrescreve o entrypoint da imagem, habilita o init do Docker e mantém o contêiner ativo entre execuções. Caminhos relativos começam em `/workspace`. Caminhos absolutos apontam para o contêiner, e o Harness acrescenta o prefixo agregado da montagem. Fechar a execução libera as observações locais e preserva o contêiner e os processos em segundo plano. A reentrada usa o contêiner salvo. A ausência confirmada exige uma decisão explícita de gerenciamento. Se uma verificação de status falhar por um erro de rede transitório, repita a consulta antes de concluir que o destino foi destruído.

Docker nativo oferece operações com arquivos, shell, controle de processos e observação da saída. Portas e controle de desktop exigem `envd_http`. Editar uma receita nativa existente não instala um daemon. Com EIP por HTTP, fechar a sessão mantém o desktop, enquanto parar e iniciar preserva os arquivos e recria o estado da interface gráfica. Consulte o [contrato da imagem de desktop gerenciada](../a13n-envd/sandbox.md#managed-docker-desktop-in-service) para inicialização e permissões.

## Provedores de nuvem

Veja [Configuração e limites dos provedores de nuvem](cloud-providers.md#cloud-providers).

### Reconexão e ciclo de vida

Veja [Configuração e limites dos provedores de nuvem](cloud-providers.md#reconnection-and-lifecycle).

### Execução no E2B

Veja [Configuração e limites dos provedores de nuvem](cloud-providers.md#e2b-runtime).

### Preparação do desktop no E2B

Veja [Configuração e limites dos provedores de nuvem](cloud-providers.md#e2b-desktop-preparation).

### Daytona

Veja [Configuração e limites dos provedores de nuvem](cloud-providers.md#daytona).

### Modal

Veja [Configuração e limites dos provedores de nuvem](cloud-providers.md#modal).

### Vercel Sandbox

Veja [Configuração e limites dos provedores de nuvem](cloud-providers.md#vercel-sandbox).

### Fly.io Sprites

Veja [Configuração e limites dos provedores de nuvem](cloud-providers.md#flyio-sprites).

### boxd

Veja [Configuração e limites dos provedores de nuvem](cloud-providers.md#boxd).

### kosa8

Veja [Configuração e limites dos provedores de nuvem](cloud-providers.md#kosa8).

### Configuração em aplicações com Harness integrado

Veja [Configuração e limites dos provedores de nuvem](cloud-providers.md#embedded-configuration).

### Validação na nuvem

Veja [Configuração e limites dos provedores de nuvem](cloud-providers.md#cloud-validation).

## Catálogo e plugins de provedores

Siga [Catálogo e plugins de provedores](provider-plugins.md#provider-catalog-and-plugins) para selecionar ou publicar um plugin confiável.
