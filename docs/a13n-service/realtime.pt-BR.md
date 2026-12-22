---
title: API em tempo real (alfa)
description: Inicie uma conversa por voz nativa no Service com OpenAI, Azure OpenAI, Gemini Live ou xAI via WebRTC ou WebSocket PCM.
---

A API em tempo real do Service conecta um cliente a um agente com um modelo nativo para conversas ao vivo. Áudio e texto compartilham a mesma conversa, com as ferramentas e o histórico do agente. A API está em fase **alfa**. Os clientes devem aceitar campos adicionais e novos tipos de evento.

## Inicie uma conversa

Selecione como modelo principal do agente um [modelo](models.md) com uma API de chamadas em tempo real. No backend, use uma [chave de API do workspace](connect-application.md) com acesso `run`. Consulte os recursos disponíveis e solicite um tíquete de uso único:

```bash
curl -fsS "${A13N_SERVICE_URL%/}/api/v1/realtime?agent_id=$AGENT_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"

curl -fsS "${A13N_SERVICE_URL%/}/api/v1/realtime/sessions" \
  -H "Authorization: Bearer $A13N_API_KEY" -H 'Content-Type: application/json' \
  -d "{\"agent_id\":\"$AGENT_ID\",\"transport\":\"websocket\"}"
```

Confira `can_start` e `transports` antes de criar um tíquete. A resposta de disponibilidade também informa as taxas de amostragem PCM, a duração máxima configurada e se o modelo permite interrupção manual. Confira `accepts_images`, `supported_image_types` e `max_images_per_input` para saber quais imagens podem ser anexadas com o modelo selecionado.

Envie ao cliente de mídia apenas a resposta do tíquete. Para usar o tíquete dentro do prazo indicado por `expires_in` (30 segundos), conecte-se ao `websocket_path` na origem do Service. Informe o protocolo e o tíquete, nessa ordem:

```js
const endpoint = new URL(ticket.websocket_path, serviceOrigin);
endpoint.protocol = endpoint.protocol === "https:" ? "wss:" : "ws:";
const socket = new WebSocket(endpoint, [ticket.subprotocol, ticket.ticket]);
socket.binaryType = "arraybuffer";
socket.onmessage = ({ data }) => {
  if (typeof data !== "string") return; // Play PCM at audio_output_hz.
  const event = JSON.parse(data);
  if (event.type === "ready") {
    socket.send(JSON.stringify({ type: "text", text: "What can you do?" }));
  }
};
```

A resposta do tíquete inclui `session_id`, `thread_id` e `run_id`. O quadro `accepted` confirma a criação da execução. Aguarde `ready` antes de enviar texto ou mídia. A conexão iniciada com o tíquete dispensa um quadro de início separado. Para encerrar a chamada, envie `{"type":"stop"}` e interrompa imediatamente a captura e a reprodução locais. `sealed` confirma o status final da execução. Se a conexão fechar antes de você receber esse quadro, consulte `GET /api/v1/runs/{run_id}` antes de reconectar.

## Continue uma conversa ou crie uma ramificação

Envie `agent_id` na solicitação do tíquete e escolha de onde iniciar a chamada:

| Objetivo                                               | Campos da solicitação do tíquete                                                                                                                                                                                                 |
| ------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Iniciar uma conversa                                   | Omita `thread_id` e `fork_run_id`. Use `draft` para o texto inicial, `memory` para as configurações de memória da sessão e `memories` e `environments` para as montagens iniciais da thread.                                     |
| Continuar a conversa                                   | Passe o `thread_id` existente para continuar a partir do histórico salvo assim que a thread estiver aberta e ociosa. Inclua esse ID na consulta de disponibilidade.                                                              |
| Criar uma ramificação a partir de uma chamada anterior | Passe o ID da execução em tempo real já encerrada como `fork_run_id` e use o `agent_id` original. A ramificação abre uma nova thread na mesma sessão e herda o histórico, a revisão do agente e as opções da execução de origem. |

