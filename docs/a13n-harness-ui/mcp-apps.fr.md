---
title: MCP Apps interactives
description: Affichez des interfaces interactives issues des résultats d’outils MCP dans la WebUI et configurez des origines de sandbox isolées pour les déploiements distants.
---

Les MCP Apps transforment les résultats d’outils en cartes interactives dans la WebUI. Un compteur, par exemple, peut encore répondre aux clics après la fin du Run de l’Agent en utilisant la même connexion MCP. L’interface du résultat est indépendante du [pilotage du navigateur de l’hôte](host-browser.md#browse-on-the-host).

## Activer les Apps sur les serveurs sélectionnés

Il vous faut une WebUI opérationnelle et un serveur MCP qui produit des Apps. Ce réglage affiche des cartes interactives pour les outils MCP qui fournissent la métadonnée `ui.resourceUri` et une ressource `text/html;profile=mcp-app`. Utilisez le profil standard des MCP Apps ; l’ancien HTML MCP-UI n’est pas pris en charge.

1. [Ajoutez le serveur MCP](mcp.md) sous `mcp/` dans le répertoire de configuration sélectionné. Notez l’identifiant exact de la ressource.

2. Ajoutez ce bloc à `a13n-harness-ui.yaml` dans la configuration racine sélectionnée. Remplacez `mcp-counter` par cet identifiant.

   ```yaml
   webui:
     mcp_apps:
       enabled: true
       servers: [mcp-counter]
   ```

3. Exécutez `a13n-harness-ui config validate` sur la même configuration. Corrigez les erreurs avant de poursuivre.

4. Redémarrez la WebUI, ouvrez une conversation et demandez à l’Agent d’appeler l’outil du serveur qui produit l’App.

5. Vérifiez qu’une carte de l’App apparaît à côté du résultat ordinaire de l’outil. Sinon, consultez le [dépannage](#troubleshooting).

Les Apps sont désactivées par défaut. Dans la WebUI, les serveurs sélectionnés deviennent accessibles aux Agents racines et enfants sans modifier leurs fichiers YAML. Les filtres et les permissions d’outils continuent de s’appliquer. Le TUI et la commande ponctuelle `run` gardent leur sélection MCP habituelle.

Pour essayer sans compte, préparez l’[environnement de développement depuis les sources](installation.md#run-from-source), puis lancez cette commande à la racine du dépôt :

```bash
make mcp-apps-demo
```

Ouvrez l’URL de connexion affichée, démarrez une conversation et envoyez `[mcp-app] Open the counter.`. Activez la carte puis cliquez sur **Add one** après la fin du Run de l’Agent. La valeur doit changer sans nouveau tour de conversation. Ctrl+C arrête la démonstration et efface son état temporaire. La démonstration utilise un modèle scripté et un vrai serveur stdio. Consultez `examples/mcp-apps/README.md` dans le dépôt pour les prérequis de compilation et le lancement du serveur seul.

## Ouvrir une App et interagir avec elle

Un résultat en direct peut afficher l’App immédiatement. Dans l’historique enregistré, sélectionnez **Open App** pour afficher le résultat d’origine conservé, sans rejouer l’appel ni ouvrir de connexion au serveur.

1. Choisissez **Activate interactions** dans la carte de l’hôte pour créer une vue, c’est-à-dire les commandes actives de cette présentation.
2. Utilisez les commandes de l’App. Les requêtes d’outils et de ressources du même serveur sont vérifiées selon la sélection actuelle de l’Agent, la visibilité des outils et les permissions.
3. Si une approbation est requise, vérifiez le serveur, l’outil et ses arguments exacts dans la carte de l’hôte, hors de l’iframe, puis approuvez ou refusez.
4. Si l’issue d’une opération est incertaine, utilisez **Check result** pour consulter le reçu existant. Ne rejouez pas une écriture qui a pu aboutir.

Pour les appels effectués depuis l’App, `deny` bloque l’opération et `ask` exige une approbation. Une règle `review` autorise l’envoi sans appeler le modèle de revue ni un réviseur personnalisé de l’Agent. Les appels de l’Agent gardent leur politique de revue habituelle. Une App enfant exige aussi que son chemin de délégation d’origine reste sélectionné.

Une requête d’App peut demander une [intervention humaine MCP](mcp.md#human-input-from-mcp-servers). Répondez dans l’interface de l’hôte en dehors de l’iframe pour poursuivre l’opération. Seul son résultat final complet peut être enregistré comme instantané de l’App.

Les cycles de vie sont distincts :

| Action                                                                              | Résultat                                                                                               |
| ----------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| Fermer la vue                                                                       | Ferme les commandes et les confirmations en attente ; les opérations déjà envoyées peuvent se terminer |
| Recharger et choisir **Open App**                                                   | Affiche le résultat d’origine enregistré ; les changements interactifs de la vue sont temporaires      |
| Réactiver                                                                           | Vérifie les permissions actuelles et permet à l’App de lire l’état courant du serveur                  |
| Terminer un Run ou déconnecter le navigateur                                        | Conserve une connexion éligible au serveur gérée par l’hôte                                            |
| Arrêter l’hôte, fermer la connexion, retirer son association ou supprimer le Thread | Met fin à la connexion ; la WebUI ne restaure pas l’état privé du serveur                              |

Les connexions n’expirent pas par inactivité. Si un serveur se termine sur erreur, il n’est pas redémarré en silence et les appels métier ne sont pas rejoués. Retirer un serveur de la sélection MCP générique d’un Agent le laisse disponible tant qu’il reste sélectionné pour les Apps. Le retirer de la sélection des Apps ferme l’association dédiée aux Apps ; une sélection générique indépendante continue de suivre `mcp.host_owned_servers`. Les changements de sélection s’appliquent aux captures des Runs suivants.

## Choisir le contexte à transmettre

Pour inclure une valeur d’App dans une requête :

1. Utilisez la commande de l’App qui propose du texte ou du contexte structuré.
2. Inspectez et sélectionnez cette valeur dans la carte de l’hôte.
3. Rédigez un message ordinaire dans la zone de saisie et envoyez-le.

L’envoi capture exactement les valeurs sélectionnées dans les Apps montées dans la conversation de l’onglet actuel. Le contexte non sélectionné reste hors de la requête. Une sélection périmée ou manquante produit une erreur visible. Chaque valeur est limitée à 64 Kio, avec au plus huit vues par envoi. Le Model reçoit les données externes et leur source dans les requêtes ordinaires. Les instructions de pilotage n’incluent pas le contexte des Apps.

Une App peut aussi proposer un message distinct. Vérifiez le texte et la destination, puis sélectionnez **Send once** ou **Decline** hors de l’iframe. Une App enfant propose de transmettre le message à la conversation racine dont elle dépend. Si la racine est occupée, elle refuse aussitôt la proposition et laisse votre brouillon intact. En cas de résultat incertain, vérifiez le reçu avant toute autre action.

## Liens externes

Vérifiez la destination affichée dans la carte de l’hôte, puis ouvrez-la. L’hôte ouvre les liens HTTP(S) confirmés dans un nouvel onglet sans accès en retour à l’atelier. Il refuse les identifiants intégrés et les liens vers l’origine de l’hôte ou du sandbox. L’ouverture d’un lien n’exige pas de connexion MCP active.

## Origines en local, avec Docker ou derrière un proxy inverse

Les Apps s’exécutent dans une iframe à origine opaque, via un proxy de sandbox servi depuis une origine distincte. Ce serveur appartient à la WebUI, indépendamment de l’environnement de l’Agent. Il ne fournit ni API hôte authentifiée ni connexion utilisateur. Ne lui transmettez pas les en-têtes d’authentification ni les cookies de l’hôte.

### Développer sur la même machine

Lorsque le navigateur et la WebUI fonctionnent sur la même machine, les réglages par défaut suffisent : `127.0.0.1` et un port libre sélectionné automatiquement. Les autres appareils ne peuvent pas atteindre cette URL de boucle locale. Pour un accès distant, indiquez une origine accessible au navigateur.

### WebUI en conteneur ou distante

Pour une WebUI publiée sous `https://chat.example.com`, configurez une origine de sandbox distincte, par exemple `https://apps.example.net` :

1. Ajoutez ce fragment au YAML racine avec votre identifiant de serveur et le vrai nom d’hôte du sandbox.

   ```yaml
   webui:
     mcp_apps:
       enabled: true
       servers: [mcp-counter]
       sandbox:
         bind: 0.0.0.0
         port: 8766
         public_url: https://apps.example.net
   ```

2. Rendez le port 8766 accessible à votre proxy inverse. Routez `https://apps.example.net/sandbox.html` vers ce serveur de sandbox en préservant les chaînes de requête et les en-têtes de sécurité de la réponse.

3. Utilisez HTTPS pour les deux origines publiques. Gardez le trafic du sandbox hors des points d’accès API et d’authentification de l’hôte, et ne lui transférez pas les identifiants de l’hôte.

4. Redémarrez la WebUI. Depuis le navigateur distant, appelez un outil qui produit une App et vérifiez que la carte s’ouvre et s’active.

`public_url` attend une origine composée du protocole, de l’hôte et du port, sans chemin (par exemple `https://apps.example.net`), distincte de l’origine WebUI. Préférez un nom d’hôte distinct pour éviter qu’il reçoive les cookies de l’hôte définis pour tout le domaine. Si le proxy est sur la même machine, conservez `bind: 127.0.0.1` et transférez le port fixe. Pour tester Docker en HTTP local, publiez des ports séparés pour la WebUI et le sandbox, puis annoncez l’origine du sandbox accessible au navigateur.

| Paramètre            | Valeur par défaut | Quand le modifier                                                                |
| -------------------- | ----------------- | -------------------------------------------------------------------------------- |
| `enabled`            | `false`           | Définissez `true` pour héberger des Apps                                         |
| `servers`            | `[]`              | Indiquez les identifiants exacts des ressources serveur qui fournissent les Apps |
| `sandbox.bind`       | `127.0.0.1`       | Utilisez une adresse IP littérale joignable depuis un proxy extérieur à l’hôte   |
| `sandbox.port`       | `0`               | Choisissez un port fixe pour le transfert                                        |
| `sandbox.public_url` | `null`            | Obligatoire si la WebUI écoute sur une adresse hors boucle locale                |

Les wheels et sdists installés incluent le sandbox et les ressources compilées de l’hôte. Il faut Node.js pour préparer les ressources dans le dépôt. Aucune installation de Node.js n’est nécessaire pour exécuter la WebUI installée ou reconstruire son wheel depuis un sdist.

## Dépannage

| Symptôme                                                                | Vérification ou action                                                                                                                                                                                                                                                                                           |
| ----------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Aucune carte d’App                                                      | Vérifiez `enabled` et l’identifiant du serveur, redémarrez la WebUI et appelez un outil qui produit une App. Un ancien résultat sans métadonnées d’App ne peut pas recevoir de carte rétroactivement.                                                                                                            |
| Sandbox indisponible                                                    | Vérifiez l’adresse d’écoute, les conflits de ports et l’origine publique, puis redémarrez. Les résultats textuels restent utilisables ; aucun HTML de secours n’est servi depuis l’origine de la WebUI.                                                                                                          |
| Échec de l’initialisation                                               | La négociation entre le navigateur et le SDK du sandbox a dépassé 15 secondes (les connexions aux serveurs MCP n’expirent pas par inactivité). Vérifiez les erreurs du navigateur et les origines déclarées pour les ressources et la CSP.                                                                       |
| Échec de l’activation après une modification                            | Les permissions actuelles, l’association du serveur, le chemin de délégation de l’enfant ou le contrat de l’outil d’origine a changé. Rappelez l’outil avec la configuration actuelle si c’est approprié.                                                                                                        |
| Limite d’opérations atteinte                                            | Fermez et rouvrez explicitement la vue. Chaque vue conserve au maximum 128 requêtes d’outils, de 256 Kio au plus chacune.                                                                                                                                                                                        |
| Échec du chargement de ressources externes                              | Vérifiez les origines exactes déclarées pour les ressources et les connexions. L’accès à l’origine de l’hôte et les autorisations génériques ne sont pas disponibles. Les ressources externes peuvent aussi empêcher l’affichage hors ligne.                                                                     |
| L’App attend du stockage navigateur ou une fonction non prise en charge | Le profil propose l’affichage intégré, les outils et ressources du même serveur, le contexte texte ou structuré, les messages, les liens externes et les mises à jour du thème. Il ne fournit pas de stockage sur une origine stable, de contexte image, d’outils de modèle fournis par l’App ni de plein écran. |
