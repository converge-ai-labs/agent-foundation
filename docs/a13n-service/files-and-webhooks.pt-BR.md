---
title: Envie e recupere arquivos
description: Envie anexos para threads do Service, baixe arquivos do workspace publicados por agentes e assine webhooks de ciclo de vida com assinatura verificável.
---

Use assets para anexar arquivos a uma conversa ou recuperar arquivos produzidos por um agente. Para receber notificações de ciclo de vida, consulte o [guia de webhooks](webhooks.md).

## Uploads

Para anexar um arquivo local, primeiro envie os bytes e depois crie um asset com o ID retornado pelo upload. Você precisa de uma chave de API do workspace com permissão `write`. Defina `A13N_SERVICE_URL` como a origem do Service e `A13N_API_KEY` como essa chave.

1. Escolha um arquivo local, como `report.pdf`. O limite padrão por arquivo é de 8 MiB (`objects.upload_bytes`).
2. Escolha uma chave de idempotência para o upload. Use a mesma chave ao repetir a requisição.
3. Envie dados de formulário multipart com uma parte chamada `file`:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/uploads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Idempotency-Key: report-upload-1" \
  -F 'file=@report.pdf;type=application/pdf'
```

Guarde o `upload_id` da resposta para a próxima etapa. A resposta também informa o nome do arquivo, o tipo de conteúdo, o tamanho e o hash SHA-256 no campo `digest`. O upload armazena os bytes no workspace para criar um asset ou um [pacote de skill](skills.md#add-a-skill).

Um novo upload retorna `201`. Se a identidade de quem fez a requisição, o workspace, a chave, os bytes, o nome do arquivo e o tipo de conteúdo forem os mesmos, a repetição retorna `200` com o mesmo upload. Alterar o arquivo ou seus metadados mantendo a chave retorna `409 conflict` com o motivo `idempotency_key_reused`. Os uploads contam para o limite por identidade de `objects.upload_limit` requisições a cada `objects.upload_window_seconds` segundos.

## Assets

Use o ID do upload para criar um asset com nome fixo e conteúdo imutável. Defina `UPLOAD` como o `upload_id` retornado acima:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/assets" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"upload_id\": \"$UPLOAD\", \"name\": \"report.pdf\"}"
```

A primeira requisição retorna `201` e o `id` do asset. Repetir a requisição com o mesmo upload e nome retorna o mesmo asset com `200`. Cada upload gera no máximo um asset. Repetir a requisição com outro nome gera um conflito.

Adicione o ID do asset ao [conteúdo da mensagem](agents-and-runs.md#submit-a-message), ao lado da sua pergunta:

```json
[
  {"type": "text", "text": "Summarize the attached report."},
  {"type": "asset", "asset_id": "ast_..."}
]
```

Envie a mensagem com uma identidade autorizada a executar o agente. A execução lê o anexo com as permissões de quem enviou a mensagem e o disponibiliza como mídia, texto ou arquivo no ambiente, conforme o [tipo de anexo](agents-and-runs.md#attached-files).

Para consultar ou desativar assets:

| Tarefa                     | Requisição                                                 |
| -------------------------- | ---------------------------------------------------------- |
| Listar assets              | `GET /api/v1/assets`                                       |
| Ler os metadados e o ETag  | `GET /api/v1/assets/{asset_id}`                            |
| Baixar os bytes como anexo | `GET /api/v1/assets/{asset_id}/content`                    |
| Desativar um asset         | `POST /api/v1/assets/{asset_id}/retire` com seu `If-Match` |

A desativação retorna `200` com o asset desativado e seu novo `ETag`. O conteúdo continua acessível no histórico, mas novas mensagens não podem anexá-lo.

Para arquivos produzidos pelo agente, habilite o conjunto de ferramentas `assets` e dê ao agente acesso a um ambiente que contenha o arquivo. O agente chama `publish_asset`. O campo `source` do asset retornado registra a execução, a tentativa e a chamada de ferramenta que o produziram. O tamanho dos arquivos publicados é limitado por `objects.max_bytes`.

No Chat do Console, baixe o arquivo publicado pelo agente pelo anexo da conversa, inclusive após reabrir a execução. O Chat sinaliza arquivos desativados e desabilita a opção de baixá-los.

## Webhooks

<span id="manage-in-console"></span> <span id="create-through-the-api"></span> <span id="payload-and-signature"></span> <span id="delivery-and-retries"></span>

Use `GET /api/v1/subscriptions/{subscription_id}/deliveries/{delivery_id}` para inspecionar uma entrega. Acrescente `/redeliver` e faça um `POST` para reenviar uma entrega elegível com status `dead`. A resposta `202` indica que a nova tentativa entrou na fila. Consulte [Receba webhooks de ciclo de vida](webhooks.md#delivery-and-retries) para configurar as entregas e entender as retentativas.