Em uma thread ociosa, você pode alternar entre execuções comuns de texto e chamadas em tempo real. Para a chamada, selecione uma revisão com um modelo principal em tempo real ou defina `options.overrides.model` com a chave do modelo em tempo real na solicitação do tíquete. Se usar essa opção, passe a mesma chave como `model` na consulta de disponibilidade. Ao voltar para uma [execução comum de texto](agents-and-runs.md#submit-a-message), selecione um modelo fora do modo em tempo real. Com WebSocket, defina `audio: false` para enviar texto ou imagens compatíveis e receber respostas por voz. WebRTC exige entrada de áudio.

## Anexe imagens a uma chamada de voz

Anexe imagens antes ou durante a chamada, com ou sem texto. O Console oferece a opção de anexar arquivos quando o modelo selecionado aceita imagens:

- OpenAI Realtime e Azure OpenAI Realtime: até quatro imagens JPEG ou PNG por mensagem.
- Gemini Live: uma imagem JPEG por mensagem, pois um turno de texto só pode usar o quadro mais recente.
- NexusHub Live — uma imagem JPEG por mensagem.
- OpenAI GPT-Live e Grok Voice: não aceitam anexos. O adaptador do GPT-Live não envia a pergunta digitada junto com a imagem ao backend visual.

Cada imagem pode ter até 4 MiB. Os limites de upload da implantação também se aplicam.

Clientes da API consultam `accepts_images`, `supported_image_types` e `max_images_per_input` em `GET /api/v1/realtime`. Envie cada arquivo com `POST /api/v1/uploads` e promova o upload a asset com `POST /api/v1/assets`. Para o rascunho inicial, passe os IDs dos assets em `draft_asset_ids` na solicitação do tíquete. Durante a chamada, envie `{"type":"input","text":"What do you see?","asset_ids":["ast_…"],"respond":true}` pelo WebSocket. Para uma mensagem que só tenha imagens, omita `text`. O padrão de `respond` é `true`; defina `false` para acrescentar conteúdo sem pedir uma resposta. Os campos de texto aceitam até 8.192 caracteres. Se receber um quadro `invalid_argument` com `recoverable: true`, corrija a entrada e envie novamente pela mesma conexão.

## Escolha um provedor e um transporte

| API do modelo     | Provedor              | Transportes de voz    | Entrada/saída PCM | Verificação no Service                         |
| ----------------- | --------------------- | --------------------- | ----------------- | ---------------------------------------------- |
| `openai.realtime` | OpenAI Realtime       | WebRTC, WebSocket PCM | 24 / 24 kHz       | Adaptador do provedor e testes determinísticos |
| `openai.live`     | OpenAI GPT-Live       | WebRTC, WebSocket PCM | 24 / 24 kHz       | Adaptador do provedor e testes determinísticos |
| `nexushub.live`   | NexusHub GPT-Live 1.2 | WebSocket PCM         | 24 / 24 kHz       | Teste WebRTC local com gateway simulado        |
| `azure.realtime`  | Azure OpenAI Realtime | WebRTC, WebSocket PCM | 24 / 24 kHz       | Adaptador do provedor e testes determinísticos |
| `google.realtime` | Google Gemini Live    | WebSocket PCM         | 16 / 24 kHz       | Adaptador do provedor e testes determinísticos |
| `xai.realtime`    | xAI Grok Voice        | WebSocket PCM         | 24 / 24 kHz       | Adaptador do provedor e testes determinísticos |

A tabela reflete testes com transportes e adaptadores simulados. Antes de implantar, teste o modelo e os transportes escolhidos com as suas credenciais do provedor.

- **WebSocket PCM:** envie e receba PCM mono de 16 bits com sinal, em formato little-endian, usando quadros binários. Cada quadro de entrada deve conter amostras inteiras e ter no máximo 16 KiB. Reamostre o áudio capturado para a taxa `ready.audio_input_hz` e reproduza a saída na taxa `ready.audio_output_hz`. O alias legado `ready.audio_hz` sempre indica a taxa de saída. Use `ready.supports_interruption` para decidir se oferece a opção de interrupção manual.
- **WebRTC:** crie um `RTCPeerConnection` apenas para áudio. O campo `ice_servers` do tíquete pode fornecer a configuração STUN ou TURN. Ao montar a configuração do navegador, omita os campos opcionais de nome de usuário e credencial quando estiverem vazios. Envie o SDP local como `{"type":"offer","sdp":"…"}` em até 10 segundos após o WebSocket aceitar a conexão (até 32.768 caracteres) e aplique `answer.sdp`. Aguarde `ready` e a conexão WebRTC antes de iniciar o áudio. O navegador negocia o formato de mídia independentemente das taxas PCM informadas pelo Service.

As restrições a seguir se aplicam a conexões diretas. O NexusHub Live tem uma configuração própria. As credenciais do provedor ficam no Service. Use os endpoints oficiais: `api.openai.com`, `api.x.ai`, `generativelanguage.googleapis.com` ou o `resource_endpoint` do Azure OpenAI em `*.openai.azure.com`. Use a chave de API do provedor (com a autenticação Bearer padrão para a OpenAI). Chamadas em tempo real não aceitam gateways personalizados, cabeçalhos adicionais ou cabeçalhos de afinidade de sessão. Deixe `base_url` sem valor para o Azure (use `resource_endpoint`) e para o Gemini (use o endpoint padrão).

### NexusHub Live

O NexusHub deve oferecer `POST /v1/live/tasks` com `gpt-live.v1` e `POST /v1/chat/completions`. O mesmo token precisa das duas permissões. Defina `providers.nexushub_live_base_url = "https://gateway.example.com/v1"` no Control e no Worker com o domínio real do gateway. Sem esse parâmetro, a integração fica desativada. Permita que o Worker acesse o gateway HTTPS, o serviço de sinalização WSS indicado no ticket e o par WebRTC remoto via UDP.

Em **Modelos → Adicionar modelo**, selecione um provedor compatível do tipo `openai` com a mesma URL base. Use autenticação Bearer e insira o token do NexusHub no campo da chave de API, sem cabeçalhos extras nem afinidade de sessão. Selecione **NexusHub GPT-Live 1.2** (`nexushub.live`). Digite a chave de capacidade Live, seguida de `+` e do nome de um modelo de Chat Completions com visão e chamadas de função, como `live-ability+vision-planner`. Atribua o modelo salvo ao agente. Antes de emitir o ticket, confira `can_start` e a duração máxima. O limite é de 270 segundos ou o da implantação, se for menor.

Use WebSocket PCM para gravar e reproduzir áudio ao mesmo tempo. Para compartilhar a tela, envie mensagens `{"type":"input","asset_ids":["ast_…"],"respond":false}` com um recurso JPEG existente por mensagem. O Worker transmite a imagem mais recente em uma faixa de vídeo WebRTC apenas de envio. Cada upload aumenta o armazenamento e a latência. Com uma área de trabalho do Computer conectada, o Worker pode enviar imagens diretamente sem solicitar resposta. O cliente e o Service não negociam uma faixa de vídeo bruto.

O GPT-Live identifica cada tarefa delegada por um ID. O Worker envia a transcrição recente, o último JPEG disponível, as instruções do agente e as definições das ferramentas a um segundo modelo no mesmo gateway. Ele pode propor uma chamada de ferramenta por tarefa. O agente valida os argumentos, gerencia as aprovações e executa a ferramenta. A sessão de voz recebe o resultado em texto. Ambos os modelos podem gerar custos. Confirme se a política de dados permite compartilhar a tela e a conversa com ambos.

## Trate legendas, aprovações e interrupções de fala

- **Legendas:** use os quadros `transcript` para atualizar as legendas por `message_id` e `role` (`user` ou `assistant`). Substitua o texto atual por `text`. `final: true` indica que a transcrição terminou. Após a chamada, leia a transcrição salva nos [itens de exibição da execução](stream-and-read-results.md#results).
- **Aprovação de ferramentas:** mostre o `name` e os `arguments` (uma string) da ferramenta recebidos em `approval_required`. Responda com `{"type":"approval","call_id":"…","approve":true}` ou defina `approve` como `false`. Feche a solicitação depois de enviar a decisão ou de receber `approval_expired` para o `call_id` correspondente. Feche todas as solicitações quando a conexão encerrar e consulte o resultado registrado da ferramenta para saber o que foi executado.
- **Interrupção em PCM:** acompanhe o deslocamento em bytes de cada quadro binário de saída, a partir de zero, inclusive dos quadros descartados no cliente. Depois de uma lacuna na saída, `playback_position.offset` indica o deslocamento inicial do próximo quadro. Quando houver uma interrupção, pare a reprodução, descarte o áudio na fila e envie `{"type":"interrupt","played_bytes":6000}` (por exemplo, se o dispositivo reproduziu 1.200 bytes do quadro que começa no byte 4.800). Aguarde `interrupted` antes de reproduzir o áudio novo. Os modelos que aceitam truncamento usam essa posição para preservar o trecho já reproduzido.
- **Interrupção em WebRTC:** silencie a reprodução local e envie `{"type":"interrupt"}`. Reative o áudio em `playback_start` quando começar uma nova fala, ou em `playback_end` se o provedor continuar a resposta interrompida (por exemplo, GPT-Live). O quadro `interrupted` confirma que a interrupção foi processada. Os clientes podem reagir ao evento `barge_in` quando o servidor detecta o início da fala ou recebe uma interrupção do provedor. Use `ready.supports_interruption` para decidir se exibe um botão de interrupção manual.

## Trate limites e falhas

O tíquete retorna o `max_duration_seconds` efetivo. Omita esse campo na solicitação para usar o máximo do servidor (30 minutos por padrão) ou solicite uma duração entre 30 segundos e esse máximo. O contador começa quando a conexão com o provedor é aberta. Um limite superior a 60 segundos aciona um único `limit_warning` com `remaining_seconds: 60`. Por padrão, o Service encerra a chamada após cinco minutos de inatividade. Fala, texto, atividade de ferramentas e decisões de aprovação contam como atividade. A execução de ferramentas em primeiro plano e solicitações de aprovação pendentes suspendem o prazo de inatividade. Operadores podem definir `worker.realtime_idle_seconds` como `0` para desativar esse prazo. Quando aplicável, use `options.max_usage.requests` para limitar as chamadas ao modelo.

`ending` indica que o cliente deve interromper a captura e a reprodução enquanto o Service salva a execução. Confira `sealed.status`, `sealed.reason` quando presente e o `code` nos quadros de erro. Durante uma atualização da implantação, observe também se chega um quadro `draining` com `code: "worker_draining"`:

| Código ou motivo                               | Ação do cliente                                                                                                       |
| ---------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `duration_limit`, `idle_timeout`               | A execução terminou com `completed`. Para retomar, inicie outra chamada na mesma thread.                              |
| `usage_limit_exceeded`, `authority_revoked`    | Aguarde uma mudança no orçamento ou no acesso antes de iniciar outra chamada.                                         |
| `invalid_argument`                             | Corrija a solicitação ou o quadro. Se o quadro de erro tiver `recoverable: true`, corrija a entrada na mesma conexão. |
| `realtime_transport_failed`, `worker_draining` | Confira a execução e a thread. Depois, obtenha um novo tíquete usando intervalos progressivos entre as tentativas.    |
| `realtime_unavailable`                         | Verifique novamente a disponibilidade e se o Service ou o provedor está pronto.                                       |
