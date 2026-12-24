---
title: Service mit App-Plugins erweitern
description: Erstelle und installiere vertrauenswürdige Python-App-Plugins, um Service um eigene APIs, Console-Seiten, Datenbanktabellen, Harness-Plugins und Metriken zu erweitern.
---

App-Plugins erweitern Service um fachliche APIs (`/api/v1/apps/<app_id>/...`), regelmäßige Hintergrundaufgaben pro Organisation, Factorys für Harness-Plugins, PostgreSQL-Tabellen und Seiten in der Console. Sie nutzen die bestehende Authentifizierung, die Workspaces und die Laufzeit für KI-Agenten von Service.

> [!IMPORTANT]
> App-Plugins laufen im selben Prozess und mit den Berechtigungen von Service. Installiere identische Paketversionen in allen Prozessen mit den Rollen `control` und `worker` (oder `all`) und aktiviere jede App pro Organisation.

## Eine App erstellen und lokal starten

Erzeuge aus der [Vorlage für App-Plugins](https://github.com/converge-ai-labs/agent-foundation/tree/template/app-plugin) ein eigenständiges Projekt und starte den lokalen Stack:

```bash
uvx cookiecutter gh:converge-ai-labs/agent-foundation --checkout template/app-plugin
cd my-service-app
make dev
```

`make dev` startet PostgreSQL und Redis, führt die Migrationen aus und startet Service mit Hot Reload. Service speichert Objekte lokal unter `.a13n-dev/objects` und aktiviert deine App beim erstmaligen Einrichten der lokalen Organisation. Danach kannst du die App in der Console unter **Settings → Organization → App plugins** aktivieren oder deaktivieren. Unter [`examples/service-app-plugin`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/service-app-plugin) findest du eine vollständige Referenzimplementierung.

## Eine App-Definition registrieren

Registriere unter `a13n_service.app_plugins` eine Factory ohne Argumente. Der Name des Einstiegspunkts muss mit `AppDefinition.app_id` übereinstimmen:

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

- **`factory_keys`:** Gib an, welche unter `a13n_harness.plugins` registrierten Factorys für Harness-Plugins deiner App gehören, zum Beispiel `factory_keys=frozenset({"acme.audit"})`. Siehe [Plugins und Erweiterungen](../a13n-harness/plugins.md#publish-a-plugin-factory).
- **`OrganizationSweep` und `startup`:** Nutze `startup(runtime, stack)` für Ressourcen pro Prozess und `OrganizationSweep` für regelmäßige Hintergrundaufgaben in Organisationen, für die die App aktiviert ist. Die Aufgaben sind für den Betrieb mit mehreren Replikaten ausgelegt.

## Das App-SDK im selben Prozess und Run Seals nutzen

Importiere `a13n_service.app_sdk`, um native Threads und Zeitpläne sowie App-eigene Zugangsdaten für ausgehende Verbindungen in derselben Transaktion wie Änderungen an deinen Fachtabellen zu verwalten:

- **Threads und Nachrichteneinreichung:** Rufe `threads.prepare_admission(session, runtime, workspace_id, principal_id, app_id=...)` auf, bevor du App-Zeilen sperrst. Rufe dann `threads.create_thread_in_transaction` oder `threads.submit_message_in_transaction` mit einem Servicekonto des Workspace auf, das die Berechtigung `run` hat. Mit `threads.update_thread_resources` aktualisierst du einen Root-Thread und seine untergeordneten Threads, die dieselbe Ausführungsumgebung nutzen.
- **App-eigene Zugangsdaten für ausgehende Verbindungen:** Verwalte Tokens mit `egress.create_app_credential`, `rotate_app_credential` und `revoke_app_credential`. Für einen gemeinsamen Commit mit dem App-Zustand nutzt du die jeweiligen `*_in_transaction`-Varianten. Aktive Sessions werden nach dem Commit benachrichtigt.
- **Egress-Bindungen für Threads:** Rufe `threads.update_app_egress_secrets` für einen inaktiven Teilbaum von Threads mit gemeinsamer Ausführungsumgebung auf. Übergib dazu `set_secrets` (`egress.SecretReference`) oder `remove_envs`. Bestehende Ziele und Geheimnisse anderer Eigentümer bleiben erhalten. Wenn du eine Bindung zum ersten Mal einrichtest, übergib `initial_destinations`, zum Beispiel `AllowlistDestinations(mode="allowlist", hosts=("api.example.com",))` aus `a13n_envd_client.eip.v1`.
- **Run Seals:** Registriere `RunSealSubscription(callback, timeout=5)` in `AppDefinition(run_seals=(...,))`. Standardmäßig erhältst du Hinweise zu Runs mit dem Status `completed`, `failed` oder `cancelled`. Um auch `waiting` zu abonnieren, übergib `statuses=frozenset({"completed", "failed", "cancelled", "waiting"})` an `RunSealSubscription`. Hinweise können verloren gehen oder mehrfach eintreffen. Gleiche deshalb den dauerhaft gespeicherten Zustand in einem `OrganizationSweep` ab.

## Fachdaten dauerhaft speichern

Verwalte die PostgreSQL-Tabellen und Migrationen deiner App mit `AppDatabase`. Speichere native Ressourcen-IDs als Werte in App-Tabellen. Diese Notiz speichert die Workspace-ID als indizierte Zeichenfolge:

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

`app_router` prüft vor dem Aufruf des Handlers die Workspace-Berechtigung `read` und ob die Organisation die App aktiviert hat. Prüfe vor dem Einfügen einer Notiz ausdrücklich `write` und beschränke App-Abfragen auf den autorisierten Workspace. Nutze `short_session` zum Lesen und `transaction` zum Schreiben, beide aus `a13n_service.app_sdk`:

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

Übergib `database=database` an `AppDefinition`. Erstelle und prüfe die Migrationen anschließend anhand der URL einer temporären PostgreSQL-Datenbank:

```bash
a13n-service apps db init --app acme.reports
a13n-service apps db revision --app acme.reports -m "create notes" --scratch-url "$APP_TEST_POSTGRES_URL"
a13n-service apps db check --app acme.reports --scratch-url "$APP_TEST_POSTGRES_URL"
```

`control`, `all` oder `a13n-service migrate` bringen die Schemas des Service-Kerns und der installierten Apps auf den aktuellen Stand, bevor die `worker`-Replikate starten.

Native ORM-Joins und Fremdschlüssel sind optional. Mit `AppDatabase.reference(...)` löst du einen nativen Fremdschlüssel auf, ohne die Migrationen der referenzierten Tabelle zu übernehmen. Native Tabellen liegen außerhalb des Kompatibilitätsvertrags des SDK. Lege die getestete Service-Version fest, koordiniere beide Upgrades und prüfe die Migrationshistorie und den Upgrade-Pfad gegen das Zielschema.

## Eine Console-Seite hinzufügen

Bündle einen ESM-Einstiegspunkt für das Frontend, wobei `@a13n/console` eine externe Abhängigkeit bleibt. Exportiere eine `AppContribution` als Default-Export und binde `Frontend` in `AppDefinition` ein:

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

Exportiere die TypeScript-Deklarationen für die Autovervollständigung im Editor und für `make typecheck`:

```bash
python -m a13n_service.console_sdk frontend/.console-sdk/index.d.ts
```

## Eigene Metriken erfassen

Erfasse mit `opentelemetry-api` eigene fachliche Metriken unter dem Präfix deiner App. Service exportiert sie zusammen mit den Host-Metriken über den Endpunkt `/metrics`:

```python
from opentelemetry import metrics

meter = metrics.get_meter("acme.reports")
previews = meter.create_counter("acme.reports.previews", description="Report previews completed")
```

Begrenze die Anzahl möglicher Attributwerte. Workspace-, Benutzer- und Run-IDs, unveränderte URLs und Geheimnisse gehören nicht in Metrik-Labels.

## Apps bereitstellen und aktivieren

1. Installiere in jeder `control`- und `worker`-Umgebung exakt dieselben App-Wheel-Versionen. Führe `a13n-service migrate` aus, falls die automatische Migration deaktiviert ist.
2. Optional kannst du Apps bei der Ersteinrichtung über `service.toml` aktivieren:

```toml
[plugins]
bootstrap_enabled_apps = ["acme.reports"]
```

3. Aktiviere oder deaktiviere eine installierte App für eine Organisation unter **Settings → Organization → App plugins** oder über die API. Rufe dazu per `GET` den ETag der Organisation ab und sende dann `PUT /api/v1/organizations/{org_id}/app-plugins/acme.reports` mit `If-Match` und `{"enabled": true}`. Bereits angenommene Runs behalten bis zu ihrem Abschluss den Stand der aktivierten Apps bei, der bei ihrer Annahme festgehalten wurde.
