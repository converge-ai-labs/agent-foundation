---
title: Référence de l’API de Service
sidebarTitle: Référence de l’API
description: Référence interactive OpenAPI 3.1 des endpoints HTTP de Service, des corps de requête, des schémas de réponse et des données envoyées par webhook.
---

Consultez cette référence lorsque vous savez quelle ressource de Service lire ou modifier. La navigation regroupe les opérations par domaine de l’API. Chaque fiche présente les paramètres, les corps de requête, les réponses et des exemples de requêtes. Pour une première intégration, suivez le guide [Connecter une application](../connect-application.md), puis revenez ici pour consulter les champs qui vous intéressent.

1. Repérez l’opération correspondant à votre ressource et à votre tâche. Vérifiez la méthode HTTP, le chemin, les paramètres obligatoires et le corps de la requête.
2. Suivez les [conventions HTTP](../http.md) pour l’authentification, les préconditions de mise à jour, l’idempotence, la pagination et les erreurs. Utilisez des identifiants qui donnent accès à l’espace de travail ou à la ressource cible.
3. Adaptez l’exemple à l’URL de votre déploiement et aux identifiants de vos ressources. Les exemples générés ciblent le déploiement local du démarrage rapide, à l’adresse `http://127.0.0.1:8080`.
4. Lisez le schéma de réponse en parallèle du guide correspondant à votre workflow. Par exemple, [Agents et exécutions](../agents-and-runs.md) explique comment suivre une exécution après sa soumission et gérer les attentes ou la reprise.

Pour générer un client ou importer l’API dans un autre outil, utilisez le document OpenAPI du déploiement que vous allez appeler. Le processus Service qui expose l’API publie ce document à l’adresse `/api/v1/openapi.json`. Le [document OpenAPI complet au format JSON](/reference/service-openapi.json) et les fiches d’opération s’appuient sur l’export du dépôt publié avec cette documentation. La version du site public suit la branche `main`.
