---
title: Instalação e atualização
description: Instale o Harness UI com uv tool install para usar a TUI no terminal ou a WebUI no navegador. Confira a instalação e veja como atualizar.
---

Para uso diário, instale o pacote publicado. Ele inclui a interface de terminal e os arquivos da WebUI prontos para o navegador. Instale o [uv](https://docs.astral.sh/uv/getting-started/installation/) antes de continuar.

## Instale o Harness UI

1. Instale o Harness UI em um ambiente próprio para a ferramenta:

   ```console
   uv tool install a13n-harness-ui
   ```

2. Confira se o shell encontra o comando:

   ```console
   a13n-harness-ui --help
   ```

   O comando deve mostrar a sintaxe de uso e os subcomandos. Se o shell não encontrar o comando, execute `uv tool update-shell`, reinicie o shell e tente novamente.

3. Abra o diretório em que o agente vai trabalhar e execute:

   ```console
   cd your-repository
   a13n-harness-ui
   ```

   Substitua `your-repository` pelo seu diretório. Na primeira execução, siga [Configure seu primeiro agente](setup.md). O guia termina com uma mensagem de teste para que você possa verificar a conexão com o modelo independentemente das ferramentas de arquivos e shell.

## WebUI

Para usar a mesma instalação no navegador, execute:

```console
a13n-harness-ui webui
```

Abra o link de login exibido e deixe o servidor rodando em primeiro plano. A WebUI tem sua própria configuração guiada. O compartilhamento nativo de arquivos e terminal do host vem ativado; para desativá-lo, inicie com `a13n-harness-ui webui --no-share-computer`. Consulte [WebUI](webui.md) antes de compartilhar o acesso.

### Pré-requisitos do Browser Use

O navegador opcional do host roda no host Linux ou macOS da WebUI, separado do navegador que você usa para acessar a interface. Ele precisa de um navegador compatível e das permissões de tela ou desktop exigidas pela plataforma. Siga a [Configuração do navegador do host](host-browser.md#first-time-setup) para conferir os pré-requisitos, instalar e abrir a primeira página. `--no-share-computer` desativa esse navegador e o compartilhamento nativo de arquivos e terminal.

## Atualize

Atualize em conjunto as instalações que compartilham o mesmo diretório de dados:

1. Encerre os processos da TUI e da WebUI.

2. Se você instalou com `uv tool`, execute:

   ```console
   a13n-harness-ui update
   ```

   O comando exige `uv` no `PATH` e prossegue sem pedir confirmação. No Windows, ele abre uma janela de atualização e termina para que seu executável possa ser substituído. Aguarde a mensagem de sucesso na janela e pressione Enter para fechá-la. No macOS e no Linux, aguarde o fim do comando.

   No Linux, se o diretório de ferramentas do uv estiver em ZFS, o comando adota `UV_LINK_MODE=copy` para evitar erros de clonagem de arquivos. Defina `UV_LINK_MODE` para mudar esse comportamento.

   Para obter o código de saída do instalador em scripts, execute `uv tool upgrade a13n-harness-ui` diretamente. Para atualizar diretamente em ZFS, consulte [Solução de problemas de atualização](automation-and-troubleshooting.md#update-harness-ui-and-the-envd-runtime). No Windows, o código de saída zero confirma apenas que o comando abriu o atualizador. Nos demais métodos de instalação, use o gerenciador de pacotes original.

3. Após atualizar todas as instalações que compartilham os dados, reinicie os aplicativos e recarregue as páginas abertas da WebUI.

Atualize todas as instalações que compartilham dados antes de iniciar a nova versão. Os checkpoints atuais usam o codec `2` para os dados gravados; versões antigas que só leem o codec `1` não conseguem abrir os novos checkpoints. Consulte as notas da versão ao atualizar entre formatos de checkpoint, misturar versões ou voltar a uma versão anterior. Guarde um backup feito antes de uma mudança de formato incompatível.

O Harness UI mostra as versões disponíveis no terminal e em **Configurações → Diagnóstico → Sobre** na WebUI. Para ignorar a verificação em uma única execução, use `--no-update-check`. Para as próximas inicializações, defina `process.update_check: false` no YAML principal. Consulte [Atualizações e logs](automation-and-troubleshooting.md#logs-updates-and-exit).

### Compatibilidade das dependências

Deixe o gerenciador de pacotes atualizar o Harness UI e resolver em conjunto as versões compatíveis do Harness, Stream Protocol, cliente Envd e biblioteca de logs. Se houver conflito, verifique se o ambiente fixa versões específicas e flexibilize essas restrições.

### Ambiente de execução do sandbox

O Controle total dispensa o download do Envd. Quando necessário, inclusive após uma atualização, o Sandbox baixa a versão do daemon que corresponde ao `a13n-envd-client` instalado. Para uma compilação a partir do código-fonte com versão `0.0.0`, informe um executável `a13n-envd` validado. Consulte [Instalação do Envd](../a13n-envd/installation.md).

## Execute a partir do código-fonte

Use este caminho para desenvolver o Harness UI ou reproduzir a documentação da branch `main`. Instale os pré-requisitos de desenvolvimento de [CONTRIBUTING.md](https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md) e execute:

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
make a13n-harness-ui
```

O alvo do Make sincroniza as versões travadas das dependências, reconstrói a [Skill de configuração incluída](skills-and-content-plugins.md#built-in-configuration-skill) e inicia o aplicativo sem verificar atualizações. Execute o mesmo alvo ao trocar de branch. Para reconstruir apenas a Skill após editar a documentação, execute `make a13n-harness-ui-skills`.

O código-fonte desta documentação acompanha a branch `main`. Se houver diferenças em uma versão publicada, consulte a documentação e os metadados daquela versão para saber quais configurações ela aceita.

## Próximo passo

[Configure seu primeiro agente](setup.md), conecte sua conta de modelo e confirme que você recebe uma resposta.
