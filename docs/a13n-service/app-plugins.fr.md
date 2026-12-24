---
title: Étendre Service avec des plugins d’application
description: Empaquetez et installez des plugins d’application Python de confiance pour ajouter à Service des API, des pages Console, des tables, des plugins Harness et des métriques.
---

Les plugins d’application étendent Service avec des API métier (`/api/v1/apps/<app_id>/...`), des tâches périodiques à l’échelle d’une organisation, des fabriques de plugins Harness, des tables PostgreSQL et des pages Console. Ils réutilisent l’authentification, les espaces de travail et le moteur d’exécution des agents de Service.

> [!IMPORTANT]
> Les plugins s’exécutent dans le processus de Service, avec ses permissions. Installez les mêmes versions de paquets dans tous les processus `control` et `worker` (ou `all`), puis activez chaque application par organisation.

## Générer et lancer une application en local

Générez un projet autonome à partir du [modèle de plugin d’application](https://github.com/converge-ai-labs/agent-foundation/tree/template/app-plugin), puis démarrez la pile locale :

```bash
uvx cookiecutter gh:converge-ai-labs/agent-foundation --checkout template/app-plugin
cd my-service-app
make dev
```

`make dev` démarre PostgreSQL et Redis, applique les migrations et lance Service avec rechargement à chaud. Service stocke les objets en local dans `.a13n-dev/objects` et active votre application lors de la création de l’organisation locale. Vous pouvez ensuite activer ou désactiver l’application dans Console sous **Settings → Organization → App plugins**. Consultez [`examples/service-app-plugin`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/service-app-plugin) pour une implémentation de référence complète.

## Enregistrer la définition d’une application

Déclarez dans `a13n_service.app_plugins` une fabrique sans argument sous le même identifiant que `AppDefinition.app_id` :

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

- **`factory_keys` :** déclarez les fabriques de plugins Harness qui appartiennent à l’application (enregistrées dans `a13n_harness.plugins` ; voir [Plugins et extensions](../a13n-harness/plugins.md#publish-a-plugin-factory)), par exemple `factory_keys=frozenset({"acme.audit"})`.
- **`OrganizationSweep` et `startup` :** utilisez `startup(runtime, stack)` pour les ressources propres à chaque processus et `OrganizationSweep` pour les tâches périodiques en arrière-plan des organisations où l’application est activée, même en présence de plusieurs réplicas.

## Utiliser le SDK dans le processus et suivre la clôture des exécutions

Importez `a13n_service.app_sdk` pour gérer les fils, les planifications et les identifiants du trafic sortant appartenant à l’application dans la même transaction que vos tables métier :

- **Fils et envois :** appelez `threads.prepare_admission(session, runtime, workspace_id, principal_id, app_id=...)` avant de verrouiller les lignes de l’application. Appelez ensuite `threads.create_thread_in_transaction` ou `threads.submit_message_in_transaction` en utilisant un compte de service d’espace de travail disposant de la permission `run`. Utilisez `threads.update_thread_resources` pour mettre à jour un fil racine et ses descendants qui partagent le même environnement.
- **Identifiants du trafic sortant de l’application :** gérez les tokens avec `egress.create_app_credential`, `rotate_app_credential` et `revoke_app_credential`. Utilisez leurs variantes `*_in_transaction` pour valider les changements d’identifiants avec l’état de l’application. Les sessions actives reçoivent une notification après la validation de la transaction.
- **Liaisons du trafic sortant des fils :** appelez `threads.update_app_egress_secrets` avec `set_secrets` (`egress.SecretReference`) ou `remove_envs` sur une arborescence inactive de fils partageant un environnement. L’appel conserve les destinations existantes et les secrets des autres propriétaires. Pour initialiser une liaison qui n’est pas encore définie, fournissez `initial_destinations`, par exemple `AllowlistDestinations(mode="allowlist", hosts=("api.example.com",))` de `a13n_envd_client.eip.v1`.
- **Clôture des exécutions :** enregistrez `RunSealSubscription(callback, timeout=5)` dans `AppDefinition(run_seals=(...,))`. Par défaut, vous recevez une notification lorsqu’une exécution se termine avec le statut `completed`, `failed` ou `cancelled`. Pour inclure `waiting`, passez `statuses=frozenset({"completed", "failed", "cancelled", "waiting"})` à `RunSealSubscription`. Les notifications peuvent se perdre ou arriver plusieurs fois. Utilisez un `OrganizationSweep` pour vérifier la cohérence des données persistantes et corriger les écarts.

## Enregistrer les données métier

Utilisez `AppDatabase` pour gérer les tables et les migrations PostgreSQL de votre application. Stockez les identifiants des ressources natives comme des valeurs dans les tables de l’application. Cette note stocke l’identifiant de l’espace de travail dans une chaîne indexée :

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

`app_router` vérifie le droit `read` sur l’espace de travail et l’activation de l’application pour l’organisation avant d’appeler le gestionnaire. Vérifiez explicitement le droit `write` avant d’insérer une note et limitez les requêtes de l’application à l’espace de travail autorisé. Utilisez `short_session` pour les lectures et `transaction` pour les écritures, tous deux fournis par `a13n_service.app_sdk` :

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

Passez `database=database` à `AppDefinition`, puis créez et vérifiez les migrations en utilisant l’URL d’une base PostgreSQL jetable :

```bash
a13n-service apps db init --app acme.reports
a13n-service apps db revision --app acme.reports -m "create notes" --scratch-url "$APP_TEST_POSTGRES_URL"
a13n-service apps db check --app acme.reports --scratch-url "$APP_TEST_POSTGRES_URL"
```

Les processus `control` et `all`, ou la commande `a13n-service migrate`, mettent à niveau les schémas de base de Service et des applications installées avant le démarrage des réplicas `worker`.

Les jointures ORM natives et les clés étrangères sont facultatives. Utilisez `AppDatabase.reference(...)` pour résoudre une clé étrangère native sans prendre en charge les migrations de la table référencée. Les tables natives sont hors du contrat de compatibilité du SDK. Fixez la version de Service avec laquelle vous avez testé votre application, coordonnez les deux mises à niveau et vérifiez l’historique des migrations ainsi que le chemin de mise à niveau sur le schéma cible.

## Ajouter une page à Console

Générez un point d’entrée frontend au format ESM en laissant `@a13n/console` comme dépendance externe. Exportez un `AppContribution` par défaut et associez `Frontend` à `AppDefinition` :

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

Générez les déclarations TypeScript pour l’autocomplétion dans l’éditeur et pour `make typecheck` :

```bash
python -m a13n_service.console_sdk frontend/.console-sdk/index.d.ts
```

## Publier des métriques personnalisées

Émettez vos métriques métier avec `opentelemetry-api` sous le préfixe de votre application. Service les expose sur son endpoint `/metrics`, avec les métriques de l’hôte :

```python
from opentelemetry import metrics

meter = metrics.get_meter("acme.reports")
previews = meter.create_counter("acme.reports.previews", description="Report previews completed")
```

Limitez le nombre de valeurs possibles de chaque attribut. Excluez des labels de métriques les identifiants d’espace de travail, d’utilisateur ou d’exécution, ainsi que les URL brutes et les secrets.

## Déployer et activer des applications

1. Installez exactement les mêmes versions des wheels de l’application dans chaque environnement `control` et `worker`. Si les migrations automatiques sont désactivées, exécutez `a13n-service migrate`.
2. Si nécessaire, activez les applications dès la première initialisation via `service.toml` :

```toml
[plugins]
bootstrap_enabled_apps = ["acme.reports"]
```

3. Activez ou désactivez une application installée pour une organisation dans **Settings → Organization → App plugins** ou via l’API. Récupérez l’ETag de l’organisation avec `GET`, puis appelez `PUT /api/v1/organizations/{org_id}/app-plugins/acme.reports` avec `If-Match` et `{"enabled": true}`. Une exécution acceptée conserve jusqu’à sa fin la liste des applications actives au moment de son acceptation.
