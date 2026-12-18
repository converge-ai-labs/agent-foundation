---
title: Événements des connecteurs
description: Recevez les événements signés de Composio dans a13n, conservez leur historique ou démarrez une conversation avec un agent pour chaque événement à l’aide d’un compte de service.
---

Les événements des connecteurs permettent à un compte externe de déclencher un agent à la création d’un ticket, à la réception d’un e-mail ou lors d’un autre événement. a13n reçoit et enregistre l’événement, puis ouvre un nouveau fil ou envoie un message dans un fil existant avec l’agent et le compte de service que vous avez sélectionnés. Vous pouvez aussi enregistrer les événements sans lancer d’agent.

## Créer un abonnement

1. Ajoutez un fournisseur Composio et autorisez le compte dans **Connections**. Demandez à votre opérateur de configurer l’URL publique de rappel comme indiqué ci-dessous.
2. Ouvrez l’onglet **Events** de la connexion. Un administrateur de l’espace de travail clique sur **Configure callback** une fois pour le projet Composio du fournisseur.
3. Cliquez sur **Add subscription**, choisissez un type d’événement, renseignez ses paramètres et suivez les éventuelles instructions de configuration. Composio fournit les types d’événements et les formulaires disponibles.
4. Choisissez **Save event**, **New thread each time** avec le **Session ID** d’une session existante, ou **Reuse one thread** avec le **Thread ID** d’un fil existant. Pour activer l’exécution, un administrateur doit sélectionner l’agent et un [compte de service](identity.md#service-accounts) autorisé à l’exécuter. L’enregistrement épingle la révision de l’agent sélectionnée.
5. Attendez la fin de **Updating subscription…**, provoquez un événement correspondant dans le service externe, puis ouvrez **Recent events** dans l’abonnement. Une fois l’événement soumis, cliquez sur **Open conversation** pour examiner l’exécution.

Toutes les souscriptions d’un même projet Composio partagent une seule URL de rappel. Si une autre application utilise déjà celle du projet, utilisez un autre projet et un autre fournisseur. a13n signale le conflit et conserve l’URL de rappel existante.

## Choisir la destination des événements

- `new_thread` exige `session_id` : chaque événement ouvre un fil distinct dans cette session. Les fils ont des historiques de conversation distincts et utilisent les paramètres de la session pour les ressources partagées et la mémoire.
- `thread` exige `thread_id` : chaque événement met en file d’attente un message destiné à une exécution ultérieure dans ce fil, qui conserve son historique. Ces messages ne guident pas une exécution en cours. Si une exécution attend des réponses, reprenez-la explicitement.
- `store_only` enregistre les événements sans lancer d’exécution.

Les deux modes d’exécution conservent `principal_id`, `agent_id` et les champs facultatifs `agent_revision_id` et `instruction`. La destination doit déjà exister dans l’espace de travail courant. Fournissez un seul identifiant de destination. Un changement de cible s’applique aux événements futurs uniquement. En cas de saturation de la boîte de réception, le nombre et la durée des nouvelles tentatives d’envoi sont limités. Un fil occupé peut recevoir un événement en file d’attente. L’état **Submitted** indique que l’événement a été transmis à la boîte de réception ; consultez la conversation pour connaître le résultat de l’exécution.

Les anciennes cibles enregistrées sans session gardent leur comportement d’origine : une nouvelle session par événement. Indiquez une session lorsque vous modifiez leur cible. Mettez à niveau toutes les instances du plan de contrôle avant d’enregistrer les nouveaux formats de cible : les anciennes versions ne savent pas les lire. Vous n’avez pas à migrer la base de données ni à réécrire les événements acceptés.

## Configurer l’URL publique de rappel

L’opérateur définit une URL de base HTTPS accessible publiquement dans la configuration de Service :

```toml
[connector_events]
public_url = "https://events.example.com"
```

Acheminez `POST /api/v1/connector-webhooks/*` sur cette origine vers le service du plan de contrôle du déploiement. L’onglet **Events** affiche l’URL de rappel exacte du fournisseur. Laissez l’authentification de l’API de gestion activée ; l’endpoint de rappel vérifie lui-même les signatures Composio. Déployez la nouvelle version sur toutes les instances du plan de contrôle qui servent des requêtes avant de configurer l’URL de rappel.

**Rotate signing key** renouvelle la clé de signature du projet. Pour renouveler la clé API, utilisez l’éditeur habituel du fournisseur en conservant le même projet Composio. Après une rotation interrompue, la procédure de récupération vérifie la clé actuellement utilisée à distance. **Retry callback setup** s’affiche si les tentatives automatiques ont été épuisées.

## Gérer les abonnements et leur historique

**Pause** suspend l’acceptation de nouveaux événements à exécuter pour l’abonnement. **Enable** vérifie à nouveau le compte et les droits d’exécution. **Retire** met définitivement fin à l’abonnement. Le traitement des événements déjà acceptés se poursuit avec leur cible enregistrée après ces changements.

**Edit** change le nom ou la cible d’exécution des événements futurs. Pour changer le compte source, le type d’événement ou ses paramètres, retirez l’abonnement et créez-en un nouveau. La révocation ou la modification d’une connexion met automatiquement ses abonnements en pause.

| État de l’événement | Signification et action suivante                                                                                  |
| ------------------- | ----------------------------------------------------------------------------------------------------------------- |
| Stored              | Événement enregistré sans lancer d’agent                                                                          |
| Pending             | Événement accepté et en attente de soumission                                                                     |
| Submitted           | Événement transmis à la boîte de réception ; ouvrez la conversation pour consulter l’état de l’exécution          |
| Ignored             | Événement arrivé pendant la mise en pause de l’abonnement ou après son retrait                                    |
| Failed              | Consultez le motif ; un administrateur peut relancer les envois en échec qui remplissent les conditions de renvoi |

En cas d’échec temporaire de la soumission, notamment si le débit maximal est atteint ou si le délai d’attente expire, Service réessaie avec un délai exponentiel plafonné et respecte `Retry-After`. Les refus liés aux autorisations, à la cible ou aux données d’entrée, ainsi que les erreurs internes inattendues, arrêtent les tentatives automatiques d’envoi de cet événement. L’abonnement reste actif. Consultez le code et le motif d’échec enregistrés avant de réessayer. Une fois l’événement soumis, un échec de son exécution ne déclenche pas de nouvel envoi.

**Retry subscription setup** relance une opération ayant échoué sur l’abonnement distant. **Retry delivery** relance l’envoi de l’événement enregistré après résolution du problème à l’origine de l’échec. Une nouvelle tentative conserve la cible d’agent d’origine. Pour qu’un événement puisse être exécuté lors d’un renvoi, ses données doivent déjà être compatibles.

Par défaut, les données des événements sont conservées sept jours, leurs identifiants et accusés de réception trente jours. Les conversations conservent leur propre historique. Les opérateurs peuvent ajuster ces durées ainsi que les limites du rappel et de la file d’attente dans la [référence de configuration](configuration-reference.md).

## Utiliser l’API HTTP

Utilisez une clé API d’espace de travail et sélectionnez l’espace comme d’habitude. Les chemins ci-dessous commencent par `/api/v1` ; les endpoints de liste utilisent la pagination par curseur.

| Tâche                                     | Méthode et chemin                                               |
| ----------------------------------------- | --------------------------------------------------------------- |
| Lister les types d’événements disponibles | `GET /connector-providers/{provider_id}/apps/{app}/event-types` |
| Consulter ou configurer le rappel partagé | `GET` / `POST /connector-providers/{provider_id}/event-webhook` |
| Lister ou créer des abonnements           | `GET` / `POST /connector-triggers`                              |
| Lire ou modifier la cible                 | `GET` / `PATCH /connector-triggers/{trigger_id}`                |
| Activer un abonnement                     | `POST /connector-triggers/{trigger_id}/enable`                  |
| Mettre un abonnement en pause             | `POST /connector-triggers/{trigger_id}/pause`                   |
| Retirer un abonnement                     | `POST /connector-triggers/{trigger_id}/retire`                  |
| Réconcilier un abonnement                 | `POST /connector-triggers/{trigger_id}/reconcile`               |
| Consulter les événements                  | `GET /connector-events?trigger_id={trigger_id}`                 |
| Réessayer l’envoi                         | `POST /connector-events/{event_id}/retry`                       |

La création exige `Idempotency-Key`. Les mises à jour et les commandes exigent l’ETag courant dans `If-Match`. Pour configurer le rappel, utilisez l’ETag du fournisseur. Une fois le retrait de tous les déclencheurs terminé, un administrateur peut supprimer le rappel partagé avec `DELETE /connector-providers/{provider_id}/event-webhook` en fournissant l’`If-Match` courant du fournisseur. Consultez la [référence de l’API](api-reference/index.md) pour les schémas des requêtes. Une réponse HTTP 204 au rappel signé confirme l’enregistrement de la réception. Les références à la boîte de réception et au fil dans l’événement renvoyé permettent de consulter les résultats de l’exécution.

Si un abonnement est mis en pause ou retiré pendant sa création, le changement prend effet dès sa mise à jour dans la base de données locale, sans attendre l’opération distante. Les événements antérieurs poursuivent leur traitement ; les événements ultérieurs passent à `ignored` lorsqu’ils sont associés à l’abonnement.

Si la requête de création a été envoyée mais que sa réponse s’est perdue, `subscription_creation_unconfirmed` requiert l’intervention de l’opérateur. La correspondance des paramètres ne suffit pas pour que Service adopte un abonnement distant. Traitez l’abonnement chez le fournisseur, retirez l’enregistrement local, puis créez un abonnement de remplacement. Les autres opérations qui peuvent être relancées sans risque sont récupérables après l’expiration de la dernière tentative interrompue. Une tentative active ne peut pas être remplacée.
