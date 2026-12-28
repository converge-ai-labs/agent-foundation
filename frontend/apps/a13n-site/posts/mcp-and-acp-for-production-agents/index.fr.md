---
title: MCP et ACP pour les agents en production
description: Connectez un serveur MCP Python via stdio ou Streamable HTTP, suivez les noms d’outils et les identifiants OAuth, puis hébergez un agent de développement avec l’Agent Client Protocol.
date: '2026-12-18'
authors: [a13n team]
---

Une développeuse demande à un agent de développement d’expliquer pourquoi un build a échoué. L’agent a besoin du journal du build, de l’arborescence des sources et d’un moyen de lancer un test. Vous voulez changer d’agent le mois prochain sans devoir fournir de nouveaux identifiants d’accès au système de build à chaque CLI. Où placer l’intégration ?

Confiez la recherche de rapports de build à un serveur **Model Context Protocol (MCP)**. Laissez l’hôte communiquer avec l’agent de développement via l’**Agent Client Protocol (ACP)**. La différence tient à qui décide de la suite. Un outil MCP répond à une demande précise. Un agent ACP reçoit un prompt, choisit ses prochaines étapes et rend compte de sa progression à son client. Un même processus peut être à la fois agent ACP et client MCP.

## Commencer par un appel d’outil observable

Un serveur MCP peut exposer des outils pour effectuer des opérations et des ressources que le client peut lire à partir d’une URI. Un rapport de test accessible à une URI connue se prête au modèle des ressources. Rechercher le rapport d’un commit donné exige un argument : c’est un bon cas d’usage pour un outil. Vérifiez quelles interfaces votre client expose au modèle : un hôte qui relaie des outils sous forme de fonctions a besoin d’une fonction de recherche qu’il puisse appeler.

Voici un petit serveur MCP en Python. Le jeu de données de test contient deux builds : vous pouvez vérifier que le client envoie le bon commit, même si les deux builds sont visibles par le même utilisateur.

```python title="builds.py"
from fastmcp import FastMCP

server = FastMCP("builds")
reports = {"c17": "build 81: passed", "c18": "build 82: test_export failed"}


@server.tool
def search(commit: str) -> str:
    """Find the build report for an exact commit identifier."""
    return reports.get(commit, "No matching build")


if __name__ == "__main__":
    server.run(transport="stdio", show_banner=False)
```

Une fois FastMCP installé, configurez le [client MCP de Harness UI](/docs/a13n-harness-ui/mcp/) pour lancer le script. Indiquez les chemins absolus de l’interpréteur de cet environnement et du fichier enregistré. L’hôte démarre le sous-processus et échange les messages du protocole sur l’entrée et la sortie standard.

```yaml title="mcp/builds.yaml"
schema_version: "2"
kind: mcp_server
id: mcp-builds
name: Build reports
transport:
  command: /absolute/path/to/python
  arguments: [/absolute/path/to/builds.py]
expose_roots: false
tools: [search]
```

Sélectionnez `mcp-builds` dans les paramètres de la conversation. Demandez le build correspondant à `c18`, puis examinez l’appel d’outil et son résultat. Le test consiste à vérifier que `c18` a bien été transmis et que `build 82: test_export failed` a été renvoyé. Demandez aussi un commit inconnu. Un modèle qui substitue le dernier build au build introuvable peut produire un diagnostic plausible sur le mauvais code.

## Suivre le nom de l’outil de sa découverte à son appel

Connectez maintenant un outil de suivi des tickets. Les deux serveurs publient `search`. À la découverte, le client peut lister les outils de chaque serveur avec `tools/list`. L’hôte doit distinguer deux choix qui portent le même nom et acheminer `tools/call` vers le bon serveur.

Dans l’exemple ci-dessus, Harness UI utilise les noms suivants selon l’étape :

| Où configurer l’outil                  | Nom                     | Ce que le nom désigne                     |
| -------------------------------------- | ----------------------- | ----------------------------------------- |
| `tools` du serveur                     | `search`                | Le nom d’origine sur le serveur de builds |
| `tools` de l’agent, préfixe par défaut | `builds_search`         | Le nom présenté au modèle                 |
| Règle de permission d’outil            | `mcp/mcp-builds/search` | Le serveur et l’opération à autoriser     |

Un `tool_prefix` personnalisé change le nom présenté au modèle. Un groupe Tool Search nommé `builds` remplace le préfixe automatique ; la liste d’autorisation de l’agent utilise alors `builds__search`. Si un outil disparaît après un changement de groupe, comparez dans l’ordre la liste du serveur, la liste d’autorisation de l’agent et la règle de permission. Le préfixe lève l’ambiguïté. Les permissions déterminent si l’appel peut s’exécuter.

## Passer la connexion à Streamable HTTP

