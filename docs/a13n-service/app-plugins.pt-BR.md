---
title: Estenda o Service com plugins de App
description: Empacote e instale plugins de App confiáveis em Python para adicionar APIs, páginas do Console, tabelas de banco de dados, plugins do Harness e métricas ao Service.
---

Plugins de App estendem o Service com APIs de domínio (`/api/v1/apps/<app_id>/...`), tarefas periódicas em segundo plano por organização, fábricas de plugins do Harness, tabelas no PostgreSQL e páginas no Console. Eles reutilizam a autenticação, os workspaces e o runtime de agentes do Service.

> [!IMPORTANT]
> Os plugins de App rodam no mesmo processo e com as mesmas permissões do Service. Instale as mesmas versões dos pacotes em todos os processos `control` e `worker` (ou `all`) e habilite cada App por organização.

## Crie e execute um App localmente

Gere um projeto independente a partir do [template de plugin de App](https://github.com/converge-ai-labs/agent-foundation/tree/template/app-plugin) e inicie a stack local:

```bash
uvx cookiecutter gh:converge-ai-labs/agent-foundation --checkout template/app-plugin
cd my-service-app
make dev
```

`make dev` inicia o PostgreSQL e o Redis, aplica as migrações e inicia o Service com recarga automática. O Service armazena os objetos no diretório local `.a13n-dev/objects` e habilita seu App ao criar a organização local pela primeira vez. Depois, você pode habilitar ou desabilitar o App em **Settings → Organization → App plugins** no Console. Consulte [`examples/service-app-plugin`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/service-app-plugin) para ver uma implementação de referência completa.

## Registre a definição do App

Exponha uma função de fábrica sem argumentos no grupo `a13n_service.app_plugins`. A chave do ponto de entrada deve corresponder a `AppDefinition.app_id`:

```toml title="pyproject.toml"
[project.entry-points."a13n_service.app_plugins"]
"acme.reports" = "acme_reports.app:definition"
```

```python title="acme_reports/app.py"
from a13n_service.app_definitions import AppDefinition
from a13n_service.tenancy.app_plugins import app_router
from a13n_service.tenancy.requests import Actor, WorkspaceId

router = app_router("acme.reports")


@router.get(
    "/summary",
    name="get_acme_report_summary",
    openapi_extra={"x-a13n-mcp": True, "x-a13n-mcp-effect": "read"},
)
async def summary(actor: Actor, workspace_id: WorkspaceId) -> dict[str, str]:
    return {"workspace_id": workspace_id, "requested_by": actor.id}


def definition() -> AppDefinition:
    return AppDefinition(app_id="acme.reports", name="Reports", routers=(router,))
```

- **`factory_keys`:** Declare quais fábricas de plugins do Harness pertencem ao App, por exemplo, `factory_keys=frozenset({"acme.audit"})`. Registre-as em `a13n_harness.plugins`; veja [Plugins e extensões](../a13n-harness/plugins.md#publish-a-plugin-factory).
- **`OrganizationSweep` e `startup`:** Use `startup(runtime, stack)` para recursos por processo. Use `OrganizationSweep` para trabalho periódico em segundo plano nas organizações com o App habilitado, com segurança entre réplicas.

## Use o SDK do App no próprio processo e os selos de execução

Importe `a13n_service.app_sdk` para gerenciar threads e agendamentos nativos, além das credenciais de saída do App, de forma atômica com as operações sobre suas tabelas de negócio:

- **Threads e envio de mensagens:** Chame `threads.prepare_admission(session, runtime, workspace_id, principal_id, app_id=...)` antes de bloquear registros do App. Em seguida, chame `threads.create_thread_in_transaction` ou `threads.submit_message_in_transaction` usando uma conta de serviço do workspace com permissão `run`. Use `threads.update_thread_resources` para atualizar a thread raiz e as threads descendentes que compartilham seu ambiente.
- **Credenciais de saída do App:** Gerencie tokens com `egress.create_app_credential`, `rotate_app_credential` e `revoke_app_credential`. Para gravar as alterações junto com o estado do App, use as variantes `*_in_transaction`. As sessões ativas são notificadas após o commit.
- **Vínculos de saída da thread:** Chame `threads.update_app_egress_secrets` com `set_secrets` (`egress.SecretReference`) ou `remove_envs` em uma subárvore ociosa de threads com ambiente compartilhado. Os destinos já configurados e os segredos de outros proprietários são preservados. Ao configurar um vínculo pela primeira vez, passe `initial_destinations`, por exemplo `AllowlistDestinations(mode="allowlist", hosts=("api.example.com",))` de `a13n_envd_client.eip.v1`.
- **Selos de execução:** Registre `RunSealSubscription(callback, timeout=5)` em `AppDefinition(run_seals=(...,))`. Por padrão, você recebe avisos quando uma execução termina com o status `completed`, `failed` ou `cancelled`. Para incluir `waiting`, passe `statuses=frozenset({"completed", "failed", "cancelled", "waiting"})` para `RunSealSubscription`. Os avisos podem se perder ou chegar mais de uma vez. Reconcilie o estado persistido em um `OrganizationSweep`.

## Persista os dados de negócio

Use `AppDatabase` para gerenciar as tabelas e migrações do seu App no PostgreSQL. Armazene os IDs dos recursos nativos como valores nas tabelas do App. Esta nota armazena o ID do workspace em uma string indexada:

```python title="acme_reports/models.py"
from a13n_service.app_database import AppDatabase
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

database = AppDatabase("acme.reports", migrations="acme_reports:migrations")


class Base(DeclarativeBase):
    metadata = database.metadata


class Note(Base):
    __tablename__ = database.name("notes")
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[str] = mapped_column(index=True)
    body: Mapped[str]
```

`app_router` verifica a permissão `read` no workspace e se o App está habilitado na organização antes de chamar o manipulador. Verifique explicitamente `write` antes de inserir uma nota e restrinja as consultas do App ao workspace autorizado. Use `short_session` para leituras e `transaction` para gravações, ambos de `a13n_service.app_sdk`:

```python title="acme_reports/app.py (continued)"
from a13n_service.app_sdk import require_workspace_access, transaction
from a13n_service.tenancy.requests import CurrentRuntime
from pydantic import BaseModel

from .models import Note, database


class NoteCreate(BaseModel):
    body: str


@router.post("/notes", name="create_acme_note", status_code=204)
async def create_note(note: NoteCreate, actor: Actor, workspace_id: WorkspaceId, runtime: CurrentRuntime) -> None:
    async with transaction(runtime.storage) as session:
        await require_workspace_access(session, actor, workspace_id, "write")
        session.add(Note(workspace_id=workspace_id, body=note.body))
```

Passe `database=database` a `AppDefinition`. Depois, crie e valide as migrações usando a URL de um banco PostgreSQL descartável:

```bash
a13n-service apps db init --app acme.reports
a13n-service apps db revision --app acme.reports -m "create notes" --scratch-url "$APP_TEST_POSTGRES_URL"
a13n-service apps db check --app acme.reports --scratch-url "$APP_TEST_POSTGRES_URL"
```

Os processos `control` e `all` ou o comando `a13n-service migrate` atualizam os schemas do núcleo do Service e dos Apps instalados antes de iniciar as réplicas `worker`.

Junções com o ORM nativo e chaves estrangeiras são opcionais. Use `AppDatabase.reference(...)` para resolver uma chave estrangeira nativa sem assumir as migrações da tabela referenciada. Tabelas nativas ficam fora do contrato de compatibilidade do SDK. Fixe a versão do Service com a qual você testou seu App, coordene as duas atualizações e verifique o histórico de migrações e o caminho de atualização no esquema de destino.

## Adicione uma página ao Console

Gere um bundle ESM para o ponto de entrada do frontend, mantendo `@a13n/console` como dependência externa. Exporte um `AppContribution` como exportação padrão e associe `Frontend` a `AppDefinition`:

```tsx
import { React, bridgeVersion, useApp, useQuery } from "@a13n/console";
import type { AppContribution } from "@a13n/console";

function ReportsPage() {
  const app = useApp();
  const summary = useQuery({
    queryKey: app.queryKey("summary"),
    queryFn: async ({ signal }) => (await app.request("/summary", { signal })).json(),
  });
  return <div>{summary.data?.workspace_id}</div>;
}

export default {
  bridge: bridgeVersion,
  pages: [{ id: "reports", label: { en: "Reports", "zh-CN": "报告" }, component: ReportsPage }],
} satisfies AppContribution;
```

```python
from a13n_service.app_plugins import Frontend

frontend = Frontend(
    package="acme_reports", directory="static", entry="index.js", styles=("index.css",)
)
```

Exporte as declarações TypeScript para o preenchimento automático no editor e para `make typecheck`:

```bash
python -m a13n_service.console_sdk frontend/.console-sdk/index.d.ts
```

## Publique métricas personalizadas

Emita métricas de negócio com `opentelemetry-api` sob o prefixo do App. O Service as exporta no endpoint `/metrics` junto com as métricas do host:

```python
from opentelemetry import metrics

meter = metrics.get_meter("acme.reports")
previews = meter.create_counter("acme.reports.previews", description="Report previews completed")
```

Limite a cardinalidade dos atributos: evite usar IDs de workspace, usuário ou execução como rótulos de métricas. URLs brutas e segredos também devem ficar de fora.

## Implante e habilite Apps

1. Instale exatamente as mesmas versões dos wheels de App em todos os ambientes `control` e `worker`. Se a migração automática estiver desabilitada, execute `a13n-service migrate`.
2. Se quiser habilitar Apps na inicialização da implantação, configure `service.toml` antes da primeira inicialização:

```toml
[plugins]
bootstrap_enabled_apps = ["acme.reports"]
```

3. Habilite ou desabilite um App instalado para uma organização em **Settings → Organization → App plugins** ou pela API. Faça um `GET` para obter o ETag da organização e depois envie `PUT /api/v1/organizations/{org_id}/app-plugins/acme.reports` com `If-Match` e `{"enabled": true}`. As execuções já aceitas mantêm, até a conclusão, a lista de Apps habilitados registrada na aceitação.
