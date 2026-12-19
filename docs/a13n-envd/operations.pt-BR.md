---
title: Operação de sessões e saída retida
sidebarTitle: Sessões e saída
description: Gerencie o ciclo de vida das sessões Envd, timeouts de inatividade, épocas de recuperação, capacidade de retenção de saída e transferências em blocos.
---

Abra uma sessão para cada escopo de trabalho, leia a saída necessária e feche a sessão quando terminar. A sessão mantém seus comandos, transferências, saídas retidas e histórico de operações. Um daemon atende a várias sessões. O inicializador gerencia o tempo de vida do daemon.

## Verifique a prontidão

1. Crie o diretório privado que abrigará o runtime e configure o [daemon](configuration.md): identidade do dispositivo, diretório de trabalho padrão, política de executáveis, limites e transporte.
2. Inicie o daemon e inicialize uma conexão com o dispositivo. A inicialização retorna o descritor do dispositivo sem abrir uma sessão.
3. Inspecione os métodos e o limite de execução no descritor. Se precisar escolher um diretório de trabalho, navegue pelos diretórios do dispositivo.
4. Abra uma sessão com o diretório escolhido e os métodos necessários e aguarde a prontidão antes de enviar trabalho.
5. Salve a geração do dispositivo, a identidade da sessão e os comprovantes das operações juntos para consultar e reconciliar o mesmo trabalho mais tarde.

Mantenha o escopo ativo com o keepalive da sessão. Por padrão, a sessão expira após uma hora de inatividade, sem duração máxima. Consulte a política efetiva de ciclo de vida no descritor da sessão. Para se reconectar à mesma sessão, faça a operação explicitamente, na mesma geração e antes do prazo, com uma época de proprietário mais recente. Depois de restaurar o transporte, use os descritores salvos para se reconectar explicitamente às sessões retidas.

Feche a sessão quando o escopo terminar. A limpeza mantém as outras sessões e os arquivos do workspace. A admissão de sessões e as cotas agregadas do dispositivo limitam a concorrência. Uma limpeza com falha continua consumindo capacidade até que a liberação seja confirmada.

O diretório de trabalho define os caminhos padrão. O acesso aos outros caminhos do dispositivo segue a conta de execução e as concessões do sandbox. Para cargas que não confiam umas nas outras, use contas externas, contêineres ou sandboxes separados. Veja [Limites de execução](isolation.md).

O [cliente EIP em Python](python-client.md) oferece gerenciamento de sessões por escopo e uma tabela de métodos. Configure os timeouts do cliente e do daemon separadamente.

## Reinicie depois de instalar uma versão

Use `a13n-envd daemon` com um gerenciador de serviços externo e solicite a reinicialização pelo gerenciador depois da instalação. Use `a13n-envd supervise` se a implantação não contar com um gerenciador confiável. Ao longo da própria vida, o supervisor nativo substitui o daemon encerrado no máximo três vezes, com intervalos de um, dois e quatro segundos. Uma parada solicitada pelo operador drena e libera o processo filho sem substituí-lo. O transporte stdio continua sob controle do chamador.

Se as três substituições por falha se esgotarem ou uma reinicialização aceita não confirmar a identidade do novo filho após drenar o daemon anterior, o supervisor encerra com erro e seu endpoint local de reinício fica indisponível. Inspecione o log de inicialização do launcher ou da máquina convidada e corrija a falha. Em seguida, peça ao gerenciador externo do serviço ou contêiner que inicie outro `a13n-envd supervise` com os mesmos argumentos confiáveis, estado de instalação, arquivos de credenciais e workspace. O novo processo tem seu próprio limite de substituições. `a13n-envd restart` não reativa um supervisor encerrado. Verifique a prontidão autenticada via EIP e abra novas sessões antes de continuar. Se o provedor não puder reiniciar o destino, siga o procedimento explícito de substituição da instância.

Depois de instalar atomicamente uma versão no caminho original do executável, solicite a reinicialização para a versão desejada sob a mesma conta:

