---
title: Hospede o Service com Docker Compose
sidebarTitle: Início rápido
description: Implante o Service localmente com Docker Compose, crie a conta de administrador, conecte um provedor de LLM e execute seu primeiro agente no Console.
---

Parta de um diretório vazio e converse com seu primeiro agente no Console. Tenha à mão Docker com Docker Compose, `curl` e uma chave de API de um provedor de modelos. A stack usa imagens já publicadas e dispensa Python, Node.js e compilação a partir do código-fonte. As chamadas ao modelo usam sua conta no provedor e podem gerar cobranças.

Já tem acesso ao Service? Comece por [Usar o Console](use-platform.md) ou [Conectar sua aplicação](connect-application.md).

## Inicie com Docker Compose

Execute os comandos abaixo no terminal. Eles criam um diretório, baixam o arquivo do Compose e aguardam a stack passar nas verificações de integridade:

```sh
mkdir a13n-service
cd a13n-service
curl -fL https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/deploy/docker/compose/a13n-service.yaml -o a13n-service.yaml
docker compose -f a13n-service.yaml up -d --wait --pull always
curl -fsS http://127.0.0.1:8080/readyz
```

A resposta da verificação de prontidão deve conter `"status":"ready"`. Abra <http://127.0.0.1:8080> para usar o Console. Se a inicialização falhar, consulte [Solução de problemas](#troubleshooting) antes de continuar.

A stack executa Service, Console, PostgreSQL e Redis. Ela expõe apenas o endereço de loopback acima e monta o socket do Docker do host, dando ao Service acesso ao Docker dessa máquina. Quando consegue acessar o Docker Engine, o Service prepara um provedor Docker e o modelo de ambiente `Linux Sandbox` para cada workspace. A primeira conversa, que usa apenas o modelo, não precisa de sandbox.

