---
title: Référence de publication des compétences
description: Comparez le montage partagé en lecture seule côté hôte et la synchronisation isolée dans l’environnement pour mettre les compétences de l’espace de travail à disposition des agents de Service.
---

Consultez cette référence après avoir [importé et testé une compétence de l’espace de travail](skills.md#add-a-skill). Choisissez la publication partagée pour utiliser les chemins habituels, ou la publication isolée si des agents exécutés en parallèle doivent conserver des versions différentes d’un paquet. Ces modes de publication s’appliquent aux compétences importées dans l’espace de travail. Les compétences intégrées côté hôte sont montées en lecture seule dans `/platform-skills`.

## Synchronisation à l’exécution

Choisissez un mode de publication dans la configuration JSON avancée de l’agent. Le mode détermine l’emplacement des fichiers des compétences dans l’environnement principal :

| Besoin                                                           | Mode                  |
| ---------------------------------------------------------------- | --------------------- |
| Utiliser les chemins partagés habituels des compétences.         | `shared` (par défaut) |
| Exécuter en parallèle des versions différentes sous le même nom. | `isolated`            |

La sélection de compétences importées dans l’espace de travail et le nettoyage du répertoire partagé nécessitent un environnement principal. Chaque sous-agent applique sa propre politique.

### Répertoires partagés

Cet extrait de configuration sélectionne une compétence et explicite les valeurs par défaut. Remplacez `sk_...` par l’ID de la compétence importée :

```json
{
  "skills": [{"skill_id": "sk_..."}],
  "skill_sync": {"mode": "shared", "overwrite": true, "cleanup": false}
}
```

À l’ouverture de la connexion à l’environnement principal, Service publie chaque paquet sélectionné dans `/workspace/.agents/skills/<name>`. Avec `overwrite: true`, Service remplace le répertoire entier et supprime les fichiers obsolètes. Définissez `overwrite: false` pour vérifier les répertoires par lots et conserver ceux qui existent déjà sans récupérer leurs archives, même si leur contenu diffère des révisions sélectionnées.

Conservez `cleanup: false` si plusieurs agents indépendants partagent l’environnement. Si vous activez le nettoyage, Service supprime de la racine partagée les entrées qui ne sont pas sélectionnées. Une sélection vide efface tout son contenu, y compris les compétences qu’un autre agent utilise. Le mode partagé n’utilise pas de cache de paquets.

Pour un même nom, la dernière publication l’emporte. Un agent en cours de lecture peut donc voir la version publiée par une autre exécution. Comme Service publie chaque répertoire de compétence séparément, des lectures successives peuvent porter sur des versions différentes. Passez au mode isolé si chaque agent doit continuer à lire le paquet qu’il a sélectionné.

### Paquets isolés

Utilisez cette configuration pour conserver côte à côte plusieurs versions d’un même paquet :

```json
{"skill_sync": {"mode": "isolated", "cache_count": 128}}
```

Le catalogue pointe vers `/workspace/.agents/skill-cache/<package-digest>/<name>`. Les archives identiques réutilisent le même répertoire ; les versions différentes ont chacune leur propre chemin. `cache_count` fixe une limite souple au nombre de paquets en cache. Chaque agent retire les paquets inutilisés en conservant une capacité au moins égale à la taille de sa sélection actuelle. Les paquets en cours d’utilisation restent protégés : le cache peut donc dépasser cette limite. Définissez `0` pour désactiver l’éviction.

Le nettoyage du répertoire partagé n’affecte pas ce cache. Service n’écrase pas les paquets isolés déjà publiés, mais les opérations autorisées sur les fichiers ou dans le shell peuvent les modifier. Le mode isolé sépare les versions ; les fichiers restent accessibles en écriture.

### Changer le mode pour une seule exécution

Pour utiliser le mode isolé le temps d’un message, ajoutez cet extrait à la requête d’envoi :

```json
{"options": {"overrides": {"skill_sync": {"mode": "isolated"}}}}
```

Ce réglage remplace le bloc entier : les champs omis prennent les valeurs par défaut du mode choisi. `overwrite` et `cleanup` relèvent du mode partagé ; `cache_count` relève du mode isolé. Les sous-agents conservent la politique de leur propre agent.

### Publication et nettoyage

Service prépare le paquet complet dans un répertoire temporaire avant de publier son répertoire définitif. Sur les systèmes de fichiers Linux et macOS compatibles, le remplacement atomique préserve l’ancien répertoire en cas d’échec. Sous Windows, le remplacement d’un répertoire existant passe par une suppression suivie d’un renommage. Le répertoire peut être brièvement inaccessible aux lecteurs ; en cas d’échec, il peut manquer ou n’avoir été supprimé qu’en partie. Dans les autres cas où le remplacement atomique n’est pas pris en charge, l’opération échoue en laissant l’ancien répertoire intact.

Après une annulation ou si le résultat renvoyé par le fournisseur est incertain, inspectez l’environnement avant toute nouvelle tentative ou tout nettoyage. Le nouveau répertoire peut déjà être publié, et des répertoires temporaires ou des protections de cache peuvent subsister. Arrêtez tous les clients avant de supprimer manuellement des répertoires temporaires abandonnés, des marques d’épinglage ou des verrous d’éviction. Ces protections n’expirent pas automatiquement ; la coordination du cache exige des opérations cohérentes entre clients sur le système de fichiers partagé. Service ne lit pas et ne migre pas l’ancienne arborescence `.a13n/skills`.