```sh
a13n-envd restart --runtime-dir /run/a13n-envd-state --version 0.12.0
```

Por padrão, o diretório de runtime é `A13N_ENVD_RUNTIME_DIR`. O comando verifica a versão instalada antes de parar o daemon antigo. Se a versão escolhida já estiver em execução, a chamada retorna sucesso sem outro reinício. Assim, é possível repeti-la se o comprovante se perder. Um reinício explícito não consome nem redefine o limite de substituições por falha. O comprovante de reinício confirma que a versão compilada do processo filho coincide com a solicitada. Antes de enviar trabalho, verifique a prontidão autenticada via EIP.

O Host gerencia o download, a verificação de checksum e a instalação. O reinício cria outra geração do daemon e encerra todas as sessões e os processos antigos, além de descartar suas saídas retidas. A identidade do dispositivo, as credenciais e os arquivos do workspace permanecem. Uma sessão nova não reproduz comandos nem recupera referências antigas. O reinício nativo do daemon mantém o inicializador e a tela do desktop externos em execução. Se o reinício vier de um gerenciador externo, ele respeita o escopo de serviço desse gerenciador.

Se o fechamento da sessão indicar limpeza incompleta dos diretórios privados, preserve o diretório de runtime do dispositivo. Ao reiniciar, Envd usa os registros da geração anterior para verificar e remover os diretórios restantes dos workers. Se um diretório tiver sido substituído, a recuperação é interrompida e a situação é registrada para inspeção.

**Recuperação de sessões por HTTP.** Antes de implantar o Host que exige a identificação do daemon que respondeu, atualize os daemons Envd pré-instalados para uma versão compatível que inclua essa identidade quando a sessão não existir ou tiver expirado. Aguarde a conclusão do trabalho em andamento antes de reiniciar. Com o Envd 0.12.0 por HTTP, ainda é possível reconectar uma sessão ativa e confirmar um encerramento bem-sucedido. Uma resposta posterior de sessão ausente ou expirada deixa o vínculo anterior pendente: ela não permite abrir uma sessão substituta nem concluir a desativação do vínculo. Se a rota HTTP mudou e a sessão original ainda está ativa, restaure a rota e tente novamente. Caso contrário, use o procedimento de redefinição do Host, se disponível, ou inicie o novo trabalho com um novo vínculo. Após o reinício, o daemon pertence a uma nova geração e não pode confirmar a perda de uma sessão pela geração anterior. O stdio confiável e uma única conexão WebSocket reversa aceita ainda podem usar respostas legadas da geração original.

## Planeje a capacidade de saída antes de iniciar o daemon

Dimensione a capacidade de saída para todos os comandos concorrentes e o histórico retido. Os padrões do daemon independente são:

| Limite                                        | Padrão  |
| --------------------------------------------- | ------- |
| Prévia inline                                 | 2 MiB   |
| Cada fluxo de stdout e stderr                 | 256 MiB |
| Armazenamento temporário de cada sessão       | 1 GiB   |
| Armazenamento temporário total do dispositivo | 4 GiB   |

Antes de iniciar, cada comando reserva espaço para stdout e stderr. Com esses padrões, um par ativo reserva 512 MiB. Dois pares podem preencher o 1 GiB da sessão antes de outras cobranças de capacidade. Registros retidos deixam menos espaço. Reduza o limite de saída retida para diminuir a memória reservada.

Se a inicialização indicar que o recurso está ocupado, confira as reservas de saída e o espaço usado pelo histórico. Libere observações de que já não precisa, aumente a cota ou reduza o limite por fluxo. Mantenha `spool >= 2 * per_stream` e `preview <= per_stream`. Sob pressão, o daemon pode recuperar espaço de registros concluídos elegíveis. O trabalho em curso conserva sua reserva.

