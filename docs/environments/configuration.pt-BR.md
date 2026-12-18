---
title: Configuração de provedores
description: Valide configurações, receitas e credenciais para provisionar e conectar ambientes locais, em contêineres ou na nuvem.
---

Escolha primeiro um [backend](index.md#choose-a-backend). Depois, prepare separadamente os parâmetros do destino, a configuração da conta e as credenciais:

| Entrada                                       | O que incluir                                 | Exemplo                                                  |
| --------------------------------------------- | --------------------------------------------- | -------------------------------------------------------- |
| Configuração do destino (`environment_model`) | Parâmetros do workspace e da execução         | Diretório raiz, montagens do contêiner, métodos exigidos |
| Configuração da conta (`configuration_model`) | Localização do backend e seleção de conta     | Docker Engine, domínio E2B, endpoint HTTP                |
| Credencial (`credential_model`)               | Segredo atual de acesso                       | Chave de API ou token HTTP do EIP                        |
| Dependência de runtime                        | Conexão ou runtime ativo gerenciado pelo Host | Dispositivo Local Envd compartilhado                     |
| `EnvironmentState`                            | Referência salva ao destino selecionado       | Identidade do contêiner ou sandbox                       |

Chame `definition.execution_connector(recipe, configuration=..., credential=..., state=...)` para validar as entradas e construir o conector. Quando estiver pronto para adquirir os recursos de execução, chame `open()`. Para reutilizar uma conexão gerenciada pelo Host, passe `runtime=...` junto da configuração da conta e omita `credential`.

Crie ou inicie destinos gerenciados em uma etapa separada: `management.open_provider(configuration=..., credential=...)` adquire o cliente de gerenciamento. Siga as etapas de [Ciclo de vida e estado](lifecycle.md). Salve o estado do destino para conexões futuras e mantenha clientes ativos na memória. Para continuar uma sessão Envd existente, use uma [referência de recuperação de sessão](remote-envd.md#state-concurrency-and-recovery) separada.

As seções abaixo explicam as escolhas em cada backend. Consulte a [referência de campos gerada](configuration-reference.md) para esquemas completos, valores padrão e limites numéricos.

## Conexões de saída do Host

Para usar um proxy HTTP, defina `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` ou `NO_PROXY` no ambiente do processo Host. As variantes em minúsculas também são aceitas. Essas configurações roteiam as conexões HTTP do Host. Configure separadamente a [saída de rede da sessão](../a13n-envd/egress.md) para comandos executados no dispositivo.

Mantenha a verificação TLS ativa e use uma CA confiável nos endpoints HTTPS privados. Definir `A13N_OUTBOUND_TLS_VERIFY=false` antes de construir um cliente HTTP gerenciado desabilita a verificação de certificado e nome de host. Clientes existentes ou fornecidos externamente, SDKs de provedores e transportes WebSocket mantêm suas próprias configurações TLS. Veja [Envd remoto](remote-envd.md#connect-to-an-existing-http-daemon) para configurar o endpoint e a CA.

## Direct Local

1. Defina `root.path` como um diretório absoluto existente no Host, conforme o [início rápido](getting-started.md).
2. Mantenha a configuração padrão, limitada a arquivos, ou adicione executáveis permitidos pelo [exemplo de comandos](commands.md).
3. Para aceitar sintaxe de shell, adicione um perfil com ID único, caminho absoluto para o executável, argumentos fixos (se necessário) e dialeto `posix` ou `powershell`. Habilite explicitamente o modo de login para um shell POSIX compatível. Perfis PowerShell não oferecem esse modo.
4. Configure o acesso às variáveis de ambiente. O padrão de `inherit_environment` é falso. Se `allowed_environment_keys` estiver vazio, nenhuma chave poderá ser definida ou removida explicitamente. Liste as chaves permitidas ou use `None` para aceitar qualquer chave.

A configuração da raiz permite gravação. Para expô-la ao Harness como montagem somente para consulta, exclua ações de escrita do limite de permissões da montagem. Direct Local executa sob a conta do Host e não oferece sandbox no nível do sistema operacional. Como não mantém estado, seu conector usa `state=None`.

Os limites de recursos do provedor controlam valores de arquivo, processos concorrentes, tempo decorrido de comandos e saída retida. Eles são independentes dos limites de exibição das ferramentas. Consulte os valores padrão na [referência de campos](configuration-reference.md).

## Local Envd

Configure Local Envd em dois níveis:

1. **Inicie o dispositivo.** Forneça `LocalEnvdLaunchConfiguration` ao runtime do Host: identidade de execução, sandbox do sistema de arquivos, modo de rede, diretório padrão, raízes de executáveis, perfis de shell e limites de recursos. As raízes de executáveis e os perfis de shell começam vazios. O [limite imposto pelo Host](../a13n-envd/isolation.md) determina quais recursos de isolamento estão disponíveis.
2. **Selecione a sessão e a visão do diretório.** Coloque a política de inicialização em `LocalEnvdEnvironmentConfiguration.session`: diretório de trabalho, sandbox, `egress_mode`, `egress`, ciclo de vida e seleção de comandos. O `working_directory` externo seleciona a visão do diretório. `required_methods` e `expected_boundary` validam a execução resultante. Um proprietário compartilhado da sessão no Host permite que várias visões usem a mesma sessão. A política do sistema de arquivos decide o que o worker pode acessar; o diretório da visão só define onde o trabalho começa.

Se você omitir o diretório de trabalho, vale o padrão do dispositivo. Se o Host persistir seleções da execução, resolva um diretório explícito antes de aceitar o trabalho. Os limites de saída precisam ser compatíveis: as prévias cabem em cada fluxo, a sessão reserva espaço para ambos e os arquivos temporários de todas as sessões cabem na cota do dispositivo.

Mantenha o `LocalEnvdProviderRuntime` compartilhado ativo até que todas as execuções que o usam fechem. Depois, feche-o separadamente ou saia do seu contexto assíncrono. Fechar uma execução libera o vínculo com a sessão. Na última liberação, o proprietário compartilhado se desconecta da sessão e retém o estado de recuperação. Local Envd está disponível para quem integra a biblioteca e para o Harness UI. O Service não oferece esse provedor.

## Docker

Veja [Execução no Docker](providers.md#docker-runtime) para as configurações de destino, os requisitos da imagem e os clientes compartilhados do Engine. Na referência de campos, `DockerRecipe` gerencia um destino, e `DockerEnvironmentConfiguration` se conecta ao destino selecionado.

## Provedores de nuvem

Veja [Provedores de nuvem](cloud-providers.md) para parâmetros de conta, credenciais, diferenças de execução e preparação de desktops. A [referência de campos](configuration-reference.md#cloud-providers) separa os parâmetros de destino fixo do Harness das receitas de gerenciamento do Service, que podem preparar imagens ou snapshots automaticamente. Construir um conector não provisiona um destino cobrável.

### E2B

Veja a configuração e os limites do backend em [E2B](cloud-providers.md#e2b-runtime).

### Daytona

Veja a configuração e os limites do backend em [Daytona](cloud-providers.md#daytona).

### Modal

Veja a configuração e os limites do backend em [Modal](cloud-providers.md#modal).

### Vercel Sandbox

Veja a configuração e os limites do backend em [Vercel Sandbox](cloud-providers.md#vercel-sandbox).

### Fly.io Sprites

Veja a configuração e os limites do backend em [Fly.io Sprites](cloud-providers.md#flyio-sprites).

### boxd

Veja a configuração e os limites do backend em [boxd](cloud-providers.md#boxd).

### kosa8

Veja a configuração e os limites do backend em [kosa8](cloud-providers.md#kosa8).

## Envd remoto por HTTP ou WebSocket

1. Registre ou selecione o dispositivo gerenciado externamente. `RemoteEnvdStateData.device_id` identifica o dispositivo.
2. Defina a política de inicialização em `RemoteEnvdEnvironmentConfiguration.session`, com `egress_mode` opcional e `egress` apenas por referência. Defina o `working_directory` externo para selecionar a visão do diretório, além de `required_methods` e, opcionalmente, `expected_boundary`. As concessões da sessão devem respeitar o limite da implantação do daemon.
3. Configure o transporte. HTTP usa `endpoint` e um `HttpEnvdCredential` separado. WebSocket usa o conector ou runtime autenticado do Host.
4. Abra uma execução para adquirir a sessão e feche-a após o uso. Provisionamento, parada, destruição e renovação do destino continuam sob responsabilidade do proprietário externo.

Os padrões de HTTP são 10 segundos para inicialização, 30 segundos por requisição e 32 requisições em andamento. Conexões privadas sem criptografia exigem habilitação explícita. O WebSocket usa 10 segundos por padrão para conectar. O runtime do Host gerencia a conexão e as configurações de protocolo. Esses timeouts dos provedores são independentes dos padrões do cliente de baixo nível.

Veja [Envd remoto](remote-envd.md) para configurar o transporte ou o [cliente EIP em Python](../a13n-envd/python-client.md) para operar sessões diretamente.
