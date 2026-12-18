---
title: Cycle de vie et état
description: Séparez le provisionnement des cibles avec EnvironmentProvider, les connecteurs inertes EnvironmentConnector et les périmètres EnvironmentExecution propres à chaque exécution.
---

Pour réutiliser un espace de travail entre plusieurs exécutions, gérez la cible séparément. L’hôte crée ou démarre la cible, puis sauvegarde sa référence. Harness ouvre une exécution sur cette cible et la ferme à la fin du travail.

## Les trois objets

| Objet                  | Utilité                                                                                                                                      |
| ---------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| `EnvironmentProvider`  | Gérer les cibles via un client Service lié au compte : créer, démarrer, inspecter, arrêter, renouveler ou détruire                           |
| `EnvironmentConnector` | Décrire une seule cible fixe et réutilisable, sans acquérir de client actif à la construction                                                |
| `EnvironmentExecution` | Accéder aux opérations prises en charge après `await connector.open()`, avec ses propres clients et références, et son propre `execution_id` |

Réutilisez un même connecteur entre plusieurs exécutions et ouvrez un périmètre distinct pour chaque propriétaire. À l’ouverture, l’exécution se connecte directement à la cible déjà préparée. Si la cible sauvegardée est perdue, laissez l’hôte vérifier son état ou provisionner un remplacement via la gestion du cycle de vie.

La fermeture de l’exécution libère ses ressources selon le backend. Docker et E2B natifs détachent les observations ; Direct Local nettoie les processus dont il est propriétaire ; Envd nettoie les ressources de la Session. Fermer le client de gestion libère uniquement ce client. Fermer une exécution ou son runtime libère les références de connexion locales et préserve la cible pour les exécutions suivantes.

## Gérer et publier avant l’exécution

Pour une cible gérée, procédez dans cet ordre :

1. Prenez en charge l’opération de cycle de vie selon la politique de concurrence de l’hôte, puis chargez l’état courant.
2. Créez une cible si aucune n’est sélectionnée, ou démarrez la cible conservée.
3. Publiez l’état obtenu, y compris celui observé avant un éventuel échec.
4. Construisez un connecteur à cible fixe à partir de l’état publié et transmettez-le à l’exécution.

