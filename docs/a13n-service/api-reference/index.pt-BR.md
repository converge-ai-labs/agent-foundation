---
title: Referência da API do Service
sidebarTitle: Referência da API
description: Referência interativa em OpenAPI 3.1 com todos os endpoints HTTP do Service, corpos de requisição, esquemas de resposta e payloads de webhooks.
---

Consulte esta referência quando já souber qual recurso do Service deseja consultar ou alterar. A navegação agrupa as operações por área da API. A página de cada operação lista parâmetros, corpos de requisição, respostas e exemplos de chamada. Para sua primeira integração, siga [Conecte uma aplicação](../connect-application.md) e volte aqui para consultar campos específicos.

1. Encontre a operação correspondente ao recurso e à tarefa. Confira o método HTTP, o caminho, os parâmetros obrigatórios e o corpo da requisição.
2. Siga as [convenções HTTP](../http.md) para autenticação, precondições de atualização, idempotência, paginação e tratamento de erros. Use credenciais com acesso ao workspace ou recurso de destino.
3. Adapte o exemplo à URL da sua implantação e aos IDs dos recursos. Os exemplos gerados apontam para o ambiente local do início rápido, em `http://127.0.0.1:8080`.
4. Consulte o esquema de resposta junto com o guia do fluxo de trabalho. Por exemplo, [agentes e execuções](../agents-and-runs.md) explica como acompanhar uma execução após o envio e lidar com esperas ou recuperação.

Para gerar um cliente ou importar a API em outra ferramenta, use o documento OpenAPI da implantação que você vai acessar. O processo do Service que atende à API publica esse documento em `/api/v1/openapi.json`. O [JSON completo do OpenAPI](/reference/service-openapi.json) disponível para download e as páginas de operações usam a exportação do repositório publicada com esta documentação. A versão do site público acompanha `main`.