O [arquivo Compose do repositório](https://github.com/converge-ai-labs/agent-foundation/blob/main/deploy/docker/compose/a13n-service.yaml) seleciona a imagem publicada com a tag `latest`. Os arquivos distribuídos com cada versão fixam a imagem correspondente. Se você tem uma cópia do repositório, `make compose-up` inicia a mesma stack e imprime a URL do Console.

## Cadastre a conta de administrador

1. Abra o Console e faça o cadastro com seu e-mail e uma senha de pelo menos **8 caracteres**. Não há uma conta de administrador padrão.
2. Após o login automático, continue na organização e no workspace recém-criados.
3. Guarde suas credenciais para os próximos acessos. Reinicializações preservam sua conta e seus dados. Outros usuários entram por [convite](identity.md#invitations).

A primeira pessoa a se cadastrar se torna administradora. Durante a configuração local, mantenha a stack acessível só pelo endereço de loopback. Se outras pessoas puderem acessar a implantação antes de você abrir o Console, [inicialize-a com o comando de administração](#initialize-a-shared-deployment) antes de liberá-la.

## Adicione um modelo

1. Abra **Models → Add model**. Se ainda não houver um provedor conectado, o formulário de conexão abrirá diretamente. Caso contrário, escolha **Connect a new provider**.
2. Escolha um tipo de provedor, como OpenAI ou Anthropic, informe a chave de API e selecione **Connect provider**.
3. Escolha um modelo do catálogo ou selecione **Custom model** e informe o ID do modelo no provedor.
4. Dê um nome ao modelo, confira o ID no provedor e a API e selecione **Add model**. Para um servidor compatível com OpenAI, selecione a API que ele aceita, como **OpenAI Chat Completions**.

Escolha um modelo que sua conta no provedor tenha permissão para usar. Por padrão, as requisições de saída exigem HTTPS. Para usar um servidor HTTP sem TLS, permita a origem exata em [configurações de requisições de saída](configuration.md#outbound-requests). Consulte os tipos de provedor disponíveis em [Modelos](models.md).

## Crie e teste um agente

1. Abra **Agents → Create manually**.
2. Dê a ele o nome `Project notes`, selecione seu modelo e insira as instruções: `Turn project notes into two concrete next steps. Keep the answer brief.`
3. Selecione **Create agent**. O Console salva a configuração inicial como uma revisão imutável em **Versions**.
4. Escolha **Try agent** e envie: `Draft ready; review pending; release planned for Friday. What should I do next?`
5. Aguarde a resposta e envie: `Make the first step more specific.`

Agora você tem um agente salvo e uma thread com o histórico da conversa. O texto exato depende do modelo: confira se a primeira resposta se baseia nas notas e se a segunda leva em conta o contexto anterior. Para esse fluxo, bastam um modelo e as instruções. Adicione ferramentas, ambientes e memória à medida que a tarefa exigir.

Continue em [Usar o Console](use-platform.md) para voltar à thread, criar ramificações e responder a perguntas ou pedidos de aprovação.

## Use a API

No menu do agente, escolha **Connect to app**. Copie a URL do Service e o ID do agente. Siga [Conectar sua aplicação](connect-application.md) para criar uma chave de API do workspace, enviar uma mensagem por SDK ou HTTP e inspecionar a execução no Console.

## Pare, retome ou redefina a stack

Execute os comandos no diretório que contém `a13n-service.yaml`:

```sh
# Stop containers and keep the data volumes.
docker compose -f a13n-service.yaml down

# Start again with the same accounts, conversations, credentials, and files.
docker compose -f a13n-service.yaml up -d --wait
```

Mantenha o mesmo projeto do Compose e os mesmos volumes. Para atualizar, escolha a versão de destino e siga o [procedimento de backup e atualização no Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#backups-and-upgrades).

Para redefinir a stack, primeiro [exclua os ambientes gerenciados](environments.md#stop-rename-and-delete) pelo Service. Os contêineres desses ambientes ficam fora da stack do Compose, e o Service usa seus registros para removê-los. Depois, execute `docker compose -f a13n-service.yaml down --volumes` para **excluir permanentemente todos os dados da stack**. Na próxima inicialização, cadastre uma nova conta de administrador.

## Solução de problemas

| O que você vê                                         | O que fazer                                                                                                                                                                                                                 |
| ----------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A porta 8080 está ocupada                             | Inicie com `A13N_PORT=8081 docker compose -f a13n-service.yaml up -d --wait` e abra <http://127.0.0.1:8081>. Mantenha essa configuração de porta nas próximas inicializações.                                               |
| A inicialização não termina                           | Consulte `docker compose -f a13n-service.yaml ps -a` e `docker compose -f a13n-service.yaml logs service`. Aguarde o Service concluir a migração e ficar pronto.                                                            |
| A resposta de prontidão contém `"degraded":["redis"]` | Confira o contêiner do Redis e a conexão. O Service continua pronto para uso, com a aceleração do Redis degradada.                                                                                                          |
| O Console pede login                                  | A implantação já foi inicializada. Use a conta que você cadastrou; reiniciar a stack não apaga o cadastro.                                                                                                                  |
| O modelo não responde                                 | Confira a chave do provedor, o ID do modelo no provedor, a API selecionada e as permissões da conta. Para um endpoint HTTP sem TLS, confira se a [origem foi permitida explicitamente](configuration.md#outbound-requests). |

## Implante o Service

Em uma implantação compartilhada, configure a URL pública e o acesso antes de expor o Service. Disponibilize PostgreSQL, Redis, armazenamento de objetos compartilhado e uma chave de criptografia conforme os requisitos de [infraestrutura](configuration.md#required-infrastructure).

Escolha um guia de implantação:

- [Host único com Docker Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose#single-host-deployment-with-native-docker): execute a stack em uma máquina e use o Docker Engine dela para os ambientes.
- [Kubernetes com Helm](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes): use Deployments separados para o plano de controle e os workers, com um Job para as migrações. O guia inclui valores para um cluster kind local.

O Service está disponível como pacote Python `a13n-service`, imagem `ghcr.io/converge-ai-labs/a13n-service` para `linux/amd64` e `linux/arm64` e chart Helm `oci://ghcr.io/converge-ai-labs/charts/a13n-service`. Siga o guia escolhido até que `/readyz` indique que o Service está pronto.

## Inicialize uma implantação compartilhada

Use `bootstrap` para criar a conta de administrador antes de liberar o acesso a uma implantação ainda não inicializada. Para a stack do Compose acima, aguarde o Service iniciar e execute os comandos no diretório que contém o arquivo YAML:

```sh
docker compose -f a13n-service.yaml exec service \
  a13n-service --config /app/service.toml bootstrap --email admin@example.com
docker compose -f a13n-service.yaml restart service
```

Substitua `admin@example.com` pelo seu e-mail. O comando solicita uma senha e imprime, em JSON, os IDs da organização, do workspace e do usuário. A reinicialização prepara a configuração padrão do workspace criado por `bootstrap` na CLI. Em outra implantação, execute o mesmo comando `a13n-service` dentro do contêiner configurado do Service e reinicie-o com as ferramentas dessa implantação.

Entre na URL pública configurada e [adicione um modelo](#add-a-model). As requisições de autenticação do navegador usam a origem pública do Service. Quando a URL pública usa o endereço de loopback, `localhost` e `127.0.0.1` são equivalentes.