Cet extrait d’intégration asynchrone nécessite `a13n-service`, les réglages du compte Docker, votre `state_store` et un `executable`. `PreparedSource` est la classe côté hôte présentée dans le [guide des environnements Harness](../a13n-harness/environments.md#supply-a-source). Mettez en place le contrôle de concurrence autour de la séquence de chargement, de gestion et de publication. Côté hôte, assurez la publication même en cas d’annulation. Effectuez les E/S avec le fournisseur en dehors des transactions de base de données. Les identifiants d’opération illustrés sont des exemples : conservez l’identité réelle de l’opération de cycle de vie pendant le rapprochement.

```python
from a13n_service.providers.environments.docker.definition import DOCKER
from a13n_service.providers.environment.errors import observed_environment_state

recipe = {"image": "ghcr.io/converge-ai-labs/a13n-sandbox:dev"}
state = await state_store.load(environment_key)
async with await DOCKER.open_provider(configuration=account_configuration) as provider:
    try:
        if state is None:
            state = await provider.create(recipe, environment_id="env-workspace", operation_id="op-create")
        else:
            state = await provider.start(recipe, environment_id="env-workspace", state=state, operation_id="op-start")
    except BaseException as error:
        observed = observed_environment_state(error, state)
        await state_store.publish(environment_key, observed)
        raise
    await state_store.publish(environment_key, state)
    connector = DOCKER.execution.execution_connector(
        DOCKER.execution_environment(recipe), configuration=account_configuration,
        environment_id="env-workspace", state=state
    )

result = await executable.run("Continue the task", environment=PreparedSource(connector))
```

Après publication, l’enregistrement de l’hôte identifie la cible à réutiliser. `EnvironmentState` contient cette référence sans identifiants d’authentification, clients actifs, permissions de montage ni droits de destruction. Le connecteur en conserve une copie indépendante. L’exécution ne produit pas de nouvel état de gestion à sauvegarder ensuite. `HarnessState.environment_states` résume les références de montage, tandis que l’enregistrement de l’hôte reste la référence.

Une création peut allouer la cible puis échouer à la vérification de disponibilité. `EnvironmentManagementError` et `EnvironmentManagementCancelled` conservent l’état éventuellement observé. `observed_environment_state(error, previous)` suit la chaîne d’exceptions et renvoie cet état, ou la référence précédente s’il n’en trouve pas. Un `None` confirmé signifie que la référence a été effacée. Publiez l’observation selon la règle de mise à jour conditionnelle de l’hôte avant de relâcher la prise en charge du cycle de vie.

## Destruction explicite

Quand l’hôte décide de retirer une cible, utilisez son fournisseur de gestion. Cet extrait reprend la même configuration de publication et de concurrence côté hôte :

```python
async with await definition.open_provider(
    configuration=account_configuration, credential=current_credential
) as provider:
    try:
        await provider.destroy(recipe, environment_id="env-workspace", state=state, operation_id="op-destroy")
    except BaseException as error:
        await state_store.publish(environment_key, observed_environment_state(error, state))
        raise
    await state_store.publish(environment_key, None)
```

Effacez la référence sauvegardée après confirmation de la destruction ou de l’absence de la cible. Si l’issue est inconnue, gardez la référence connue pour l’inspecter. La destruction vise la ressource validée et les ressources gérées par le fournisseur. Les répertoires de l’hôte, les sources de montages liés et les volumes indépendants restent à leurs propriétaires.

## Méthodes de gestion et d’exécution

Choisissez l’opération adaptée à l’étape en cours :

| Méthode                                                    | Résultat ou effet                                                           |
| ---------------------------------------------------------- | --------------------------------------------------------------------------- |
| `definition.open_provider(...)`                            | Client de gestion lié au compte ; ne sélectionne et ne modifie aucune cible |
| `provider.create(recipe, ..., operation_id=...)`           | Nouvelle cible ou rapprochement de la même allocation                       |
| `provider.start(recipe, ..., state=..., operation_id=...)` | Démarre la cible référencée selon son contrat de reprise                    |
| `provider.inspect(recipe, ..., state=...)`                 | Statut en lecture seule (`running`, `stopped` ou `absent`) et référence     |
| `provider.stop(...)` / `destroy(...)`                      | Changement explicite du cycle de vie, si pris en charge                     |
| `provider.keepalive(...)`                                  | Renouvellement planifié par l’hôte                                          |
| `definition.execution.execution_connector(...)`            | Connecteur à cible fixe validé                                              |
| `connector.open()`                                         | Nouveau périmètre d’exécution prêt                                          |
| `execution.check_ready(families)`                          | Contrôle en lecture seule de l’exécution courante                           |
| `execution.close()`                                        | Nettoyage idempotent de cette exécution                                     |

Les connecteurs restent utilisables après la fermeture de leur client de gestion. Les runtimes empruntés ont un propriétaire distinct côté hôte. Passez les réglages du compte si nécessaire, omettez les identifiants lors de l’emprunt et fermez le runtime après la fin de tous ses emprunteurs. Local Envd exige ce runtime côté hôte. Les fournisseurs Envd sur HTTP et WebSocket gèrent seulement la connexion.

## Gérer les échecs

Examinez l’erreur avant de décider de la suite. La gestion et les fournisseurs utilisent `EnvironmentProviderError` ; les opérations utilisent `EnvironmentError`. Présentez `safe_projection()` aux utilisateurs et gardez l’exception complète pour les diagnostics locaux.

| Certitude de l’issue | Étape suivante                                                                                    |
| -------------------- | ------------------------------------------------------------------------------------------------- |
| `not_dispatched`     | Corrigez l’entrée ou les conditions d’exécution, puis décidez s’il faut réessayer                 |
| `known`              | Traitez l’issue confirmée, puis vérifiez séparément si une nouvelle tentative est prise en charge |
| `unknown`            | Inspectez ou rapprochez l’opération et la cible d’origine avant de réessayer                      |

Si une vérification du plan de contrôle échoue, considérez l’état de la cible comme inconnu jusqu’à la prochaine réponse du fournisseur. Pour vous reconnecter, ouvrez explicitement une nouvelle exécution ou remplacez le montage Harness. Utilisez de nouvelles références de processus, de sortie et de bureau dans la nouvelle exécution.

Envd peut rattacher une Session conservée avec un [indice de reprise côté hôte](remote-envd.md#state-concurrency-and-recovery). Cet indice est distinct de l’état portable de la cible. Le rattachement ne rejoue pas les opérations et ne restaure pas les anciennes références d’exécution. Consultez le [comparatif des fournisseurs](cloud-providers.md#reconnection-and-lifecycle) pour les règles d’arrêt, de rétention des fichiers et d’expiration.
