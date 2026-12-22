---
title: Use o navegador do host
description: Ative a automação visual do Chromium em um host Linux ou macOS, assuma o controle para fazer login e anote capturas de tela para o agente.
---

Use o navegador do host quando o agente precisar operar um site ou quando você quiser revisar uma página com ele. Primeiro, [inicie a WebUI](webui.md#start-the-server). O navegador automatizado roda no host do servidor, separado do navegador que você usa para ver a WebUI.

## Navegue no host

O painel **Navegador** permite acompanhar a janela nativa do Chromium enquanto o agente navega no servidor. No Linux, aparece um desktop privado compartilhado. No macOS, aparece apenas a janela do navegador que pertence à conversa. O recurso exige host Linux ou macOS, compartilhamento do computador e uma execução em Controle total. Navegadores no Windows podem acompanhar um host compatível; o Windows não hospeda esse desktop.

### Configuração inicial

1. [Instale os componentes do host](#install-host-components) na máquina que roda a WebUI. Nos dispositivos clientes, basta um navegador comum. Mantenha o compartilhamento do computador ativo ao iniciar a WebUI.
2. Inicie a WebUI com `browser.mode: auto`, o padrão. O Harness UI detecta os componentes instalados e prepara o navegador compartilhado. Confira o estado e os componentes em **Configurações → Ambientes → Navegador do Host**. Se a inicialização falhar, resolva o erro e use **Tentar iniciar o navegador novamente**.
3. Abra uma conversa em **Controle total** e peça ao agente que navegue. A execução recebe ferramentas de navegação quando o navegador já está pronto no momento da admissão. A primeira navegação ou criação de aba abre a janela da conversa. Você também pode escolher **Navegador → Abrir navegador**, inclusive durante uma execução.
4. O primeiro uso em tempo real exibe o visor sem mudar o foco do teclado. Se o painel de arquivos ou alterações estiver aberto ou a tela for estreita, escolha **Ver navegador**. Fechar o visor mantém o navegador ativo e impede que o visor abra automaticamente outra vez naquela execução.
5. Para fazer login ou corrigir algo manualmente no Linux, escolha **Assumir controle**, conclua a ação e escolha **Devolver ao agente**. No macOS, escolha **Pausar automação**, use o navegador localmente no Mac e escolha **Retomar automação**.

Ative **Navegador do host** em **Ambientes** na conversa. Use **Configurações → Ambientes → Navegador do Host** para escolher o modo global Automático/Desativado e substituir caminhos de executáveis. Salve e reinicie após mudar essas opções. Conversas comuns, arquivos e shell não reservam páginas de navegador para a conversa. A inicialização do navegador não atrasa a execução. Se ele estiver indisponível, o agente recebe o motivo e continua sem as ferramentas de navegação. Depois de restaurar o navegador, inicie uma nova execução para usá-lo. As ferramentas não são acrescentadas a uma execução ativa.

### Instale os componentes do host

**Linux:** instale Chrome, Chromium ou Edge seguindo as instruções da distribuição ou do fornecedor. Em Debian ou Ubuntu, prepare o TigerVNC com:

```bash
sudo apt-get update
sudo apt-get install --no-install-recommends tigervnc-standalone-server
```

Controles de janela e redimensionamento opcionais para TigerVNC:

```bash
sudo apt-get install --no-install-recommends openbox x11-xserver-utils
```

Instale Chrome, Chromium ou Edge separadamente. Os comandos acima acrescentam a camada de exibição, com VNC e gerenciador de janelas. O Harness inclui cdp-use e gera senhas VNC e autenticação X11; dispensa configuração separada de Node.js, `vncpasswd`, `xauth` e websockify. No Docker, instale os componentes no contêiner ou na imagem do servidor. Quando a interface exibir **Comandos de instalação manual**, execute-os em um shell no host.

Execute sem root e com o sandbox do Chromium ativo. Rodar como root exige `--browser-no-sandbox` ou `A13N_HARNESS_UI_BROWSER_NO_SANDBOX=1`, o que desativa a proteção do sandbox do Chromium. `--browser-sandbox` tem precedência sobre essa variável de desativação. O WayVNC com Sway exige uma conta sem root independentemente dessa escolha.

**macOS:**

1. Instale Chrome, Chromium ou Edge e execute o Harness UI com a conta conectada ao desktop.
2. Escolha **Navegador → Abrir navegador** para abrir uma janela. O Chromium é o único componente de navegador exigido.
3. Para usar a prévia opcional no macOS 14 ou posterior, conceda permissão de gravação de tela ao aplicativo que executa o Harness UI. **Abrir ajustes de gravação de tela do Mac** abre os ajustes do host, onde você concede a permissão.
4. Mantenha o Mac desbloqueado e a janela do navegador visível. Depois de conceder a permissão ou desbloquear o Mac, escolha **Reconectar**. Se o macOS solicitar, reinicie o aplicativo no host.

A prévia captura apenas a janela exata da conversa criada pelo Harness UI, incluindo a barra de endereço real. Se faltar permissão ou a captura falhar, a automação continua disponível. O visor é somente leitura e não encaminha teclado, mouse ou área de transferência. O recurso dispensa o Compartilhamento de Tela e senhas VNC. Credenciais VNC antigas e a antiga variável de ambiente de senha não são usadas.

A captura se limita à janela vinculada. O desktop, navegadores pessoais, a janela de outra conversa, pop-ups em janelas separadas e diálogos nativos ficam fora da prévia. Se a janela vinculada fechar ou deixar de ser identificada, use **Redefinir navegador** para abrir uma nova prévia. Use o zoom local. Durante o controle humano, você pode redimensionar a área visível da página sem mudar a resolução do monitor físico.

### Detecte e selecione executáveis

A seleção automática dá preferência aos navegadores instalados nesta ordem: Chrome, Chromium e Edge. No Linux, a busca usa o `PATH` do servidor. No macOS, verifica `/Applications` e `~/Applications`. Instale os programas ausentes antes de usar **Detectar** ou **Tentar iniciar o navegador novamente**. Após alterar o `PATH` do servidor, reinicie-o.

| Opção de exibição no Linux | Componentes necessários                           | Redimensionamento               |
| -------------------------- | ------------------------------------------------- | ------------------------------- |
| TigerVNC, preferencial     | `Xtigervnc` ou `Xvnc`                             | Suporte opcional a RandR/xrandr |
| x11vnc                     | x11vnc e Xvfb                                     | Desktop de tamanho fixo         |
| WayVNC                     | WayVNC compatível, Sway sem tela e conta sem root | Desktop dinâmico                |

A detecção automática seleciona o primeiro adaptador completo nessa ordem. WayVNC precisa de sockets Unix privados e suporte a visualização com entrada desativada. Os desktops Linux usam diretórios próprios e privados de exibição e execução, isolados do desktop de qualquer usuário conectado. Um gerenciador X11, como Openbox, Fluxbox, IceWM ou twm, permite arrastar e fechar janelas. A navegação básica funciona sem ele.

Para substituir um caminho, abra **Configurações → Ambientes → Navegador do Host**, escolha um executável detectado ou selecione **Outro** e forneça o caminho absoluto. Salve e reinicie. **Automático** limpa o caminho personalizado. Caminhos explícitos inválidos são rejeitados imediatamente. **Detectar** verifica o rascunho atual e atualiza o resultado para componentes obrigatórios e opcionais, sem salvar nem iniciar o navegador. A detecção bem-sucedida ainda pode ser seguida de um erro de inicialização, como uma biblioteca compartilhada ausente ou falta de permissão para a tela.

**Configuração ativa** mostra as opções em uso no aplicativo atual. Mudanças salvas no navegador entram em vigor após reiniciar o Harness UI. **Tentar novamente** usa a configuração ativa sem abrir páginas de conversas.

No macOS, as configurações oferecem o controle opcional **Prévia da janela**. Executáveis e senhas VNC só se aplicam ao Linux.

O perfil compartilhado fica em `<data_root>/browsers/profile`, normalmente `~/.a13n-harness-ui/data/browsers/profile`, sem opção de caminho separado. Conversas e projetos compartilham uma instância e um perfil do Chromium, com janelas e abas de agente separadas. Perfis pessoais não são importados, e diretórios de perfis existentes não são movidos nem mesclados.

No Linux, o navegador gerenciado usa o armazenamento básico de senhas para evitar ficar esperando pelo chaveiro de desktop bloqueado. Senhas e cookies salvos **não são protegidos pelo chaveiro do sistema operacional**. Trate o perfil e seus backups como credenciais. O chaveiro do sistema e o armazenamento de credenciais do macOS não mudam. Reinicie o Harness UI após atualizar para aplicar esse comportamento. O perfil é preservado, mas sites que usavam dados de login criptografados pelo chaveiro podem exigir novo login.

### Inicie e controle o navegador

A visualização começa em modo somente leitura. No Linux, **Assumir controle** pausa as ferramentas do navegador e a coleta de dados de páginas em todas as conversas e dá foco à janela da conversa atual. Só um visor controla a entrada de cada vez. **Devolver ao agente** revoga a entrada humana e exige nova observação da página. Você pode devolver o controle a partir de outra conversa, até mesmo sem abas abertas. Assumir o controle por outra conversa transfere a entrada e dá foco à janela dela, sem reativar as ferramentas do agente.

Cada requisição ao modelo inclui um resumo da disponibilidade do navegador. Durante o controle humano, o agente pode chamar `browser_notify_on_handback` para pedir um aviso sem acessar a página nem ficar esperando. Uma chamada bloqueada a uma ferramenta de página também registra esse aviso. Pedidos repetidos são agrupados. Se o controle já voltou, a ferramenta informa a disponibilidade e não registra aviso futuro. O agente pode terminar trabalho independente ou encerrar o turno sem consultar repetidamente. Ao devolver o controle, somente as conversas inscritas recebem o aviso, inclusive aquelas cujo turno acabou. Assim, o agente pode observar a página novamente e retomar o trabalho relevante. Aprovações pendentes continuam exigindo sua decisão. Parar, arquivar ou limpar o contexto cancela avisos pendentes. Os avisos pertencem ao servidor em execução e ao runtime do navegador. Objetivos concluídos permanecem concluídos.

Para trocar de dispositivo, abra a mesma thread em outro navegador e escolha **Assumir controle aqui**. O controlador anterior perde a entrada e o agente continua em pausa. Só abrir a thread mantém o visor em modo de leitura. Após uma desconexão, escolha **Reconectar controle** para voltar sem tirar o agente da pausa, ou **Devolver ao agente** para retomar a automação.

A barra de ferramentas mostra **Assumindo controle…** enquanto as operações atuais terminam, depois **Conectando controle…** e **Aguardando o primeiro quadro…**. Aguarde **Você está no controle** antes de digitar ou clicar. Durante a conexão, o visor pode manter a imagem anterior com um aviso de espera. Se o tempo limite for atingido, você pode tentar de novo. Também pode devolver o controle enquanto a conexão estiver pendente ou tiver falhado.

No macOS, escolha **Pausar automação** antes de interagir com o navegador real no Mac. A ação pausa as ferramentas do navegador e a coleta de dados de páginas em todas as conversas. Ao terminar, escolha **Retomar automação**. O agente precisa observar a página atualizada antes de seguir. Fechar o visor mantém a automação em pausa. A prévia na WebUI permanece somente leitura durante todo o processo.

No Linux, clique no desktop remoto antes de digitar. O método de entrada do seu dispositivo compõe o texto localmente e cola o texto confirmado no campo remoto. O campo precisa aceitar colagem e o host precisa das fontes adequadas. A transferência de Unicode no Linux exige um servidor com área de transferência estendida, como TigerVNC ou WayVNC. O servidor x11vnc testado não oferece esse suporte.

Durante o controle humano no Linux, as áreas de transferência de texto do desktop em foco sincronizam até 65.536 caracteres. Use HTTPS ou localhost e conceda a permissão de área de transferência no navegador. Atalhos com Command no cliente correspondem a atalhos com Ctrl no Linux. Devolver o controle, desconectar ou fechar o visor interrompe a sincronização. A ponte da área de transferência remota transmite somente texto simples. Seletores de arquivos abrem os arquivos do host.

Depois de assumir o controle, abra **Exibição**. Escolha **Área visível da página** e selecione, gire ou informe um tamanho em pixels CSS para verificar um layout responsivo. A largura mínima do Chromium pode ser maior que a predefinição de celular. O visor informa o tamanho real. O redimensionamento preserva a página e o login e não emula telefone, agente de usuário nem dispositivo de toque.

Em uma tela Linux redimensionável, escolha **Desktop** para alterar o framebuffer virtual. Com x11vnc e Xvfb, o framebuffer é fixo e os ajustes da área visível da página ficam limitados a ele. **Ajustar ao painel** aplica uma vez a área do visor. **Ajuste automático** acompanha essa área após ser ativado explicitamente na sessão de controle atual, sem prolongar a duração do controle. Use **Zoom do visor** para mudar só a escala da visualização, inclusive enquanto observa o agente. Para ajustar o tamanho inicial do desktop Linux, defina `browser.default_display_size: {width: 1280, height: 800}` em `config.yaml`, salve e reinicie.

| Ação                                                              | O que acontece                                                                                                    |
| ----------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| Fechar o painel, trocar de conversa ou terminar a execução        | O navegador continua rodando.                                                                                     |
| **Opções do navegador → Fechar abas da conversa**                 | Fecha as janelas atuais, mas mantém o vínculo da execução para que ela possa reabrir páginas.                     |
| **Redefinir navegador**                                           | Recria a janela da conversa em uma posição visível.                                                               |
| **Reconectar**                                                    | Reconecta o visor sem reiniciar o Chromium.                                                                       |
| Fechar a última aba da conversa                                   | O vínculo continua ativo. O agente pode navegar novamente ou você pode usar Abrir navegador para criar outra aba. |
| Encerrar o Chromium ou perder um processo obrigatório de exibição | O runtime compartilhado e todas as janelas param.                                                                 |

Se apenas a conexão de controle cair, o Harness UI reconecta ao mesmo Chromium em execução e recupera as abas da conversa que continuaram abertas. Observe a página antes de repetir uma ação interrompida: o Harness UI não a reexecuta.

Redefinir o navegador ou restaurá-lo após falha no runtime cria uma sessão nova e somente leitura. Escolha **Tentar novamente** depois que o runtime compartilhado parar. Envie uma nova mensagem na conversa afetada para usar a janela substituta. Ações anteriores não são repetidas e ferramentas em espera falham imediatamente. Ao redefinir uma conversa, as outras preservam suas janelas. Dados de páginas não salvos podem se perder em uma falha. Ao reiniciar o servidor, o modo Automático prepara novamente o navegador compartilhado. Fechar abas individuais durante o controle humano mantém a automação pausada até a devolução. **Fechar abas da conversa** também libera o controle humano se a própria conversa estiver com o controle.

No Linux, quem assume o controle pode ver e operar outras janelas no desktop privado compartilhado. No macOS, a prévia se limita a uma janela, mas logins de sites, senhas salvas e preferências usam o mesmo perfil Chromium entre conversas. As permissões e a rede do navegador pertencem ao host, fora do isolamento do Sandbox. No Linux, o visor usa noVNC. O aviso de código-fonte e licença fica em `/assets/LICENSE.noVNC`, e os demais avisos incluídos ficam em `/third-party-licenses.txt`.

### Capture e anote uma imagem da tela

1. No painel Navegador conectado, clique na câmera, **Capturar e anotar imagem da tela**. O editor congela localmente a imagem atual do desktop Linux ou a prévia do macOS, inclusive os controles do navegador. O navegador continua rodando.
2. Recorte ou adicione setas, formas, traços à mão livre, texto ou mosaico com mouse, caneta ou toque. Para ocultar dados privados, use **Tarja opaca**. O mosaico só aplica um efeito visual.
3. Use **Selecionar** ou o seletor **Anotações** para escolher uma marca. Mova, redimensione, apague com Delete ou ajuste a posição com as setas (Shift para passos maiores). Ctrl/Cmd+Z desfaz, e Ctrl/Cmd+Shift+Z refaz. Shift limita a proporção das formas e os ângulos das setas.
4. Finalize o texto com Ctrl/Cmd+Enter ou cancele com Esc. Fora da edição de texto, **Copiar PNG** ou Ctrl/Cmd+Enter copia o resultado e devolve o foco à conversa.
5. Cole a imagem no campo de mensagem, confira o anexo, adicione suas instruções e envie.

A captura dispensa assumir o controle e mantém o agente trabalhando. O editor suspende apenas a entrada remota e a sincronização de texto deste visor. Antes de copiar, ele aguarda as gravações de texto já solicitadas à área de transferência. Quando estiver pronto para enviar, cole a imagem no campo de mensagem.

As dimensões do PNG seguem o recorte em pixels da imagem original, independentemente do zoom da prévia e da densidade da tela. Os atalhos de teclado editam marcas existentes. Criar marcas ou recortes exige um dispositivo apontador. Se a cópia ou exportação falhar, as edições são preservadas. Tente novamente ou use **Baixar PNG**, que mantém o editor aberto. Ao fechar, confirme se texto ou histórico de alterações serão descartados. A colagem em conversas segue os limites normais de anexos.

## Navegador do dispositivo

Ative **Controle do navegador** ao [conectar um dispositivo](environments-and-projects.md#connect-and-approve-envd). Se já estiver pareado, reinicie o Envd com o comando anterior e `--browser auto` ou defina `A13N_ENVD_BROWSER_MODE=auto`.

Para usar as abas abertas, ative a depuração remota em `chrome://inspect/#remote-debugging` no dispositivo e aceite a solicitação de conexão. Se não encontrar um endpoint, o modo `auto` abre o navegador com um perfil separado.

Em **Ambientes** na conversa, ative **Navegador** ao lado do dispositivo, selecione **Navegador padrão** e aplique as alterações.