Si plusieurs hôtes doivent consulter le même index de builds, exposez la recherche via un endpoint MCP Streamable HTTP distant. L’exploitant du serveur est alors responsable du processus et de son accès aux données de build. L’hôte gère la connexion côté client. Dans une application qui intègre [Harness](/docs/a13n-harness/), la déclaration Python suivante sélectionne `search` sur un endpoint existant :

```python
from a13n_harness import AgentSpec

spec = AgentSpec.from_dict({
    "capabilities": [{
        "MCP": {
            "id": "builds",
            "url": "https://builds.example.com/mcp",
            "local": True,
            "native": False,
            "allowed_tools": ["search"],
        }
    }]
})
```

Ici, `local` indique **qui effectue l’appel**. Harness exécute le client localement et envoie la requête à un serveur distant. Si l’identité change d’une exécution à l’autre, [ContextualMCP](/docs/a13n-harness/mcp/) peut construire les en-têtes à partir du contexte actif. Ne réutilisez un client ouvert qu’entre des exécutions qui partagent les mêmes identité et en-têtes. Faites la requête avec deux comptes sur un build que l’un des deux seulement peut lire, puis inversez l’ordre des requêtes. Vous détecterez ainsi un cache client indexé par la seule URL.

### Distinguer les deux sens des connexions MCP de Service

Pour un agent qui s’exécute dans [Service](/docs/a13n-service/), enregistrez le serveur de builds comme [connexion sortante](/docs/a13n-service/tools/). Selon ce que le serveur prend en charge, choisissez le flux OAuth par code d’autorisation pour recueillir le consentement dans le navigateur, ou le flux par identifiants client pour un accès de machine à machine. Service chiffre les identifiants de connexion et les jetons. Utilisez `mcp_headers` pour les métadonnées non secrètes associées au fil. Associez la connexion via `connection_tools`, définissez les permissions et activez `tool_search` si l’agent doit charger les schémas à la demande.

Dans l’autre sens, le client MCP d’un opérateur peut interroger [Service lui-même](/docs/a13n-service/mcp/) sur `/api/v1/mcp/` à l’aide d’une clé API de l’espace de travail. Cette clé autorise des opérations sur Service. L’autorisation OAuth de la connexion au système de build donne accès à ce système. Renouveler la clé de l’espace de travail ne rétablit pas une autorisation OAuth expirée côté build.

## Confier l’enquête à l’agent de développement

Dans [Harness UI](/docs/a13n-harness-ui/), ajoutez un [agent ACP externe](/docs/a13n-harness-ui/agents-and-subagents/). Harness UI tient le rôle de client : il ouvre une session, envoie le prompt et affiche les mises à jour. Le runtime externe peut décider de comparer `c17` à `c18`, d’examiner le diff et de lancer une commande de test plus ciblée. Si un éditeur lance `a13n-harness-ui acp`, [les rôles s’inversent](/docs/a13n-harness-ui/agent-client-protocol/) : l’éditeur est le client et Harness UI fournit l’agent.

Les deux protocoles se rejoignent dans la passerelle MCP `harness-host`. À l’ouverture de la session, l’agent externe peut découvrir les outils préparés par l’hôte. Pour appeler un outil via la passerelle, un prompt doit être en cours de traitement. L’hôte vérifie que l’outil est autorisé dans l’exécution en cours et gère toute approbation requise avant l’appel. Un catalogue mis en cache lors de l’ouverture de la session peut donc contenir le nom d’un outil inaccessible à l’exécution suivante.

Il faut aussi tenir compte d’un second chemin d’exécution. Un exécutable ACP lancé localement s’exécute sur l’hôte Full Control et hérite de son environnement, à l’exception des variables privées de la passerelle. Une CLI qui dispose de son propre shell ou de ses propres identifiants peut agir en dehors de la passerelle. N’exécutez à cet endroit que des programmes de confiance, gardez les secrets du système de build hors de l’environnement hérité et vérifiez [où les commandes s’exécutent réellement](/blog/fr/where-agents-run-their-commands/) avant d’accorder l’accès.

## Tester la séparation en changeant un seul côté

Gardez le même serveur de builds et changez d’agent de développement. Demandez aux deux agents de diagnostiquer `c18`. Comparez le commit transmis en argument, l’identité de l’appelant et l’identifiant du build renvoyé ; les agents peuvent choisir des séquences de tests différentes. Gardez ensuite le même agent et révoquez son accès au build. Vérifiez que la recherche suivante échoue sous cette identité et que l’agent signale les éléments qui lui manquent. Ces deux tests vous montrent quelles parties de l’enquête vous pouvez modifier indépendamment.

[Choisir entre MCP, Agent Skills et ACP (en anglais)](/blog/mcp-vs-skills-vs-acp/) compare la frontière de ces deux protocoles avec la procédure décrite dans `SKILL.md`.