Defina esses limites na configuração que inicia o daemon. O Local Envd em Python fornece padrões próprios de prévia e de valores de arquivo nos [campos de runtime](../environments/configuration-reference.md#localenvdlaunchconfiguration) do Host. O Docker nativo usa limites próprios. O Docker com execução Envd explicitamente selecionada usa os limites do daemon.

## Prévia, bytes retidos e conclusão

O resultado de um comando pode conter uma prévia e uma referência aos bytes retidos. Para coletar a saída:

1. Guarde a referência retornada e seus campos de intervalo, conclusão e truncamento.
2. Leia páginas de tamanho limitado pela referência. Continue pelo próximo offset ou cursor indicado em cada resultado. Repetir a leitura mantém o conteúdo retido disponível.
3. Confira se o produtor terminou, além de verificar o fim da saída retida. O comando pode terminar antes da leitura de todos os bytes retidos. Um produtor ativo pode acrescentar bytes depois que você atingir o fim atual.
4. Verifique separadamente se todo o conteúdo foi retido. Atingir EOF não recupera bytes omitidos pelo limite de retenção.
5. Copie a saída importante para arquivos gerenciados pela aplicação ou logs duráveis. Depois, libere as observações de processo e saída que não usa mais pelos métodos correspondentes do EIP.

A inspeção de processo retorna status sem vincular a saída nem reiniciar os limites de retenção. Liberar uma observação e encerrar um comando ativo são operações distintas. O armazenamento temporário privado e a conexão ativa pertencem à execução. Persista checkpoints duráveis dos agentes no armazenamento do Host.

## Transferências e comandos com desfecho incerto

Para concluir uma transferência de arquivo, faça o commit explícito no gravador e inspecione o resultado. Fechar ou abandonar o gravador descarta os dados ainda não confirmados. Guarde o comprovante para distinguir operação não enviada, conclusão conhecida e desfecho desconhecido.

Após um timeout ou a perda do transporte, reconcilie a operação original quando sua classe de reprodução permitir. Caso uma confirmação se perca, verifique o estado do arquivo ou processo no destino antes de tentar novamente. Emitir um novo comando pode repetir o efeito colateral.

Confira a sessão e a geração do dispositivo antes de reutilizar referências. Uma nova geração invalida as referências e seletores de saída vinculados à antiga, mesmo se o destino remoto ainda existir. O estado salvo do provedor só identifica o destino. Ele não recria saídas descartadas nem restaura todos os comandos.

Use a interrupção do produto para parar uma execução, feche a sessão para encerrar seu escopo e use a limpeza do inicializador para parar o daemon sob seu controle. Uma interrupção abrupta deixa a limpeza sem confirmação até que você verifique o desfecho.

## Diagnostique falhas na camada correta

| Sintoma                                                     | O que verificar                                                                                |
| ----------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| Inicialização ou admissão de sessão ocupada                 | Capacidade de sessões do dispositivo, cotas agregadas, limpeza pendente e prazo de inatividade |
| Método obrigatório ausente                                  | Seleção de métodos obrigatórios, identidade efetiva de execução e política de executáveis      |
| Recurso ocupado ou erro de cota antes de iniciar um comando | Reserva para o par de fluxos e espaço usado pelas saídas retidas                               |
| Prévia parcial                                              | Referência e intervalo retornados, status do produtor e evidência de conclusão                 |
| Acesso a arquivo ou comando negado                          | Identidade efetiva de execução, concessões do sandbox e [limite externo do Host](isolation.md) |
| Desfecho desconhecido de comando ou gravação                | Comprovante original e classe de reprodução ou reconciliação; não repita como nova operação    |
| Destino remoto indisponível                                 | Acesso ao provedor ou backend e identidade exata do destino salvo                              |

Verifique a prontidão pelo EIP. O transporte HTTP do EIP fornece rotas autenticadas de controle e transferência. Para verificar se a implantação está ativa, habilite explicitamente a [sondagem de integridade](configuration.md#optional-health-probe), que independe do transporte EIP. Com stdio, mantenha o diagnóstico fora do stdout do protocolo. Veja [Configuração](configuration.md) para parâmetros de transporte e inicialização.
